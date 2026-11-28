"""时寂桌面窗口、高刷物理引擎、多姿态状态机、桌面原生感知与时间沙漏（v0.7）。"""
from __future__ import annotations

from collections import deque
import ctypes
from ctypes import wintypes
import datetime as dt
import math
from pathlib import Path
import random
import sys

from PySide6.QtCore import QElapsedTimer, QEvent, QMetaObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Slot
from PySide6.QtGui import (
    QActionGroup,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QScreen,
)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from .appearance import AppearancePanel, apply_win_frosted_backdrop
from .config import (
    OPACITY_MAX,
    OPACITY_MIN,
    SCALE_MAX,
    SCALE_MIN,
    VALID_FULLSCREEN_MODES,
    VALID_PERCH_MODES,
    load_settings,
    save_settings,
)
from .effects import (
    TimeRainSystem,
    TimeSandSystem,
    build_shadow_pixmap,
    circadian_breath_params,
    draw_focus_arc,
    draw_focus_pill,
    draw_watch_ripple,
    solar_shadow_profile,
)
from .journal import FocusJournal
from .lines import (
    LINES,
    LINES_DROP,
    LINES_FOCUS_DONE,
    LINES_PAT,
    LINES_PERCH_TASKBAR,
    LINES_PERCH_WINDOW,
    LINES_SEDENTARY,
    LINES_UNLOCK_WAKE,
    LINES_WAKE,
    format_chime_line,
    greeting_pool_for_hour,
)
from .paths import ASSETS_DIR
from .pose import POSE_FADE_MS, STRETCH_MS, YAWN_MS, PoseController, in_span as _in_span
from .sprites import all_sprites
from .win_hooks import (
    WM_WTSSESSION_CHANGE,
    WTS_SESSION_LOCK,
    WTS_SESSION_UNLOCK,
    WinEventWatcher,
    get_autostart_enabled,
    get_perch_window_target,
    is_fullscreen_active,
    register_session_notification,
    set_autostart_enabled,
    system_idle_seconds,
    unregister_session_notification,
)

DRAG_THRESHOLD = 8
EDGE_SNAP_PX = 18
BLINK_DURATION_MS = 145
REACTION_MS = 1280
LANDING_MS = 420
SWITCH_POP_MS = 220
WAKE_GLOW_MS = 460
CHIME_RIPPLE_MS = 1150
EAR_TWITCH_MS = 420
BUBBLE_DURATION_MS = 3500
BUBBLE_FADE_IN_MS = 150
BUBBLE_FADE_OUT_MS = 260

DEEP_IDLE_AFTER_MS = 12000
GAZE_SAMPLE_MS = 260
PAT_COOLDOWN_MS = 4200
DROP_LINE_COOLDOWN_MS = 15000
SEDENTARY_LIMIT_SEC = 50 * 60
SEDENTARY_BREAK_SEC = 180
NIGHT_AUTO_SLEEP_MS = 15 * 60 * 1000

# 预分配点击星光 (x_ratio, y_ratio, delay_ms, color, is_heart)
_GLINT_SPECS = (
    (0.88, 0.28, 0, "#cbb5fb", False),
    (0.95, 0.43, 85, "#f4cedc", False),
    (0.13, 0.34, 150, "#f4dbaa", False),
    (0.80, 0.19, 110, "#f2b8d0", True),
    (0.20, 0.22, 210, "#d2bdf9", True),
)

MENU_STYLE = """
QMenu {
    background: #282637;
    border: 1px solid #58526c;
    border-radius: 7px;
    padding: 5px;
    color: #f8f2ff;
}
QMenu::item { padding: 6px 25px 6px 22px; border-radius: 5px; }
QMenu::item:selected { background: #47405a; }
QMenu::item:disabled { color: #a7a0b4; }
QMenu::indicator { width: 9px; height: 9px; margin-left: 5px; }
QMenu::indicator:non-exclusive { border: 1px solid #9187a9; border-radius: 3px; }
QMenu::indicator:exclusive { border: 1px solid #9187a9; border-radius: 5px; }
QMenu::indicator:checked { background: #c1a7ef; border-color: #c1a7ef; }
QMenu::separator { height: 1px; background: #494359; margin: 4px 7px; }
"""


if sys.platform == "win32":
    class _WIN_MSG(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("message", wintypes.UINT),
            ("wParam", wintypes.WPARAM),
            ("lParam", wintypes.LPARAM),
            ("time", wintypes.DWORD),
            ("pt", wintypes.POINT),
        ]


class PetWindow(QWidget):
    def __init__(self, wake_message_id: int | None = None) -> None:
        super().__init__()
        self._wake_message_id = wake_message_id
        self._is_win_desktop = (
            sys.platform == "win32" and QGuiApplication.platformName().lower() == "windows"
        )
        self.settings = load_settings()
        self.scale = float(self.settings["scale"])
        self.current_state = "sleep" if self.settings["state"] == "sleep" else "idle"
        self.sprites = all_sprites(self.settings["art_style"])
        self._scaled_sprites: dict[str, QPixmap] = {}
        self._sprite_cache_key: tuple[int, int, float] | None = None
        self._shadow_pixmap: QPixmap | None = None
        self._shadow_cache_key: tuple[int, float, str] | None = None

        # 程序化微特效、姿态状态机与「瞬光手札」（均零 QObject）
        self._sand = TimeSandSystem()
        self._rain = TimeRainSystem()
        self._pose = PoseController()
        self._journal = FocusJournal()

        # Windows 原生事件感知状态（锁屏入眠、全屏避让、窗口栖居）
        self._closing = False
        self._suspending_win_hooks = False
        self._wts_hwnd = 0
        self._slept_by_lock = False
        self._in_fullscreen = False
        self._hidden_by_fullscreen = False
        self._perched_hwnd = 0
        self._home_pos: QPoint | None = None
        self._win_event_pending = False
        self._win_watcher = WinEventWatcher(self._on_win_event_raw)
        self._tracked_screens: list[QScreen] = []

        # 拖拽与二阶阻尼弹簧物理状态（纯浮点，零 Qt 对象）
        self._drag_offset: QPoint | None = None
        self._drag_start: QPoint | None = None
        self._dragged = False
        self._hovered = False
        self._cursor_local: QPointF | None = None
        self._drag_angle = 0.0
        self._drag_angle_vel = 0.0
        self._drag_target_angle = 0.0
        self._last_drag_x = 0
        self._last_tick_ms = 0

        # 动作时间锚点
        self._reaction_start = -REACTION_MS
        self._reaction_is_pat = False
        self._landing_start = -LANDING_MS
        self._wake_start = -WAKE_GLOW_MS
        self._chime_start = -CHIME_RIPPLE_MS
        self._switch_start = -SWITCH_POP_MS
        self._last_activity_ms = 0
        self._last_pat_ms = -PAT_COOLDOWN_MS
        self._last_drop_line_ms = -DROP_LINE_COOLDOWN_MS

        # 昼夜节律、报刻、久坐与时间沙漏状态
        now_dt = dt.datetime.now()
        self._current_hour = now_dt.hour
        self._last_chime_hour = now_dt.hour
        self._sedentary_poll_count = 0
        self._active_streak_sec = 0
        self._focus_start_ms = 0
        self._focus_end_ms = 0
        self._focus_total_min = 0

        # 待机生命感：眨眼、低频目光趋近、偶发抖耳
        self._blink = False
        self._blink_until = 0
        self._gaze_x = 0.0
        self._gaze_target_x = 0.0
        self._last_gaze_sample_ms = -GAZE_SAMPLE_MS
        self._twitch_start = -EAR_TWITCH_MS
        self._next_twitch = 0

        # 摸头手势追踪（头部悬停左右拂过）
        self._pat_last_x: int | None = None
        self._pat_dir = 0
        self._pat_flips = 0
        self._pat_window_start = 0

        # 气泡与台词去重
        self._bubble_text: str | None = None
        self._bubble_art: QPixmap | None = None
        self._bubble_rect = QRect()
        self._bubble_shown_at = -BUBBLE_DURATION_MS
        self._recent_lines: deque[str] = deque(maxlen=4)
        self._bubble_font = QFont("Microsoft YaHei UI", 10)
        self._sleep_font = QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold)
        self._focus_font = QFont("Microsoft YaHei UI", 8, QFont.Weight.DemiBold)
        self._appearance_panel: AppearancePanel | None = None

        self._clock = QElapsedTimer()
        self._clock.start()
        self._next_blink = self._new_blink_time(0)
        self._next_twitch = self._new_twitch_time(0)

        # 固定 4 个计时器（构造期一次性创建，全生命周期零增减）
        self._anim = QTimer(self)
        self._anim.timeout.connect(self._tick)
        self._bubble_timer = QTimer(self, singleShot=True)
        self._bubble_timer.timeout.connect(self._clear_bubble)
        self._reaction_timer = QTimer(self, singleShot=True)
        self._reaction_timer.timeout.connect(self._finish_reaction)
        self._housekeeping = QTimer(self)
        self._housekeeping.setTimerType(Qt.TimerType.CoarseTimer)
        self._housekeeping.setInterval(1000)
        self._housekeeping.timeout.connect(self._housekeeping_tick)

        self._build_ui()
        self._connect_screen_signals()
        self._restore_position()

    def _build_ui(self) -> None:
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.settings["always_on_top"])
        self.setWindowFlag(Qt.WindowTransparentForInput, self.settings["click_through"])
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)
        self.setWindowTitle("时寂")
        self.setWindowOpacity(float(self.settings["opacity"]))
        self._resize_pet()
        self._build_menu()

        self.tray = QSystemTrayIcon(self)
        icon = QIcon(str(Path(ASSETS_DIR) / "chibi_icon.png"))
        if icon.isNull():
            sprite = self.sprites["idle"].scaled(64, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            icon = QIcon(sprite)
        self.setWindowIcon(icon)
        self.tray.setIcon(icon)
        self.tray.setToolTip("时寂 · ShijiPet")
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._on_tray_activated)
        self._hide_action.setEnabled(QSystemTrayIcon.isSystemTrayAvailable())
        if self._hide_action.isEnabled():
            self.tray.show()

    def _connect_screen_signals(self) -> None:
        app = QGuiApplication.instance()
        if app is None:
            return
        app.screenAdded.connect(self._on_screen_added)
        app.screenRemoved.connect(self._on_screen_removed)
        app.primaryScreenChanged.connect(self._on_screen_changed)
        for screen in app.screens():
            self._watch_screen(screen)

    def _watch_screen(self, screen: QScreen | None) -> None:
        if screen is None or screen in self._tracked_screens:
            return
        screen.availableGeometryChanged.connect(self._on_screen_changed)
        self._tracked_screens.append(screen)

    def _on_screen_added(self, screen: QScreen) -> None:
        self._watch_screen(screen)
        self._on_screen_changed()

    def _on_screen_removed(self, screen: QScreen) -> None:
        if screen in self._tracked_screens:
            self._tracked_screens.remove(screen)
        try:
            screen.availableGeometryChanged.disconnect(self._on_screen_changed)
        except (RuntimeError, TypeError):
            pass
        self._on_screen_changed()

    def _disconnect_screen_signals(self) -> None:
        app = QGuiApplication.instance()
        if app is not None:
            for sig, slot in (
                (app.screenAdded, self._on_screen_added),
                (app.screenRemoved, self._on_screen_removed),
                (app.primaryScreenChanged, self._on_screen_changed),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
        for screen in self._tracked_screens:
            try:
                screen.availableGeometryChanged.disconnect(self._on_screen_changed)
            except (RuntimeError, TypeError):
                pass
        self._tracked_screens.clear()

    def _on_screen_changed(self, *_args) -> None:
        mode = self.settings["perch_mode"]
        if mode == "taskbar":
            self._snap_to_taskbar(persist=False)
        elif mode == "window":
            self._sync_window_perch(announce=False)
        else:
            self._clamp_to_screen()
        self._sync_appearance_panel()
        self._sync_animation()

    def _screen_refresh_hz(self) -> float:
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return 60.0
        hz = float(screen.refreshRate() or 60.0)
        return max(60.0, min(360.0, hz))

    def _active_fps_cap(self) -> int:
        mode = self.settings["fps_mode"]
        hz = self._screen_refresh_hz()
        if mode == "eco":
            return 30
        if mode == "balanced":
            return min(60, round(hz))
        return min(120, round(hz))

    def _focus_remaining_sec(self, now: int | None = None) -> int:
        if self._focus_end_ms <= 0:
            return 0
        t = self._clock.elapsed() if now is None else now
        return max(0, math.ceil((self._focus_end_ms - t) / 1000.0))

    def _focus_progress(self, now: int) -> float:
        if self._focus_end_ms <= 0:
            return 0.0
        span = max(1, self._focus_end_ms - self._focus_start_ms)
        return max(0.0, min(1.0, (self._focus_end_ms - now) / span))

    def _ensure_appearance_panel(self) -> AppearancePanel:
        if self._appearance_panel is None:
            self._appearance_panel = AppearancePanel(
                self,
                on_scale=self._set_scale,
                on_opacity=self._set_opacity,
                on_fps_mode=self._set_fps_mode,
                on_focus_start=self._start_focus_timer,
                on_focus_stop=self._stop_focus_timer,
            )
        return self._appearance_panel

    def _sync_appearance_panel(self) -> None:
        if self._appearance_panel is None:
            return
        self._appearance_panel.sync_values(
            scale=self.scale,
            opacity=float(self.settings["opacity"]),
            fps_mode=self.settings["fps_mode"],
            active_fps_cap=self._active_fps_cap(),
            focus_remaining_sec=self._focus_remaining_sec(),
            focus_total_min=self._focus_total_min,
            journal_summary=self._journal.summary(),
        )

    def _build_menu(self) -> None:
        self.menu = QMenu(self)
        self.menu.setStyleSheet(MENU_STYLE)
        self.menu.addAction("显示时寂", self._wake_show)
        self.menu.addSeparator()
        self._happy_action = self.menu.addAction("挥手打招呼", self._greet_from_menu)
        self._sleep_action = self.menu.addAction("打个盹", self._toggle_sleep)
        self.menu.addSeparator()
        self._act_top = self.menu.addAction("始终置顶")
        self._act_top.setCheckable(True)
        self._act_top.setChecked(self.settings["always_on_top"])
        self._act_top.toggled.connect(self._apply_always_on_top)

        art_menu = self.menu.addMenu("立绘")
        art_menu.setStyleSheet(MENU_STYLE)
        art_group = QActionGroup(art_menu)
        self._art_actions = {}
        for label, style in (("Q 版立绘", "chibi"), ("原版立绘", "original")):
            action = art_menu.addAction(label)
            action.setCheckable(True)
            art_group.addAction(action)
            action.setChecked(style == self.settings["art_style"])
            action.triggered.connect(lambda checked=False, selected=style: self._set_art_style(selected))
            self._art_actions[style] = action

        self._act_appearance = self.menu.addAction("外观与沙漏…", self._open_appearance_panel)

        perch_menu = self.menu.addMenu("伞沿栖居")
        perch_menu.setStyleSheet(MENU_STYLE)
        perch_group = QActionGroup(perch_menu)
        self._perch_actions = {}
        for label, mode in (("自由移动", "free"), ("贴合任务栏", "taskbar"), ("跟随活动窗口", "window")):
            action = perch_menu.addAction(label)
            action.setCheckable(True)
            perch_group.addAction(action)
            action.setChecked(mode == self.settings["perch_mode"])
            action.triggered.connect(lambda checked=False, selected=mode: self._set_perch_mode(selected))
            self._perch_actions[mode] = action
        perch_menu.addSeparator()
        self._act_edge_snap = perch_menu.addAction("拖拽靠近边缘磁吸")
        self._act_edge_snap.setCheckable(True)
        self._act_edge_snap.setChecked(self.settings["edge_snap"])
        self._act_edge_snap.toggled.connect(self._set_edge_snap)

        care_menu = self.menu.addMenu("陪伴与提醒")
        care_menu.setStyleSheet(MENU_STYLE)
        self._act_chime = care_menu.addAction("整点报刻微仪式")
        self._act_chime.setCheckable(True)
        self._act_chime.setChecked(self.settings["hourly_chime"])
        self._act_chime.toggled.connect(self._set_hourly_chime)

        self._act_sedentary = care_menu.addAction("久坐轻关照（50分钟）")
        self._act_sedentary.setCheckable(True)
        self._act_sedentary.setChecked(self.settings["sedentary_remind"])
        self._act_sedentary.toggled.connect(self._set_sedentary_remind)

        self._act_night_sleep = care_menu.addAction("深夜自动打盹")
        self._act_night_sleep.setCheckable(True)
        self._act_night_sleep.setChecked(self.settings["night_auto_sleep"])
        self._act_night_sleep.toggled.connect(self._set_night_auto_sleep)

        self._act_lock_sleep = care_menu.addAction("锁屏自动打盹")
        self._act_lock_sleep.setCheckable(True)
        self._act_lock_sleep.setChecked(self.settings["lock_auto_sleep"])
        self._act_lock_sleep.toggled.connect(self._set_lock_auto_sleep)

        care_menu.addSeparator()
        fs_group = QActionGroup(care_menu)
        self._fs_actions = {}
        for label, mode in (
            ("全屏避让：静默降耗", "quiet"),
            ("全屏避让：临时隐身", "hide"),
            ("全屏避让：关闭", "off"),
        ):
            action = care_menu.addAction(label)
            action.setCheckable(True)
            fs_group.addAction(action)
            action.setChecked(mode == self.settings["fullscreen_mode"])
            action.triggered.connect(lambda checked=False, selected=mode: self._set_fullscreen_mode(selected))
            self._fs_actions[mode] = action

        care_menu.addSeparator()
        self._act_autostart = care_menu.addAction("开机自动陪伴")
        self._act_autostart.setCheckable(True)
        self._act_autostart.setChecked(get_autostart_enabled() if self._is_win_desktop else False)
        self._act_autostart.toggled.connect(self._set_autostart)

        self._act_bubble = self.menu.addAction("点击显示台词")
        self._act_bubble.setCheckable(True)
        self._act_bubble.setChecked(self.settings["click_action"] == "bubble")
        self._act_bubble.toggled.connect(self._set_click_bubble)

        self._act_pass = self.menu.addAction("鼠标穿透（防误触）")
        self._act_pass.setCheckable(True)
        self._act_pass.setChecked(self.settings["click_through"])
        self._act_pass.toggled.connect(self._apply_click_through)

        motion_action = self.menu.addAction("减少动态")
        motion_action.setCheckable(True)
        motion_action.setChecked(self.settings["reduce_motion"])
        motion_action.toggled.connect(self._set_reduce_motion)

        self.menu.addAction("回到右下角", self._reset_position)
        self._hide_action = self.menu.addAction("隐藏到托盘", self.hide)
        self.menu.addSeparator()
        self.menu.addAction("退出", self._quit)
        self.menu.aboutToShow.connect(self._sync_menu)

    def _sync_menu(self) -> None:
        self._sleep_action.setText("叫醒时寂" if self.current_state == "sleep" else "打个盹")
        self._hide_action.setEnabled(self.isVisible() and self.tray.isVisible())
        self._act_pass.setEnabled(self.tray.isVisible() or self.settings["click_through"])
        scale_pct = round(self.scale * 100)
        op_pct = round(float(self.settings["opacity"]) * 100)
        rem = self._focus_remaining_sec()
        if rem > 0:
            mins, secs = divmod(rem, 60)
            self._act_appearance.setText(f"外观与沙漏（{scale_pct}% · {mins:02d}:{secs:02d}）")
        else:
            self._act_appearance.setText(f"外观与沙漏（{scale_pct}% · {op_pct}%）")
        if self._is_win_desktop:
            self._act_autostart.blockSignals(True)
            self._act_autostart.setChecked(get_autostart_enabled())
            self._act_autostart.blockSignals(False)
        apply_win_frosted_backdrop(self.menu, acrylic=False)

    def _open_appearance_panel(self) -> None:
        if not self.isVisible():
            self._wake_show()
        panel = self._ensure_appearance_panel()
        self._sync_appearance_panel()
        panel.popup_near(self)

    def _set_art_style(self, style: str) -> None:
        if self.settings["art_style"] == style:
            return
        now = self._clock.elapsed()
        self.sprites = all_sprites(style)
        self._scaled_sprites.clear()
        self._sprite_cache_key = None
        self._shadow_pixmap = None
        self._shadow_cache_key = None
        self._pose.reset_fade(clear_missing=True)
        self.settings["art_style"] = style
        self._art_actions[style].setChecked(True)
        self._blink = False
        self._blink_until = 0
        self._next_blink = self._new_blink_time(now)
        self._switch_start = now if not self.settings["reduce_motion"] else -SWITCH_POP_MS
        self._last_activity_ms = now
        self._sync_animation()
        self.update(self._animation_region())
        self._persist()

    def _set_fps_mode(self, mode: str) -> None:
        if mode not in ("eco", "balanced", "high"):
            return
        self.settings["fps_mode"] = mode
        self._last_activity_ms = self._clock.elapsed()
        self._sync_appearance_panel()
        self._sync_animation()
        self._persist()

    def _set_hourly_chime(self, enabled: bool) -> None:
        self.settings["hourly_chime"] = enabled
        self._last_chime_hour = dt.datetime.now().hour
        self._persist()

    def _set_sedentary_remind(self, enabled: bool) -> None:
        self.settings["sedentary_remind"] = enabled
        self._active_streak_sec = 0
        self._persist()

    def _set_night_auto_sleep(self, enabled: bool) -> None:
        self.settings["night_auto_sleep"] = enabled
        self._persist()

    def _set_lock_auto_sleep(self, enabled: bool) -> None:
        self.settings["lock_auto_sleep"] = enabled
        if not enabled:
            self._slept_by_lock = False
        self._persist()

    def _set_fullscreen_mode(self, mode: str) -> None:
        if mode not in VALID_FULLSCREEN_MODES:
            return
        self.settings["fullscreen_mode"] = mode
        self._fs_actions[mode].setChecked(True)
        self._persist()
        self._sync_win_hooks()
        if mode == "off":
            self._apply_fullscreen_state(False)
        else:
            self._refresh_fullscreen_state()

    def _set_perch_mode(self, mode: str) -> None:
        if mode not in VALID_PERCH_MODES:
            return
        changed = self.settings["perch_mode"] != mode
        self.settings["perch_mode"] = mode
        self._perch_actions[mode].setChecked(True)
        self._perched_hwnd = 0
        if mode == "window":
            self._home_pos = self.pos()
        elif mode == "taskbar":
            self._snap_to_taskbar(persist=False)
            if changed and self.settings["click_action"] == "bubble" and not self._in_fullscreen:
                self._show_bubble(self._pick_line(LINES_PERCH_TASKBAR))
        self._sync_win_hooks()
        if mode == "window":
            self._sync_window_perch(announce=changed)
        self._persist()

    def _set_edge_snap(self, enabled: bool) -> None:
        self.settings["edge_snap"] = enabled
        self._persist()

    def _set_autostart(self, enabled: bool) -> None:
        if not self._is_win_desktop:
            return
        ok = set_autostart_enabled(enabled)
        if not ok:
            self._act_autostart.blockSignals(True)
            self._act_autostart.setChecked(get_autostart_enabled())
            self._act_autostart.blockSignals(False)

    def _settle_expired_focus(
        self, now: int, now_dt: dt.datetime | None = None, *, notify: bool = True
    ) -> bool:
        """统一结算已到期的时间沙漏，防止在管家 tick 前停止/重开/退出时丢失已完成记录。"""
        if self._focus_end_ms <= 0 or self._focus_remaining_sec(now) > 0:
            return False
        completed_min = max(1, self._focus_total_min)
        self._focus_start_ms = 0
        self._focus_end_ms = 0
        self._focus_total_min = 0
        self._journal.record_session(completed_min, now_dt or dt.datetime.now())
        self._sync_appearance_panel()
        self._update_tray_tooltip()
        # 仅在当前可见、非全屏避让且非锁屏睡眠时播放完成动画，不破坏手动隐藏或锁屏入眠
        if (
            notify
            and self.isVisible()
            and not self._in_fullscreen
            and not self._hidden_by_fullscreen
            and not self._slept_by_lock
        ):
            self._wake_show()
            self._chime_start = now
            self._pose.trigger_stretch(now, not self.settings["reduce_motion"])
            self._happy(is_pat=False)
            self._show_bubble(self._pick_line(LINES_FOCUS_DONE))
        elif self.isVisible():
            # 全屏静默或静默结算时也要触发一次重绘，清掉脚底进度光环与悬停倒计时胶囊
            self.update(self._animation_region())
        self._sync_housekeeping()
        return True

    def _start_focus_timer(self, minutes: int) -> None:
        now = self._clock.elapsed()
        self._settle_expired_focus(now)
        mins = max(1, min(180, int(minutes)))
        self._focus_start_ms = now
        self._focus_end_ms = now + mins * 60 * 1000
        self._focus_total_min = mins
        self._last_activity_ms = now
        self._chime_start = now
        if self.current_state == "sleep":
            self._wake_show()
        self._sync_appearance_panel()
        self._sync_housekeeping()
        self._sync_animation()
        self._update_tray_tooltip()
        self._show_bubble(f"沙漏倒转了。这 {mins} 分钟，我安静陪着你。")
        self.update(self._animation_region())

    def _stop_focus_timer(self) -> None:
        if self._focus_end_ms <= 0:
            return
        now = self._clock.elapsed()
        if self._settle_expired_focus(now):
            return
        self._focus_start_ms = 0
        self._focus_end_ms = 0
        self._focus_total_min = 0
        self._last_activity_ms = now
        self._sync_appearance_panel()
        self._sync_housekeeping()
        self._sync_animation()
        self._update_tray_tooltip()
        self.update(self._animation_region())

    def _update_tray_tooltip(self) -> None:
        rem = self._focus_remaining_sec()
        if rem > 0:
            mins, secs = divmod(rem, 60)
            self.tray.setToolTip(f"时寂 · 专注剩余 {mins:02d}:{secs:02d}")
        else:
            self.tray.setToolTip("时寂 · ShijiPet")

    def _set_opacity(self, alpha: float, persist: bool = True) -> None:
        clamped = round(max(OPACITY_MIN, min(OPACITY_MAX, float(alpha))), 2)
        self.settings["opacity"] = clamped
        self.setWindowOpacity(clamped)
        self._sync_appearance_panel()
        if persist:
            self._persist()

    def _set_click_bubble(self, enabled: bool) -> None:
        self.settings["click_action"] = "bubble" if enabled else "happy"
        if not enabled:
            self._clear_bubble()
        self._persist()

    def _apply_click_through(self, enabled: bool) -> None:
        visible = self.isVisible()
        pos = self.pos()
        self._suspending_win_hooks = True
        try:
            self._release_session_hook()
            self.setWindowFlag(Qt.WindowTransparentForInput, enabled)
            self.settings["click_through"] = enabled
            self.move(pos)
            if visible:
                self.show()
        finally:
            self._suspending_win_hooks = False
        self._sync_win_hooks()
        self._persist()

    def _set_reduce_motion(self, enabled: bool) -> None:
        now = self._clock.elapsed()
        self.settings["reduce_motion"] = enabled
        self._blink = False
        self._drag_angle = self._drag_angle_vel = self._drag_target_angle = 0.0
        self._gaze_x = self._gaze_target_x = 0.0
        self._twitch_start = -EAR_TWITCH_MS
        self._switch_start = -SWITCH_POP_MS
        self._pose.reset_all()
        self._chime_start = -CHIME_RIPPLE_MS
        self._sand.reset()
        self._rain.reset(now)
        self._next_blink = self._new_blink_time(now)
        self._last_activity_ms = now
        self._sync_animation()
        self.update()
        self._persist()

    def _apply_always_on_top(self, on: bool) -> None:
        visible = self.isVisible()
        pos = self.pos()
        self._suspending_win_hooks = True
        try:
            self._release_session_hook()
            self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
            self.settings["always_on_top"] = on
            self.move(pos)
            if visible:
                self.show()
        finally:
            self._suspending_win_hooks = False
        self._sync_win_hooks()
        self._persist()

    # ---------------- 屏幕定位、边缘磁吸与伞沿栖居 ----------------

    def _default_corner_pos(self) -> QPoint | None:
        screen = QGuiApplication.primaryScreen()
        if screen is None:
            return None
        area = screen.availableGeometry()
        return QPoint(area.right() - self.width() - 23, area.bottom() - self.height() - 19)

    def _restore_position(self) -> None:
        pos = self.settings["pos"]
        if pos is not None:
            self.move(*pos)
        else:
            corner = self._default_corner_pos()
            if corner is not None:
                self.move(corner)
        self._clamp_to_screen()
        self._home_pos = self.pos()
        if self.settings["perch_mode"] == "taskbar":
            self._snap_to_taskbar(persist=False)

    def _reset_position(self) -> None:
        if self.settings["perch_mode"] == "window":
            self.settings["perch_mode"] = "free"
            self._perch_actions["free"].setChecked(True)
            self._sync_win_hooks()
        corner = self._default_corner_pos()
        if corner is not None:
            self.move(corner)
        self._clamp_to_screen()
        if self.settings["perch_mode"] == "taskbar":
            self._snap_to_taskbar(persist=False)
        self._home_pos = self.pos()
        self._last_activity_ms = self._clock.elapsed()
        self._persist()

    def _current_screen(self) -> QScreen | None:
        return QGuiApplication.screenAt(self.frameGeometry().center()) or QGuiApplication.primaryScreen()

    def _clamp_to_screen(self, screen: QScreen | None = None) -> None:
        target_screen = screen or self._current_screen()
        if target_screen is None:
            return
        area = target_screen.availableGeometry()
        x = max(area.left(), min(self.x(), area.right() - self.width() + 1))
        y = max(area.top(), min(self.y(), area.bottom() - self.height() + 1))
        self.move(x, y)

    def _apply_edge_snap(self, screen: QScreen | None = None) -> None:
        """自由拖动松手时，靠近屏幕边沿或任务栏顶边（<= EDGE_SNAP_PX）轻柔磁吸贴合。"""
        target_screen = screen or self._current_screen()
        if target_screen is None:
            return
        area = target_screen.availableGeometry()
        x, y = self.x(), self.y()
        left_edge = area.left()
        right_edge = area.right() - self.width() + 1
        bottom_edge = area.bottom() - self.height() + 1
        if abs(x - left_edge) <= EDGE_SNAP_PX:
            x = left_edge
        elif abs(x - right_edge) <= EDGE_SNAP_PX:
            x = right_edge
        if abs(y - bottom_edge) <= EDGE_SNAP_PX:
            y = bottom_edge
        if x != self.x() or y != self.y():
            self.move(x, y)

    def _compute_taskbar_perch_pos(self, screen: QScreen | None = None) -> QPoint | None:
        """计算当前屏幕任务栏边沿的安全停靠坐标（自动隐藏任务栏安全回落至底边）。"""
        target_screen = screen or self._current_screen()
        if target_screen is None:
            return None
        full = target_screen.geometry()
        area = target_screen.availableGeometry()
        max_x = area.right() - self.width() + 1
        max_y = area.bottom() - self.height() + 1
        x = max(area.left(), min(self.x(), max_x))
        y = max(area.top(), min(self.y(), max_y))

        if full.bottom() - area.bottom() >= 8:
            y = max_y
        elif area.top() - full.top() >= 8:
            y = area.top()
        elif area.left() - full.left() >= 8:
            x = area.left()
        elif full.right() - area.right() >= 8:
            x = max_x
        else:
            # 任务栏自动隐藏时默认贴合底边
            y = max_y
        return QPoint(x, y)

    def _snap_to_taskbar(self, persist: bool = False, screen: QScreen | None = None) -> None:
        pos = self._compute_taskbar_perch_pos(screen)
        if pos is not None and pos != self.pos():
            self.move(pos)
        if persist:
            self._persist()

    @staticmethod
    def _screen_for_device(device: str) -> QScreen | None:
        target = device.strip().lower()
        screens = QGuiApplication.screens()
        if not target:
            return screens[0] if len(screens) == 1 and not screens[0].name() else None
        for scr in screens:
            if scr.name().strip().lower() == target:
                return scr
        return None

    def _compute_window_perch_pos(self, target: dict) -> QPoint | None:
        """将 Win32 物理窗口边界按对应显示器 DPR 映射为 Qt 逻辑坐标，落在标题栏上沿偏右避开控制按钮。"""
        scr = self._screen_for_device(target.get("device", ""))
        if scr is None:
            return None
        l, t, r, _b = target["rect"]
        ml, mt, _mr, _mb = target["monitor_rect"]
        dpr = max(0.5, float(scr.devicePixelRatio() or 1.0))
        sg = scr.geometry()
        area = scr.availableGeometry()

        qt_left = sg.left() + round((l - ml) / dpr)
        qt_top = sg.top() + round((t - mt) / dpr)
        qt_right = sg.left() + round((r - ml) / dpr)

        foot_bottom = self._character_target_rect().bottom()
        y = qt_top - foot_bottom
        # 若窗口顶边距屏幕顶端空间不足以容纳时寂，安全回落而非裁切猫耳
        if y < area.top():
            return None
        max_y = area.bottom() - self.height() + 1
        y = min(y, max_y)

        btn_guard = round(118 * self.scale)
        preferred_x = qt_right - self.width() - btn_guard
        min_win_x = qt_left + 12
        max_win_x = max(min_win_x, qt_right - self.width() - 12)
        x = max(min_win_x, min(preferred_x, max_win_x))
        x = max(area.left(), min(x, area.right() - self.width() + 1))
        return QPoint(x, y)

    def _sync_window_perch(self, *, announce: bool = False) -> None:
        if self.settings["perch_mode"] != "window" or self._dragged or self._in_fullscreen:
            return
        if not self._is_win_desktop or not self.isVisible():
            return
        own_hwnd = int(self.winId()) if self.winId() else 0
        target = get_perch_window_target(own_hwnd)
        pos = self._compute_window_perch_pos(target) if target is not None else None
        if pos is not None and target is not None:
            prev_hwnd = self._perched_hwnd
            self._perched_hwnd = int(target["hwnd"])
            if pos != self.pos():
                self.move(pos)
            if announce and prev_hwnd != self._perched_hwnd and self.settings["click_action"] == "bubble":
                self._show_bubble(self._pick_line(LINES_PERCH_WINDOW))
            return
        # 无合适前台窗口（如桌面或最大化窗口）时回落到安全锚点
        self._perched_hwnd = 0
        fallback = self._compute_taskbar_perch_pos()
        if fallback is not None and fallback != self.pos():
            self.move(fallback)

    # ---------------- Windows 原生事件、锁屏与全屏感知 ----------------

    def _release_session_hook(self) -> None:
        if self._wts_hwnd:
            unregister_session_notification(self._wts_hwnd)
            self._wts_hwnd = 0

    @Slot()
    def _sync_win_hooks(self) -> None:
        if not self._is_win_desktop or self._closing or self._suspending_win_hooks:
            return
        hwnd = int(self.winId()) if self.winId() else 0
        if hwnd and hwnd != self._wts_hwnd:
            self._release_session_hook()
            if register_session_notification(hwnd):
                self._wts_hwnd = hwnd

        need_watcher = (
            (self.isVisible() or self._hidden_by_fullscreen)
            and (self.settings["fullscreen_mode"] != "off" or self.settings["perch_mode"] == "window")
        )
        if need_watcher:
            self._win_watcher.start(track_window_moves=(self.settings["perch_mode"] == "window"))
        else:
            self._win_watcher.stop()

    def _teardown_win_hooks(self) -> None:
        self._win_watcher.stop()
        self._release_session_hook()

    def _on_win_event_raw(self, _event_id: int, _hwnd: int) -> None:
        if self._closing or self._win_event_pending:
            return
        self._win_event_pending = True
        QMetaObject.invokeMethod(self, "_on_desktop_event", Qt.ConnectionType.QueuedConnection)

    @Slot()
    def _on_desktop_event(self) -> None:
        self._win_event_pending = False
        if self._closing:
            return
        self._refresh_fullscreen_state()
        if self.settings["perch_mode"] == "window" and not self._in_fullscreen:
            self._sync_window_perch(announce=False)

    def _refresh_fullscreen_state(self) -> None:
        if not self._is_win_desktop:
            return
        if self.settings["fullscreen_mode"] == "off":
            self._apply_fullscreen_state(False)
            return
        own_hwnd = int(self.winId()) if self.winId() else 0
        self._apply_fullscreen_state(is_fullscreen_active(own_hwnd))

    def _apply_fullscreen_state(self, active: bool) -> None:
        mode = self.settings["fullscreen_mode"]
        effective = bool(active and mode != "off")
        prev = self._in_fullscreen
        self._in_fullscreen = effective

        if mode == "hide":
            if effective and self.isVisible() and not self._dragged:
                self._hidden_by_fullscreen = True
                self._clear_bubble()
                self.hide()
                return
            if not effective and self._hidden_by_fullscreen:
                self._hidden_by_fullscreen = False
                self.show()
                self._sync_animation()
                self.update(self._animation_region())
                return
        elif self._hidden_by_fullscreen:
            # 用户在隐藏期间切回 quiet/off 时立即恢复
            self._hidden_by_fullscreen = False
            self.show()

        if effective != prev:
            if effective and mode == "quiet":
                self._clear_bubble()
                self._sand.reset()
            self._sync_animation()
            if self.isVisible():
                self.update(self._animation_region())

    @Slot()
    def _handle_session_lock(self) -> None:
        if self._closing or not self.settings["lock_auto_sleep"]:
            return
        if self.current_state != "sleep":
            self._slept_by_lock = True
            self._sleep(quiet=True)

    @Slot()
    def _handle_session_unlock(self) -> None:
        if self._closing:
            return
        now = self._clock.elapsed()
        self._last_activity_ms = now
        self._refresh_fullscreen_state()
        if not self._slept_by_lock:
            return
        self._slept_by_lock = False
        if not self.settings["lock_auto_sleep"] or self.current_state != "sleep":
            return
        if self.isVisible() and not self._hidden_by_fullscreen:
            self._wake_show()
            if self.settings["click_action"] == "bubble" and not self._in_fullscreen:
                self._show_bubble(self._pick_line(LINES_UNLOCK_WAKE))
        else:
            # 若锁屏前用户已手动隐藏到托盘，仅静默恢复为待机态而不突然弹窗
            self.current_state = "idle"
            self._persist()

    # ---------------- 持久化、缩放与后台管家 ----------------

    def _persist(self) -> None:
        self.settings["pos"] = [self.x(), self.y()]
        self.settings["state"] = "sleep" if self.current_state == "sleep" else "idle"
        self.settings["scale"] = round(self.scale, 2)
        save_settings(self.settings)

    def _resize_pet(self) -> None:
        self.setFixedSize(round(244 * self.scale), round(263 * self.scale))
        self._bubble_font.setPointSize(max(8, min(11, round(10 * self.scale**0.45))))
        self._focus_font.setPointSizeF(max(7.5, min(9.5, 8.2 * self.scale**0.4)))
        self._scaled_sprites.clear()
        self._sprite_cache_key = None
        self._shadow_pixmap = None
        self._shadow_cache_key = None
        self._pose.clear_buffer()

    def _set_scale(self, factor: float, persist: bool = True) -> None:
        factor = round(max(SCALE_MIN, min(SCALE_MAX, float(factor))), 2)
        if abs(self.scale - factor) < 0.005:
            if persist:
                self._persist()
            return
        center = self.x() + self.width() // 2
        bottom = self.y() + self.height()
        self.scale = factor
        self._resize_pet()
        self.move(center - self.width() // 2, bottom - self.height())
        if self.settings["perch_mode"] == "taskbar":
            self._snap_to_taskbar(persist=False)
        else:
            self._clamp_to_screen()
        self._sync_appearance_panel()
        if self._bubble_text:
            self._render_bubble()
        self._last_activity_ms = self._clock.elapsed()
        if persist:
            self._persist()
        self.update()

    def _sync_housekeeping(self) -> None:
        if self._closing:
            self._housekeeping.stop()
            return
        need = self.isVisible() or self._focus_end_ms > 0 or self._hidden_by_fullscreen
        if need and not self._housekeeping.isActive():
            self._housekeeping.start()
        elif not need and self._housekeeping.isActive():
            self._housekeeping.stop()

    def _housekeeping_tick(self) -> None:
        if self._closing:
            return
        now = self._clock.elapsed()
        now_dt = dt.datetime.now()
        self._current_hour = now_dt.hour

        # 0. 全屏避让兜底检测与窗口栖居校准
        self._refresh_fullscreen_state()
        if self.settings["perch_mode"] == "window" and not self._in_fullscreen:
            self._sync_window_perch(announce=False)

        # 1. 时间沙漏专注计时检查 + 记入「瞬光手札」
        if self._focus_end_ms > 0:
            rem = self._focus_remaining_sec(now)
            if self._appearance_panel is not None and self._appearance_panel.isVisible():
                self._appearance_panel.sync_focus(rem, self._focus_total_min)
            if self._settle_expired_focus(now, now_dt):
                return
            if rem % 5 == 0 or rem <= 10:
                self._update_tray_tooltip()
            if self.isVisible() and self.settings["reduce_motion"] and not self._in_fullscreen:
                self.update(self._animation_region())

        # 2. 整点报刻微仪式（不打断睡眠、拖动或全屏沉浸）
        if self.settings["hourly_chime"] and now_dt.hour != self._last_chime_hour:
            self._last_chime_hour = now_dt.hour
            if (
                self.isVisible()
                and self.current_state == "idle"
                and not self._dragged
                and not self._in_fullscreen
                and now_dt.minute <= 1
            ):
                self._chime_start = now
                self._last_activity_ms = now
                self._sync_animation()
                if self.settings["click_action"] == "bubble":
                    self._show_bubble(format_chime_line(now_dt.hour))
                self.update(self._animation_region())

        # 3. 久坐轻关照（每 10 秒轮询一次 GetLastInputInfo，零常驻开销）
        self._sedentary_poll_count += 1
        if self.settings["sedentary_remind"] and self._sedentary_poll_count % 10 == 0:
            idle_sec = system_idle_seconds()
            if idle_sec >= SEDENTARY_BREAK_SEC:
                self._active_streak_sec = 0
            else:
                self._active_streak_sec += 10
                if self._active_streak_sec >= SEDENTARY_LIMIT_SEC:
                    self._active_streak_sec = 0
                    if (
                        self.isVisible()
                        and not self._dragged
                        and not self._in_fullscreen
                        and self.current_state != "sleep"
                    ):
                        self._chime_start = now
                        self._last_activity_ms = now
                        self._sync_animation()
                        self._show_bubble(self._pick_line(LINES_SEDENTARY))

        # 4. 深夜自动乖乖打盹（23:00-04:59 静止 15 分钟且未在专注计时）
        if (
            self.settings["night_auto_sleep"]
            and (self._current_hour >= 23 or self._current_hour < 5)
            and self.isVisible()
            and self.current_state == "idle"
            and not self._dragged
            and self._focus_end_ms <= 0
            and now - self._last_activity_ms >= NIGHT_AUTO_SLEEP_MS
        ):
            self._sleep()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._closing:
            return
        now = self._clock.elapsed()
        self._last_tick_ms = now
        self._last_activity_ms = now
        self._next_blink = self._new_blink_time(now)
        self._next_twitch = self._new_twitch_time(now)
        self._rain.reset(now)
        self._sync_win_hooks()
        self._refresh_fullscreen_state()
        if not self.isVisible():
            return
        self._sync_housekeeping()
        self._sync_animation()

    def event(self, event) -> bool:
        if (
            event.type() == QEvent.Type.WinIdChange
            and self._is_win_desktop
            and not self._closing
            and not self._suspending_win_hooks
        ):
            QMetaObject.invokeMethod(self, "_sync_win_hooks", Qt.ConnectionType.QueuedConnection)
        return super().event(event)

    def hideEvent(self, event) -> None:
        self._anim.stop()
        self._blink = False
        self._hovered = False
        self._cursor_local = None
        self._reset_drag()
        self._pose.reset_fade()
        self._clear_bubble()
        if self._appearance_panel is not None:
            self._appearance_panel.hide()
        if not self._closing and not self._suspending_win_hooks:
            self._sync_win_hooks()
            self._sync_housekeeping()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._settle_expired_focus(self._clock.elapsed(), notify=False)
        self._closing = True
        self._anim.stop()
        self._bubble_timer.stop()
        self._reaction_timer.stop()
        self._housekeeping.stop()
        if self._appearance_panel is not None:
            self._appearance_panel.hide()
        self._teardown_win_hooks()
        self._disconnect_screen_signals()
        super().closeEvent(event)

    def enterEvent(self, event) -> None:
        self._hovered = True
        self._last_activity_ms = self._clock.elapsed()
        self._sync_animation()
        if self._focus_end_ms > 0:
            self.update(self._animation_region())
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._cursor_local = None
        self._pat_last_x = None
        if self._focus_end_ms > 0:
            self.update(self._animation_region())
        super().leaveEvent(event)

    @Slot()
    def _handle_external_wake(self) -> None:
        if self._closing:
            return
        if self.settings["click_through"]:
            self._act_pass.setChecked(False)
        self._wake_show()

    def nativeEvent(self, eventType, message):
        if sys.platform == "win32" and eventType == b"windows_generic_MSG":
            try:
                msg = _WIN_MSG.from_address(int(message))
                if self._wake_message_id and msg.message == self._wake_message_id:
                    QMetaObject.invokeMethod(
                        self, "_handle_external_wake", Qt.ConnectionType.QueuedConnection
                    )
                    return True, 0
                if msg.message == WM_WTSSESSION_CHANGE:
                    if msg.wParam == WTS_SESSION_LOCK:
                        QMetaObject.invokeMethod(
                            self, "_handle_session_lock", Qt.ConnectionType.QueuedConnection
                        )
                    elif msg.wParam == WTS_SESSION_UNLOCK:
                        QMetaObject.invokeMethod(
                            self, "_handle_session_unlock", Qt.ConnectionType.QueuedConnection
                        )
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    # ---------------- 动态帧率、物理步进与交互事件 ----------------

    @staticmethod
    def _new_blink_time(now: int) -> int:
        return now + random.randint(2900, 5200)

    @staticmethod
    def _new_twitch_time(now: int) -> int:
        return now + random.randint(9500, 17500)

    def _is_bubble_fading(self, now: int) -> bool:
        if self._bubble_art is None or self.settings["reduce_motion"]:
            return False
        age = now - self._bubble_shown_at
        return (0 <= age < BUBBLE_FADE_IN_MS) or (
            BUBBLE_DURATION_MS - BUBBLE_FADE_OUT_MS <= age <= BUBBLE_DURATION_MS
        )

    def _has_active_motion(self, now: int) -> bool:
        if self._dragged or self.current_state == "happy":
            return True
        if self._pose.has_active_motion(now):
            return True
        if _in_span(now, self._wake_start, WAKE_GLOW_MS):
            return True
        if _in_span(now, self._chime_start, CHIME_RIPPLE_MS):
            return True
        if _in_span(now, self._landing_start, LANDING_MS):
            return True
        if _in_span(now, self._switch_start, SWITCH_POP_MS):
            return True
        if _in_span(now, self._twitch_start, EAR_TWITCH_MS):
            return True
        if abs(self._drag_angle) > 0.12 or abs(self._drag_angle_vel) > 0.4:
            return True
        if self._is_bubble_fading(now):
            return True
        return False

    def _target_timer_spec(self, now: int) -> tuple[int, Qt.TimerType]:
        """按帧率档位与屏幕刷新率动态分配 (interval_ms, timer_type)，高刷丝滑与深空闲省电兼得。"""
        mode = self.settings["fps_mode"]
        hz = self._screen_refresh_hz()
        active = self._has_active_motion(now)

        if mode == "eco":
            if active:
                return 33, Qt.TimerType.CoarseTimer
            if self.current_state == "sleep":
                return 105, Qt.TimerType.CoarseTimer
            if now - self._last_activity_ms >= DEEP_IDLE_AFTER_MS and not self._blink and not self._hovered:
                return 110, Qt.TimerType.CoarseTimer
            return 64, Qt.TimerType.CoarseTimer

        if mode == "balanced":
            if active:
                return 16, Qt.TimerType.PreciseTimer
            if self.current_state == "sleep":
                return 86, Qt.TimerType.CoarseTimer
            if now - self._last_activity_ms >= DEEP_IDLE_AFTER_MS and not self._blink and not self._hovered:
                return 88, Qt.TimerType.CoarseTimer
            return 33, Qt.TimerType.CoarseTimer

        # high 模式：交互真 120 FPS（300Hz 屏 8ms Precise），待机 60 FPS，深空闲退回 Coarse 省电
        if active:
            interval = max(8, int(1000.0 / min(120.0, hz)))
            return interval, Qt.TimerType.PreciseTimer
        if self.current_state == "sleep":
            return 84, Qt.TimerType.CoarseTimer
        if now - self._last_activity_ms >= DEEP_IDLE_AFTER_MS and not self._blink and not self._hovered:
            return 80, Qt.TimerType.CoarseTimer
        idle_interval = max(16, int(1000.0 / min(60.0, hz)))
        return idle_interval, Qt.TimerType.PreciseTimer

    def _is_fullscreen_quiet(self) -> bool:
        return self._in_fullscreen and self.settings["fullscreen_mode"] == "quiet"

    def _sync_animation(self) -> None:
        if not self.isVisible() or self.settings["reduce_motion"] or self._is_fullscreen_quiet():
            self._anim.stop()
            return
        now = self._clock.elapsed()
        interval, timer_type = self._target_timer_spec(now)
        if not self._anim.isActive() or self._anim.interval() != interval or self._anim.timerType() != timer_type:
            self._anim.setTimerType(timer_type)
            self._anim.start(interval)

    def _character_target_rect(self) -> QRect:
        base_top = round(59 * self.scale)
        view = QRect(0, base_top, self.width(), self.height() - base_top).adjusted(
            8, round(8 * self.scale), -8, -round(11 * self.scale)
        )
        return _fit_keep_aspect(self.sprites["idle"].size(), view)

    def _tick(self) -> None:
        now = self._clock.elapsed()
        dt_sec = max(0.004, min(0.06, (now - self._last_tick_ms) / 1000.0))
        self._last_tick_ms = now

        # 眨眼 & 偶发抖耳 & 低频目光趋近
        if self.current_state == "idle" and not self._dragged:
            if now >= self._next_blink:
                self._blink_until = now + BLINK_DURATION_MS
                self._next_blink = self._new_blink_time(now)
            self._blink = now < self._blink_until

            if now >= self._next_twitch and not self._has_active_motion(now):
                self._twitch_start = now
                self._next_twitch = self._new_twitch_time(now)

            if now - self._last_gaze_sample_ms >= GAZE_SAMPLE_MS:
                self._last_gaze_sample_ms = now
                cursor = QCursor.pos()
                center = self.frameGeometry().center()
                dx = cursor.x() - center.x()
                dy = cursor.y() - center.y()
                if dx * dx + dy * dy < 560 * 560:
                    self._gaze_target_x = max(-1.0, min(1.0, dx / 260.0))
                else:
                    self._gaze_target_x = 0.0
            self._gaze_x += (self._gaze_target_x - self._gaze_x) * min(1.0, dt_sec * 5.0)
        else:
            self._blink = False
            self._gaze_target_x = 0.0
            self._gaze_x *= max(0.0, 1.0 - dt_sec * 6.0)

        # 二阶阻尼弹簧更新（拖动摆动 + 松手自然回正）
        if self._dragged or abs(self._drag_angle) > 0.05 or abs(self._drag_angle_vel) > 0.15:
            stiffness = 148.0 if self._dragged else 190.0
            damping = 14.2 if self._dragged else 15.8
            acc = (self._drag_target_angle - self._drag_angle) * stiffness - self._drag_angle_vel * damping
            self._drag_angle_vel += acc * dt_sec
            self._drag_angle += self._drag_angle_vel * dt_sec
            self._drag_angle = max(-16.0, min(16.0, self._drag_angle))
            if self._dragged:
                self._drag_target_angle *= math.exp(-dt_sec * 8.5)
            elif abs(self._drag_angle) < 0.05 and abs(self._drag_angle_vel) < 0.15:
                self._drag_angle = 0.0
                self._drag_angle_vel = 0.0

        # 可交互「时之沙」粒子步进（专注态下切换为温和下沉流向）
        if self.current_state == "idle" or self._dragged:
            self._sand.step(
                dt_sec=dt_sec,
                now=now,
                rect=self._character_target_rect(),
                scale=self.scale,
                cursor_local=self._cursor_local if self._hovered else None,
                is_dragged=self._dragged,
                focus_mode=(self._focus_end_ms > 0),
            )

        self._update_pose_fade(now, not self.settings["reduce_motion"])
        self._sync_animation()
        region = self._animation_region()
        if self._is_bubble_fading(now):
            region = region.united(self._bubble_rect)
        self.update(region)

    def _animation_region(self) -> QRect:
        # 留出额外顶部余量（46*scale），防止跳跃或大幅拖动倾斜时猫耳尖端被局部重绘裁切
        top = round(46 * self.scale)
        return QRect(0, top, self.width(), self.height() - top)

    def _is_in_head_zone(self, local_pos: QPoint) -> bool:
        anim = self._animation_region()
        if not anim.contains(local_pos):
            return False
        rel_y = (local_pos.y() - anim.top()) / max(1, anim.height())
        rel_x = (local_pos.x() - anim.left()) / max(1, anim.width())
        return 0.04 <= rel_y <= 0.44 and 0.18 <= rel_x <= 0.82

    def _track_head_pat(self, local_pos: QPoint) -> None:
        if self.current_state != "idle" or self._dragged or self._is_fullscreen_quiet():
            self._pat_flips = 0
            self._pat_last_x = None
            return
        if not self._is_in_head_zone(local_pos):
            self._pat_last_x = None
            return
        now = self._clock.elapsed()
        if now - self._last_pat_ms < PAT_COOLDOWN_MS:
            return
        x = local_pos.x()
        if self._pat_last_x is None:
            self._pat_last_x = x
            self._pat_dir = 0
            self._pat_flips = 0
            self._pat_window_start = now
            return
        dx = x - self._pat_last_x
        if abs(dx) < 7:
            return
        direction = 1 if dx > 0 else -1
        if now - self._pat_window_start > 1400:
            self._pat_flips = 0
            self._pat_window_start = now
        if self._pat_dir and direction != self._pat_dir:
            self._pat_flips += 1
        self._pat_dir = direction
        self._pat_last_x = x
        if self._pat_flips >= 3:
            self._pat_flips = 0
            self._pat_last_x = None
            self._pet_head()

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        start = event.globalPosition().toPoint()
        self._drag_offset = start - self.frameGeometry().topLeft()
        self._drag_start = start
        self._last_drag_x = start.x()
        self._last_activity_ms = self._clock.elapsed()
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        self._cursor_local = event.position()
        if self._drag_start is None or not event.buttons() & Qt.LeftButton:
            if not event.buttons():
                self._track_head_pat(event.position().toPoint())
            super().mouseMoveEvent(event)
            return
        cursor = event.globalPosition().toPoint()
        if not self._dragged and (cursor - self._drag_start).manhattanLength() > DRAG_THRESHOLD:
            self._dragged = True
            self._pat_flips = 0
            self._clear_bubble()
            self._last_activity_ms = self._clock.elapsed()
            self._sync_animation()
        if self._dragged:
            dx = self._last_drag_x - cursor.x()
            self._drag_target_angle = max(-12.5, min(12.5, dx * 0.42))
            self._last_drag_x = cursor.x()
            self.move(cursor - self._drag_offset)
            self.update(self._animation_region())
        event.accept()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._reset_drag()
            self._pet_head()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta != 0:
                step = 0.1 if delta > 0 else -0.1
                self._set_scale(self.scale + step)
                event.accept()
                return
        super().wheelEvent(event)

    def _reset_drag(self, keep_spring: bool = False) -> None:
        self._drag_start = self._drag_offset = None
        self._dragged = False
        self._drag_target_angle = 0.0
        if not keep_spring:
            self._drag_angle = 0.0
            self._drag_angle_vel = 0.0

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or self._drag_start is None:
            super().mouseReleaseEvent(event)
            return
        was_dragged = self._dragged
        self._reset_drag(keep_spring=was_dragged and not self.settings["reduce_motion"])
        if was_dragged:
            now = self._clock.elapsed()
            self._landing_start = now
            self._last_activity_ms = now
            if not self.settings["reduce_motion"]:
                self._sand.trigger_landing_burst()
            if self.settings["perch_mode"] == "window":
                # 手动拖离活动窗口时切回自由移动，避免与用户手势争抢位置
                self.settings["perch_mode"] = "free"
                self._perch_actions["free"].setChecked(True)
                self._perched_hwnd = 0
                self._sync_win_hooks()
            self._clamp_to_screen()
            if self.settings["perch_mode"] == "taskbar":
                self._snap_to_taskbar(persist=False)
            elif self.settings["edge_snap"]:
                self._apply_edge_snap()
            self._home_pos = self.pos()
            self._persist()
            self._refresh_fullscreen_state()
            if (
                self.isVisible()
                and self.current_state == "idle"
                and self.settings["click_action"] == "bubble"
                and not self._in_fullscreen
                and now - self._last_drop_line_ms >= DROP_LINE_COOLDOWN_MS
            ):
                self._last_drop_line_ms = now
                self._show_bubble(self._pick_line(LINES_DROP))
            if self.isVisible():
                self._sync_animation()
                self.update(self._animation_region())
        else:
            self._on_click()
        event.accept()

    def contextMenuEvent(self, event) -> None:
        self.menu.popup(event.globalPos())
        event.accept()

    # ---------------- 对话、状态切换与绘制 ----------------

    def _pick_line(self, pool: tuple[str, ...]) -> str:
        candidates = [line for line in pool if line not in self._recent_lines]
        choice = random.choice(candidates or list(pool))
        self._recent_lines.append(choice)
        return choice

    def _pick_greeting_line(self) -> str:
        pool = greeting_pool_for_hour(self._current_hour) if random.random() < 0.4 else LINES
        return self._pick_line(pool)

    def _on_click(self) -> None:
        self._last_activity_ms = self._clock.elapsed()
        if self.current_state == "sleep":
            self._wake_show()
            if self.settings["click_action"] == "bubble":
                self._show_bubble(self._pick_line(LINES_WAKE))
        else:
            self._happy(is_pat=False)
            if self.settings["click_action"] == "bubble":
                self._show_bubble(self._pick_greeting_line())

    def _pet_head(self) -> None:
        now = self._clock.elapsed()
        self._last_activity_ms = now
        self._last_pat_ms = now
        if self.current_state == "sleep":
            self._wake_show()
        self._happy(is_pat=True)
        if self.settings["click_action"] == "bubble":
            self._show_bubble(self._pick_line(LINES_PAT))

    def _greet_from_menu(self) -> None:
        if not self.isVisible():
            self.show()
        self._happy(is_pat=False)

    def _happy(self, is_pat: bool = False) -> None:
        was_sleeping = self.current_state == "sleep"
        now = self._clock.elapsed()
        self._blink = False
        self._slept_by_lock = False
        self._reaction_start = now
        self._reaction_is_pat = is_pat
        self._last_activity_ms = now
        self.current_state = "happy"
        self._reaction_timer.start(REACTION_MS)
        if was_sleeping:
            self._persist()
        self._sync_animation()
        self.update(self._animation_region())

    def _finish_reaction(self) -> None:
        if self.current_state == "happy":
            now = self._clock.elapsed()
            self.current_state = "idle"
            self._reaction_is_pat = False
            self._next_blink = self._new_blink_time(now)
            self._last_activity_ms = now
            self._sync_animation()
            self.update(self._animation_region())

    def _toggle_sleep(self) -> None:
        if self.current_state == "sleep":
            self._wake_show()
        else:
            self._slept_by_lock = False
            self._sleep()

    def _sleep(self, *, quiet: bool = False) -> None:
        was_awake = self.current_state != "sleep"
        now = self._clock.elapsed()
        self._reaction_timer.stop()
        self._blink = False
        self._clear_bubble()
        self.current_state = "sleep"
        if was_awake and not quiet and not self.settings["reduce_motion"]:
            self._pose.trigger_yawn(now, True)
        else:
            self._pose.clear_transitions()
        self._gaze_target_x = 0.0
        self._last_activity_ms = now
        self._sync_animation()
        self._persist()
        self.update(self._animation_region())

    def _wake_show(self) -> None:
        if self._closing:
            return
        was_sleeping = self.current_state == "sleep"
        now = self._clock.elapsed()
        self._reaction_timer.stop()
        self._slept_by_lock = False
        self.current_state = "idle"
        self._wake_start = now if was_sleeping else -WAKE_GLOW_MS
        self._pose.trigger_stretch(now, was_sleeping and not self.settings["reduce_motion"])
        self._next_blink = self._new_blink_time(now)
        self._last_activity_ms = now
        self._blink = False
        # 若当前正处于「全屏临时隐身」状态，静默刷新全屏标记且不闪现抢焦
        if self._is_win_desktop and self.settings["fullscreen_mode"] == "hide":
            own_hwnd = int(self.winId()) if self.winId() else 0
            if own_hwnd and is_fullscreen_active(own_hwnd):
                self._in_fullscreen = True
                self._hidden_by_fullscreen = True
                self._sync_win_hooks()
                self._sync_housekeeping()
                if was_sleeping:
                    self._persist()
                return
        self._hidden_by_fullscreen = False
        self.show()
        self.raise_()
        self._sync_animation()
        self.update(self._animation_region())
        if was_sleeping:
            self._persist()

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._wake_show()

    def _quit(self) -> None:
        self._settle_expired_focus(self._clock.elapsed(), notify=False)
        self._closing = True
        self._persist()
        self._teardown_win_hooks()
        self.tray.hide()
        QApplication.quit()

    def _show_bubble(self, text: str) -> None:
        now = self._clock.elapsed()
        self._bubble_text = text
        self._bubble_shown_at = now
        self._last_activity_ms = now
        self._render_bubble()
        self._bubble_timer.start(BUBBLE_DURATION_MS)
        self._sync_animation()

    def _wrap_text(self, text: str) -> list[str]:
        metrics = QFontMetrics(self._bubble_font)
        width = max(32, self.width() - 32)
        lines: list[str] = []
        line = ""
        for letter in text:
            if line and metrics.horizontalAdvance(line + letter) > width:
                lines.append(line)
                line = letter
            else:
                line += letter
        if line:
            lines.append(line)
        return lines[:3]

    def _render_bubble(self) -> None:
        old_rect = QRect(self._bubble_rect)
        if not self._bubble_text:
            self._bubble_art = None
            self._bubble_rect = QRect()
            if not old_rect.isEmpty():
                self.update(old_rect)
            return
        lines = self._wrap_text(self._bubble_text)
        metrics = QFontMetrics(self._bubble_font)
        line_h = metrics.height() + 2
        pad_x, pad_y = 10, 7
        text_w = max(metrics.horizontalAdvance(line) for line in lines)
        box_w = min(self.width() - 12, text_w + pad_x * 2)
        box_h = len(lines) * line_h + pad_y * 2
        tail = 7
        dpr = min(self.devicePixelRatioF(), 3.0)
        canvas = QPixmap(round((box_w + 2) * dpr), round((box_h + tail + 2) * dpr))
        canvas.setDevicePixelRatio(dpr)
        canvas.fill(Qt.transparent)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(self._bubble_font)
        box = QRectF(1, 1, box_w, box_h)
        painter.setPen(QPen(QColor(216, 198, 246, 175), 1.25))
        painter.setBrush(QColor(34, 30, 48, 224))
        painter.drawRoundedRect(box, 10, 10)
        cx = box.center().x()
        painter.setPen(Qt.NoPen)
        painter.drawPolygon(
            QPolygonF([QPointF(cx - 5, box.bottom() - 1), QPointF(cx + 5, box.bottom() - 1), QPointF(cx, box.bottom() + tail)])
        )
        painter.setPen(QColor("#f8f2ff"))
        y = box.top() + pad_y + metrics.ascent()
        for line in lines:
            painter.drawText(QPointF(box.left() + pad_x, y), line)
            y += line_h
        painter.end()
        self._bubble_art = canvas
        self._bubble_rect = QRect((self.width() - (box_w + 2)) // 2, 1, box_w + 2, box_h + tail + 2)
        self.update(old_rect.united(self._bubble_rect) if not old_rect.isEmpty() else self._bubble_rect)

    def _clear_bubble(self) -> None:
        self._bubble_timer.stop()
        self._bubble_text = None
        self._render_bubble()

    def _bubble_opacity_and_lift(self, now: int) -> tuple[float, float]:
        if self.settings["reduce_motion"]:
            return 1.0, 0.0
        age = now - self._bubble_shown_at
        if age < 0:
            return 1.0, 0.0
        if age < BUBBLE_FADE_IN_MS:
            t = age / BUBBLE_FADE_IN_MS
            eased = 1.0 - (1.0 - t) ** 2
            return eased, (1.0 - eased) * 4.0
        remain = BUBBLE_DURATION_MS - age
        if remain < BUBBLE_FADE_OUT_MS:
            t = max(0.0, remain / BUBBLE_FADE_OUT_MS)
            return t, 0.0
        return 1.0, 0.0

    def _sprite_at_size(self, state: str, target: QRect) -> QPixmap:
        dpr = min(self.devicePixelRatioF(), 3.0)
        key = (target.width(), target.height(), dpr)
        if self._sprite_cache_key != key:
            self._scaled_sprites.clear()
            self._sprite_cache_key = key
        if state not in self._scaled_sprites:
            sprite = self.sprites[state]
            width = round(target.width() * dpr)
            height = round(target.height() * dpr)
            if width < sprite.width() or height < sprite.height():
                sprite = sprite.scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self._scaled_sprites[state] = sprite
        return self._scaled_sprites[state]

    def _contact_shadow(self, target_width: int) -> tuple[QPixmap, float, float]:
        """日影随刻：按小时段缓存柔和脚底投影，返回 (pixmap, 水平偏移比, 宽度系数)。"""
        bucket, offset_x, stretch_x, core, mid = solar_shadow_profile(self._current_hour)
        dpr = min(self.devicePixelRatioF(), 3.0)
        sw = max(24, round(target_width * 0.62))
        sh = max(8, round(sw * 0.2))
        key = (sw, dpr, bucket)
        if self._shadow_pixmap is None or self._shadow_cache_key != key:
            self._shadow_pixmap = build_shadow_pixmap(sw, sh, dpr, core, mid)
            self._shadow_cache_key = key
        return self._shadow_pixmap, offset_x, stretch_x

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        now = self._clock.elapsed()
        if event.rect().intersects(self._animation_region()):
            self._draw_character(painter, now)
        if self._bubble_art is not None and event.rect().intersects(self._bubble_rect):
            opacity, lift = self._bubble_opacity_and_lift(now)
            painter.save()
            painter.setOpacity(opacity)
            painter.drawPixmap(QPointF(self._bubble_rect.left(), self._bubble_rect.top() + lift), self._bubble_art)
            painter.restore()
        painter.end()

    def _resolve_sprite_key(self, pose: str) -> str:
        return self._pose.resolve_sprite_key(pose, self.settings["art_style"], self.sprites)

    def _resolve_pose(self, now: int, moving: bool) -> str:
        return self._pose.resolve_pose(
            now=now,
            moving=moving,
            current_state=self.current_state,
            dragged=self._dragged,
            blink=self._blink,
            reaction_is_pat=self._reaction_is_pat,
            focus_active=(self._focus_end_ms > 0),
            style=self.settings["art_style"],
            sprites=self.sprites,
        )

    def _update_pose_fade(self, now: int, moving: bool) -> str:
        return self._pose.update_pose_fade(
            now=now,
            moving=moving,
            current_state=self.current_state,
            dragged=self._dragged,
            blink=self._blink,
            reaction_is_pat=self._reaction_is_pat,
            focus_active=(self._focus_end_ms > 0),
            style=self.settings["art_style"],
            sprites=self.sprites,
        )

    def _draw_character(self, painter: QPainter, now: int) -> None:
        moving = not self.settings["reduce_motion"] and not self._is_fullscreen_quiet()
        state = self.current_state
        pose = self._update_pose_fade(now, moving)

        target = self._character_target_rect()
        sprite = self._sprite_at_size(pose, target)
        dx, dy, angle, stretch = self._motion(now) if moving else (0.0, 0.0, 0.0, 0.0)

        # 1. 日影随刻脚底投影（零矢量重绘，仅单次 blit）
        shadow, solar_ox, solar_sx = self._contact_shadow(target.width())
        sw = shadow.width() / shadow.devicePixelRatio()
        sh = shadow.height() / shadow.devicePixelRatio()
        lift_ratio = max(0.0, min(1.0, -dy / 14.0))
        s_scale_x = (0.76 if self._dragged else 1.0) * (1.0 - lift_ratio * 0.22) * (1.0 - stretch * 0.7) * solar_sx
        s_scale_y = (0.76 if self._dragged else 1.0) * (1.0 - lift_ratio * 0.22) * (1.0 - stretch * 0.7)
        shadow_alpha = (0.45 if self._dragged else 1.0) * (1.0 - lift_ratio * 0.45)
        painter.save()
        painter.setOpacity(max(0.15, min(1.0, shadow_alpha)))
        cx = target.center().x() + 0.5 + (dx * 0.4 + target.width() * solar_ox) * self.scale
        cy = target.bottom() + 1.0
        painter.drawPixmap(
            QRectF(cx - sw * s_scale_x / 2.0, cy - sh * s_scale_y / 2.0, sw * s_scale_x, sh * s_scale_y),
            shadow,
            QRectF(shadow.rect()),
        )
        painter.restore()

        # 2. 时间沙漏脚底专注进度光环（位于脚底后层，零裁切）
        if self._focus_end_ms > 0:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing, True)
            draw_focus_arc(
                painter,
                target,
                self.height(),
                self.scale,
                self._focus_progress(now),
            )
            painter.restore()

        # 3. 主立绘位图（支持 125ms 预乘柔和交叉淡化，关闭矢量抗锯齿以减轻合成负载）
        pivot = QPointF(target.center().x() + 0.5, target.bottom() + 0.5)
        dst_rect = QRectF(target).translated(-pivot)
        painter.save()
        painter.translate(pivot + QPointF(dx * self.scale, dy * self.scale))
        painter.rotate(angle)
        painter.scale(1.0 - stretch * 0.58, 1.0 + stretch)
        alpha = self._pose.fade_alpha(now, moving, self.sprites)
        if alpha is not None and self._pose.prev_pose is not None:
            prev_sprite = self._sprite_at_size(self._pose.prev_pose, target)
            blended = self._pose.blend_fade_image(prev_sprite, sprite, alpha)
            painter.drawImage(dst_rect, blended, QRectF(blended.rect()))
        else:
            painter.drawPixmap(dst_rect, sprite, QRectF(sprite.rect()))
        painter.restore()

        # 3.5 专注悬停前景倒计时胶囊（清晰浮于前景）
        if self._focus_end_ms > 0 and self._hovered:
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing, True)
            draw_focus_pill(
                painter,
                target,
                self.height(),
                self._focus_remaining_sec(now),
                self._focus_font,
            )
            painter.restore()

        # 4. 矢量微特效（仅此阶段开启 Antialiasing）
        if moving:
            painter.setRenderHint(QPainter.Antialiasing, True)
            art_style = self.settings["art_style"]
            if self._dragged:
                self._sand.draw(painter, target, now, self.scale, is_dragged=True)
            elif state == "idle":
                self._sand.draw(painter, target, now, self.scale, is_dragged=False)
                self._rain.draw(painter, target, now, self.scale, art_style)
                if _in_span(now, self._wake_start, WAKE_GLOW_MS):
                    draw_watch_ripple(painter, target, now - self._wake_start, WAKE_GLOW_MS, self.scale, art_style, False)
                if _in_span(now, self._chime_start, CHIME_RIPPLE_MS):
                    draw_watch_ripple(
                        painter, target, now - self._chime_start, CHIME_RIPPLE_MS, self.scale, art_style, True
                    )
            elif state == "happy":
                self._draw_glints(painter, target, now - self._reaction_start)
                if _in_span(now, self._chime_start, CHIME_RIPPLE_MS):
                    draw_watch_ripple(
                        painter, target, now - self._chime_start, CHIME_RIPPLE_MS, self.scale, art_style, True
                    )
            elif state == "sleep":
                self._draw_sleep(painter, target, now)

    def _motion(self, now: int) -> tuple[float, float, float, float]:
        switch_stretch = 0.0
        if _in_span(now, self._switch_start, SWITCH_POP_MS):
            st = (now - self._switch_start) / SWITCH_POP_MS
            switch_stretch = 0.045 * math.sin(math.pi * st) * (1.0 - st * 0.35)

        if self._dragged:
            return 0.0, -5.0, self._drag_angle, 0.018 + switch_stretch

        if self.current_state == "happy":
            age = (now - self._reaction_start) / 1000.0
            lift = math.sin(math.pi * min(age / 0.42, 1.0))
            sway_freq = 3.6 if self._reaction_is_pat else 3.1
            sway_amp = 4.8 if self._reaction_is_pat else 4.0
            sway = math.sin(age * math.tau * sway_freq) * max(0.0, 1.0 - age / 1.15)
            return 0.0, -8.2 * lift, sway_amp * sway + self._drag_angle * 0.4, 0.025 * lift + switch_stretch

        if _in_span(now, self._wake_start, LANDING_MS):
            t = (now - self._wake_start) / LANDING_MS
            arc = math.sin(math.pi * t)
            return 0.0, -5.5 * arc, -2.1 * arc, 0.055 * arc + switch_stretch

        if _in_span(now, self._landing_start, LANDING_MS):
            t = (now - self._landing_start) / LANDING_MS
            squash = -0.075 * math.sin(math.pi * min(t * 1.45, 1.0)) * math.exp(-t * 2.1)
            rebound = 0.022 * math.sin(math.pi * max(0.0, (t - 0.45) / 0.55))
            return 0.0, 0.0, self._drag_angle, squash + rebound + switch_stretch

        if self.current_state == "sleep":
            cycle_ms, amp = circadian_breath_params(self._current_hour, is_sleep=True)
            phase = math.tau * now / cycle_ms
            return 0.0, 0.0, 0.25 * math.sin(phase * 0.5), 0.019 * amp * math.sin(phase) + switch_stretch

        # 待机 / 专注伴学：昼夜呼吸节律（专注时更沉静柔和）+ 错相微摆 + 偶发抖耳 + 低频看向光标
        cycle_ms, amp = circadian_breath_params(self._current_hour, is_sleep=False)
        if self._focus_end_ms > 0:
            cycle_ms = max(cycle_ms, 4800.0)
            amp *= 0.76
        phase = math.tau * now / cycle_ms
        secondary = 0.42 * amp * math.sin(math.tau * now / 2300.0 + 0.8)
        twitch = 0.0
        if _in_span(now, self._twitch_start, EAR_TWITCH_MS):
            tt = (now - self._twitch_start) / EAR_TWITCH_MS
            twitch = 1.9 * math.sin(tt * math.tau * 2.0) * (1.0 - tt)
        dx = self._gaze_x * 2.1
        dy = -1.35 * amp * (1.0 + math.sin(phase))
        angle = 0.36 * amp * math.sin(phase) + secondary + twitch + self._gaze_x * 1.45 + self._drag_angle
        stretch = 0.017 * amp * math.sin(phase) + switch_stretch
        return dx, dy, angle, stretch

    def _draw_glints(self, painter: QPainter, rect: QRect, elapsed: int) -> None:
        painter.setPen(Qt.NoPen)
        for rx, ry, delay, hex_color, is_heart in _GLINT_SPECS:
            if is_heart and not self._reaction_is_pat and delay > 120:
                continue
            progress = (elapsed - delay) / 880.0
            if not 0.0 < progress < 1.0:
                continue
            strength = math.sin(math.pi * progress)
            brush = QColor(hex_color)
            brush.setAlpha(round(240 * strength))
            painter.setBrush(brush)
            cx = rect.left() + rect.width() * rx
            cy = rect.top() + rect.height() * ry - 12.0 * progress * self.scale
            if is_heart:
                size = (3.6 + 2.8 * strength) * self.scale
                _draw_mini_heart(painter, cx, cy, size)
            else:
                span = (3.0 + 4.2 * strength) * self.scale
                inset = span * 0.30
                painter.drawPolygon(
                    QPolygonF(
                        [
                            QPointF(cx, cy - span),
                            QPointF(cx + inset, cy - inset),
                            QPointF(cx + span, cy),
                            QPointF(cx + inset, cy + inset),
                            QPointF(cx, cy + span),
                            QPointF(cx - inset, cy + inset),
                            QPointF(cx - span, cy),
                            QPointF(cx - inset, cy - inset),
                        ]
                    )
                )

    def _draw_sleep(self, painter: QPainter, rect: QRect, now: int) -> None:
        origin = QPointF(rect.left() + rect.width() * 0.76, rect.bottom() - rect.height() * 0.56)
        for index in range(3):
            progress = ((now + index * 620) % 1860) / 1860.0
            strength = math.sin(math.pi * progress)
            color = QColor("#c9b6ee")
            color.setAlpha(round(225 * strength))
            painter.setPen(QPen(color))
            self._sleep_font.setPointSizeF(max(7.5, (8.0 + 3.4 * progress) * (self.scale**0.45)))
            painter.setFont(self._sleep_font)
            drift_x = (14.0 * progress + 4.5 * math.sin(progress * math.tau)) * self.scale
            drift_y = -25.0 * progress * self.scale
            glyph = "Z" if index == 1 else "z"
            painter.drawText(origin + QPointF(drift_x, drift_y), glyph)


def _draw_mini_heart(painter: QPainter, cx: float, cy: float, size: float) -> None:
    path = QPainterPath()
    path.moveTo(cx, cy + size * 0.65)
    path.cubicTo(cx - size * 1.15, cy + size * 0.05, cx - size * 0.95, cy - size * 0.85, cx, cy - size * 0.25)
    path.cubicTo(cx + size * 0.95, cy - size * 0.85, cx + size * 1.15, cy + size * 0.05, cx, cy + size * 0.65)
    painter.drawPath(path)


def _fit_keep_aspect(size: QSize, bounds: QRect) -> QRect:
    if size.width() <= 0 or size.height() <= 0 or bounds.width() <= 0 or bounds.height() <= 0:
        return QRect(bounds)
    ratio = min(bounds.width() / size.width(), bounds.height() / size.height())
    width = max(1, round(size.width() * ratio))
    height = max(1, round(size.height() * ratio))
    return QRect(bounds.left() + (bounds.width() - width) // 2, bounds.bottom() - height + 1, width, height)
