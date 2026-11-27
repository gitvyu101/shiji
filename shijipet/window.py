"""时寂桌面窗口、物理动作、微特效与菜单（v0.4）。"""
from __future__ import annotations

from collections import deque
import ctypes
import datetime as dt
import math
from pathlib import Path
import random
import sys

from PySide6.QtCore import QElapsedTimer, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QActionGroup,
    QBrush,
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
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from .config import SCALE_MAX, SCALE_MIN, load_settings, save_settings
from .paths import ASSETS_DIR
from .sprites import all_sprites

DRAG_THRESHOLD = 8
BREATH_CYCLE_MS = 3800
SLEEP_BREATH_CYCLE_MS = 4800
BLINK_DURATION_MS = 145
REACTION_MS = 1280
LANDING_MS = 420
SWITCH_POP_MS = 220
WAKE_GLOW_MS = 440
EAR_TWITCH_MS = 420
BUBBLE_DURATION_MS = 3300
BUBBLE_FADE_IN_MS = 160
BUBBLE_FADE_OUT_MS = 260

# 自适应帧率：主动交互丝滑，平稳待机自动降频保低占用
ACTIVE_FRAME_MS = 18
IDLE_FRAME_MS = 44
DEEP_IDLE_FRAME_MS = 86
DEEP_IDLE_AFTER_MS = 12000
SLEEP_FRAME_MS = 84

GAZE_SAMPLE_MS = 320
PAT_COOLDOWN_MS = 4200
DROP_LINE_COOLDOWN_MS = 15000

# 保留 LINES 常量名兼容外部引用
LINES = (
    "你回来了。那就多停留一刻吧。",
    "听见了吗？雨停在伞沿上。",
    "这只怀表不走了。我还是会记得今天。",
    "忙完这一页，就给自己留一点时间吧。",
    "万物皆有定时，而我只是见证。",
    "我也在这里。慢慢来。",
    "时间不会倒流，但这一秒可以慢一点。",
    "别怕走神……连怀表都在休息。",
)

LINES_MORNING = (
    "早安。今天的时间线，看起来很安静。",
    "晨光落下来了。不急，先醒一醒神吧。",
    "新的一页开始了，我在这里看着。",
)

LINES_AFTERNOON = (
    "午后的光影走得很慢，顺便歇一口气吧。",
    "忙完这一页，就给自己留一点时间吧。",
    "伞下很凉快，要不要停下来喝口水？",
)

LINES_EVENING = (
    "天色暗下来了。今天也辛苦你了。",
    "傍晚的空气里，总有一点旧时光的味道。",
    "我也在这里。慢慢来。",
)

LINES_LATE_NIGHT = (
    "指针停了，但夜已经深了……早些休息吧。",
    "这么晚还亮着屏幕吗？我陪你再待一会儿就好。",
    "深夜的时间流得很轻，别把自己累坏了。",
)

LINES_WAKE = (
    "唔……现在是哪一刻？",
    "嗯？我好像听见怀表响了一声……",
    "……醒了。刚才那段空白，很安静。",
)

LINES_PAT = (
    "……耳尖有点痒。不过，可以再停一会儿。",
    "这种温度，在别的时间线里很少见。",
    "嗯……被你这样摸着，时间好像真的慢了一点。",
    "伞先靠着吧，这一刻不需要遮雨。",
)

LINES_DROP = (
    "站稳了。……下次轻一点就好。",
    "换到这边看桌面了吗？视野还不错。",
    "嗯，落在这个角落刚刚好。",
)

# 预分配常量表（零运行时分配）：待机「时之沙」碎光 (x_ratio, y_ratio, phase, period_ms, radius, hex_color)
_TIME_SAND_SPECS = (
    (0.14, 0.72, 0.2, 5400, 1.8, "#d8cef0"),
    (0.86, 0.66, 1.7, 6100, 1.6, "#ebd7a7"),
    (0.20, 0.45, 3.1, 4900, 1.4, "#eef0f8"),
    (0.84, 0.36, 4.4, 5700, 1.7, "#cbb5fb"),
    (0.52, 0.22, 2.5, 6500, 1.3, "#f4cedc"),
)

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


class PetWindow(QWidget):
    def __init__(self, wake_message_id: int | None = None) -> None:
        super().__init__()
        self._wake_message_id = wake_message_id
        self.settings = load_settings()
        self.scale = float(self.settings["scale"])
        self.current_state = "sleep" if self.settings["state"] == "sleep" else "idle"
        self.sprites = all_sprites(self.settings["art_style"])
        self._scaled_sprites: dict[str, QPixmap] = {}
        self._sprite_cache_key: tuple[int, int, float] | None = None
        self._shadow_pixmap: QPixmap | None = None
        self._shadow_cache_key: tuple[int, float] | None = None

        # 拖拽与二阶阻尼弹簧物理状态（纯浮点，零 Qt 对象）
        self._drag_offset: QPoint | None = None
        self._drag_start: QPoint | None = None
        self._dragged = False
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
        self._switch_start = -SWITCH_POP_MS
        self._last_activity_ms = 0
        self._last_pat_ms = -PAT_COOLDOWN_MS
        self._last_drop_line_ms = -DROP_LINE_COOLDOWN_MS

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
        self._sleep_font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)

        self._clock = QElapsedTimer()
        self._clock.start()
        self._next_blink = self._new_blink_time(0)
        self._next_twitch = self._new_twitch_time(0)
        self._anim = QTimer(self)
        self._anim.timeout.connect(self._tick)
        self._bubble_timer = QTimer(self, singleShot=True)
        self._bubble_timer.timeout.connect(self._clear_bubble)
        self._reaction_timer = QTimer(self, singleShot=True)
        self._reaction_timer.timeout.connect(self._finish_reaction)

        self._build_ui()
        self._connect_screen_signals()
        self._restore_position()

    def _build_ui(self) -> None:
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.settings["always_on_top"])
        self.setWindowFlag(Qt.WindowTransparentForInput, self.settings["click_through"])
        self.setAttribute(Qt.WA_TranslucentBackground)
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
        if app is not None:
            app.screenRemoved.connect(self._on_screen_changed)
            app.primaryScreenChanged.connect(self._on_screen_changed)

    def _disconnect_screen_signals(self) -> None:
        app = QGuiApplication.instance()
        if app is not None:
            for sig in (app.screenRemoved, app.primaryScreenChanged):
                try:
                    sig.disconnect(self._on_screen_changed)
                except (RuntimeError, TypeError):
                    pass

    def _on_screen_changed(self, *_args) -> None:
        self._clamp_to_screen()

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

        size_menu = self.menu.addMenu("大小")
        size_menu.setStyleSheet(MENU_STYLE)
        group = QActionGroup(size_menu)
        self._size_actions = {}
        for label, factor in (("小", 0.8), ("中", 1.0), ("大", 1.3)):
            action = size_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(abs(self.scale - factor) < 0.01)
            action.triggered.connect(lambda checked=False, size=factor: self._set_scale(size))
            group.addAction(action)
            self._size_actions[factor] = action

        opacity_menu = self.menu.addMenu("透明度")
        opacity_menu.setStyleSheet(MENU_STYLE)
        opacity_group = QActionGroup(opacity_menu)
        self._opacity_actions = {}
        for label, value in (("100%（不透明）", 1.0), ("85%（轻透）", 0.85), ("70%（伴读）", 0.7)):
            action = opacity_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(abs(float(self.settings["opacity"]) - value) < 0.02)
            action.triggered.connect(lambda checked=False, alpha=value: self._set_opacity(alpha))
            opacity_group.addAction(action)
            self._opacity_actions[value] = action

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

    def _set_art_style(self, style: str) -> None:
        if self.settings["art_style"] == style:
            return
        now = self._clock.elapsed()
        self.sprites = all_sprites(style)
        self._scaled_sprites.clear()
        self._sprite_cache_key = None
        self._shadow_pixmap = None
        self._shadow_cache_key = None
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

    def _set_opacity(self, alpha: float) -> None:
        clamped = round(max(0.4, min(1.0, float(alpha))), 2)
        self.settings["opacity"] = clamped
        self.setWindowOpacity(clamped)
        for value, action in self._opacity_actions.items():
            action.setChecked(abs(clamped - value) < 0.02)
        self._persist()

    def _set_click_bubble(self, enabled: bool) -> None:
        self.settings["click_action"] = "bubble" if enabled else "happy"
        if not enabled:
            self._clear_bubble()
        self._persist()

    def _apply_click_through(self, enabled: bool) -> None:
        visible = self.isVisible()
        pos = self.pos()
        self.setWindowFlag(Qt.WindowTransparentForInput, enabled)
        self.settings["click_through"] = enabled
        self.move(pos)
        if visible:
            self.show()
        self._persist()

    def _set_reduce_motion(self, enabled: bool) -> None:
        now = self._clock.elapsed()
        self.settings["reduce_motion"] = enabled
        self._blink = False
        self._drag_angle = self._drag_angle_vel = self._drag_target_angle = 0.0
        self._gaze_x = self._gaze_target_x = 0.0
        self._twitch_start = -EAR_TWITCH_MS
        self._switch_start = -SWITCH_POP_MS
        self._next_blink = self._new_blink_time(now)
        self._last_activity_ms = now
        self._sync_animation()
        self.update()
        self._persist()

    def _apply_always_on_top(self, on: bool) -> None:
        visible = self.isVisible()
        pos = self.pos()
        self.setWindowFlag(Qt.WindowStaysOnTopHint, on)
        self.settings["always_on_top"] = on
        self.move(pos)
        if visible:
            self.show()
        self._persist()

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

    def _reset_position(self) -> None:
        corner = self._default_corner_pos()
        if corner is not None:
            self.move(corner)
        self._clamp_to_screen()
        self._last_activity_ms = self._clock.elapsed()
        self._persist()

    def _clamp_to_screen(self) -> None:
        screen = QGuiApplication.screenAt(self.frameGeometry().center()) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        x = max(area.left(), min(self.x(), area.right() - self.width() + 1))
        y = max(area.top(), min(self.y(), area.bottom() - self.height() + 1))
        self.move(x, y)

    def _persist(self) -> None:
        self.settings["pos"] = [self.x(), self.y()]
        self.settings["state"] = "sleep" if self.current_state == "sleep" else "idle"
        self.settings["scale"] = round(self.scale, 2)
        save_settings(self.settings)

    def _resize_pet(self) -> None:
        self.setFixedSize(round(244 * self.scale), round(263 * self.scale))
        self._bubble_font.setPointSize(max(8, min(11, round(10 * self.scale**0.45))))
        self._scaled_sprites.clear()
        self._sprite_cache_key = None
        self._shadow_pixmap = None
        self._shadow_cache_key = None

    def _set_scale(self, factor: float) -> None:
        factor = round(max(SCALE_MIN, min(SCALE_MAX, float(factor))), 2)
        if abs(self.scale - factor) < 0.005:
            return
        center = self.x() + self.width() // 2
        bottom = self.y() + self.height()
        self.scale = factor
        self._resize_pet()
        self.move(center - self.width() // 2, bottom - self.height())
        self._clamp_to_screen()
        for preset, action in self._size_actions.items():
            action.setChecked(abs(self.scale - preset) < 0.02)
        if self._bubble_text:
            self._render_bubble()
        self._last_activity_ms = self._clock.elapsed()
        self._persist()
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        now = self._clock.elapsed()
        self._last_tick_ms = now
        self._last_activity_ms = now
        self._next_blink = self._new_blink_time(now)
        self._next_twitch = self._new_twitch_time(now)
        self._sync_animation()

    def hideEvent(self, event) -> None:
        self._anim.stop()
        self._blink = False
        self._reset_drag()
        self._clear_bubble()
        super().hideEvent(event)

    def closeEvent(self, event) -> None:
        self._anim.stop()
        self._bubble_timer.stop()
        self._reaction_timer.stop()
        self._disconnect_screen_signals()
        super().closeEvent(event)

    def _handle_external_wake(self) -> None:
        if self.settings["click_through"]:
            self._act_pass.setChecked(False)
        self._wake_show()

    def nativeEvent(self, eventType, message):
        if sys.platform == "win32" and self._wake_message_id and eventType == b"windows_generic_MSG":
            try:
                msg_ptr = int(message)
                msg_id = ctypes.c_uint.from_address(msg_ptr + ctypes.sizeof(ctypes.c_void_p)).value
                if msg_id == self._wake_message_id:
                    # Defer outside WndProc so toggling window flags never destroys HWND re-entrantly.
                    QTimer.singleShot(0, self._handle_external_wake)
                    return True, 0
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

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
        if _in_span(now, self._wake_start, WAKE_GLOW_MS):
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

    def _sync_animation(self) -> None:
        if not self.isVisible() or self.settings["reduce_motion"]:
            self._anim.stop()
            return
        now = self._clock.elapsed()
        if self._has_active_motion(now):
            interval = ACTIVE_FRAME_MS
        elif self.current_state == "sleep":
            interval = SLEEP_FRAME_MS
        elif now - self._last_activity_ms >= DEEP_IDLE_AFTER_MS and not self._blink:
            interval = DEEP_IDLE_FRAME_MS
        else:
            interval = IDLE_FRAME_MS
        if not self._anim.isActive() or self._anim.interval() != interval:
            self._anim.start(interval)

    def _tick(self) -> None:
        now = self._clock.elapsed()
        dt_sec = max(0.008, min(0.06, (now - self._last_tick_ms) / 1000.0))
        self._last_tick_ms = now

        # 眨眼 & 偶发抖耳
        if self.current_state == "idle" and not self._dragged:
            if now >= self._next_blink:
                self._blink_until = now + BLINK_DURATION_MS
                self._next_blink = self._new_blink_time(now)
            self._blink = now < self._blink_until

            if now >= self._next_twitch and not self._has_active_motion(now):
                self._twitch_start = now
                self._next_twitch = self._new_twitch_time(now)

            # 低频目光趋近：仅每 320ms 采样一次鼠标位置
            if now - self._last_gaze_sample_ms >= GAZE_SAMPLE_MS:
                self._last_gaze_sample_ms = now
                cursor = QCursor.pos()
                center = self.frameGeometry().center()
                dx = cursor.x() - center.x()
                dy = cursor.y() - center.y()
                dist_sq = dx * dx + dy * dy
                if dist_sq < 560 * 560:
                    self._gaze_target_x = max(-1.0, min(1.0, dx / 260.0))
                else:
                    self._gaze_target_x = 0.0
            self._gaze_x += (self._gaze_target_x - self._gaze_x) * min(1.0, dt_sec * 4.5)
        else:
            self._blink = False
            self._gaze_target_x = 0.0
            self._gaze_x *= max(0.0, 1.0 - dt_sec * 6.0)

        # 二阶阻尼弹簧更新（拖动摆动 + 松手自然回正）
        if self._dragged or abs(self._drag_angle) > 0.05 or abs(self._drag_angle_vel) > 0.15:
            stiffness = 140.0 if self._dragged else 185.0
            damping = 14.0 if self._dragged else 15.5
            acc = (self._drag_target_angle - self._drag_angle) * stiffness - self._drag_angle_vel * damping
            self._drag_angle_vel += acc * dt_sec
            self._drag_angle += self._drag_angle_vel * dt_sec
            self._drag_angle = max(-16.0, min(16.0, self._drag_angle))
            if self._dragged:
                self._drag_target_angle *= math.exp(-dt_sec * 8.5)
            elif abs(self._drag_angle) < 0.05 and abs(self._drag_angle_vel) < 0.15:
                self._drag_angle = 0.0
                self._drag_angle_vel = 0.0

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
        if self.current_state != "idle" or self._dragged:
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
            self._clamp_to_screen()
            self._persist()
            if (
                self.current_state == "idle"
                and self.settings["click_action"] == "bubble"
                and now - self._last_drop_line_ms >= DROP_LINE_COOLDOWN_MS
            ):
                self._last_drop_line_ms = now
                self._show_bubble(self._pick_line(LINES_DROP))
            self._sync_animation()
            self.update(self._animation_region())
        else:
            self._on_click()
        event.accept()

    def contextMenuEvent(self, event) -> None:
        self.menu.popup(event.globalPos())
        event.accept()

    def _pick_line(self, pool: tuple[str, ...]) -> str:
        candidates = [line for line in pool if line not in self._recent_lines]
        choice = random.choice(candidates or list(pool))
        self._recent_lines.append(choice)
        return choice

    def _pick_greeting_line(self) -> str:
        hour = dt.datetime.now().hour
        if 5 <= hour < 11:
            time_pool = LINES_MORNING
        elif 11 <= hour < 17:
            time_pool = LINES_AFTERNOON
        elif 17 <= hour < 23:
            time_pool = LINES_EVENING
        else:
            time_pool = LINES_LATE_NIGHT
        # 约 40% 概率触发当前时段台词，其余从经典库抽取
        pool = time_pool if random.random() < 0.4 else LINES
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
            self._sleep()

    def _sleep(self) -> None:
        self._reaction_timer.stop()
        self._blink = False
        self._clear_bubble()
        self.current_state = "sleep"
        self._gaze_target_x = 0.0
        self._sync_animation()
        self._persist()
        self.update(self._animation_region())

    def _wake_show(self) -> None:
        was_sleeping = self.current_state == "sleep"
        now = self._clock.elapsed()
        self._reaction_timer.stop()
        self.current_state = "idle"
        self._wake_start = now if was_sleeping else -WAKE_GLOW_MS
        self._next_blink = self._new_blink_time(now)
        self._last_activity_ms = now
        self._blink = False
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
        self._persist()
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
                line = ""
            line += letter
        if line:
            lines.append(line)
        return lines or [""]

    def _render_bubble(self) -> None:
        previous = self._bubble_rect
        lines = self._wrap_text(self._bubble_text or "")
        metrics = QFontMetrics(self._bubble_font)
        line_height = metrics.height() + 2
        max_lines = max(2, (round(64 * self.scale) - 18) // line_height)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = metrics.elidedText(lines[-1] + "…", Qt.TextElideMode.ElideRight, self.width() - 32)
        width = max(metrics.horizontalAdvance(line) for line in lines) + 28
        height = 12 + line_height * len(lines)
        dpr = min(self.devicePixelRatioF(), 3.0)
        pad = 2
        art = QPixmap(math.ceil((width + pad * 2) * dpr), math.ceil((height + 10 + pad * 2) * dpr))
        art.setDevicePixelRatio(dpr)
        art.fill(Qt.transparent)
        painter = QPainter(art)
        painter.setRenderHint(QPainter.Antialiasing)

        tail = QPainterPath()
        tail.moveTo(pad + width / 2 - 5, pad + height - 1)
        tail.lineTo(pad + width / 2, pad + height + 6)
        tail.lineTo(pad + width / 2 + 5, pad + height - 1)
        tail.closeSubpath()
        panel = QPainterPath()
        panel.addRoundedRect(QRectF(pad + 1, pad + 1, width - 2, height - 1), 11, 11)
        shape = panel.united(tail)

        # 轻柔底层投影
        painter.save()
        painter.translate(0, 1.5)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(36, 28, 54, 42))
        painter.drawPath(shape)
        painter.restore()

        painter.setPen(QPen(QColor("#8e82ad"), 1.1))
        painter.setBrush(QColor(250, 246, 255, 248))
        painter.drawPath(shape)

        painter.setFont(self._bubble_font)
        painter.setPen(QColor("#382e4a"))
        for index, line in enumerate(lines):
            painter.drawText(
                QRect(pad + 5, pad + 6 + index * line_height, width - 10, line_height),
                Qt.AlignCenter,
                line,
            )
        painter.end()
        self._bubble_art = art
        self._bubble_rect = QRect((self.width() - (width + pad * 2)) // 2, 3, width + pad * 2, height + 10 + pad * 2)
        self.update(previous.united(self._bubble_rect))

    def _clear_bubble(self) -> None:
        self._bubble_timer.stop()
        if self._bubble_art is not None:
            self.update(self._bubble_rect)
        self._bubble_text = None
        self._bubble_art = None
        self._bubble_rect = QRect()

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

    def _contact_shadow(self, target_width: int) -> QPixmap:
        dpr = min(self.devicePixelRatioF(), 3.0)
        sw = max(24, round(target_width * 0.62))
        sh = max(8, round(sw * 0.2))
        key = (sw, dpr)
        if self._shadow_pixmap is None or self._shadow_cache_key != key:
            pm = QPixmap(math.ceil(sw * dpr), math.ceil(sh * dpr))
            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            grad = QRadialGradient(sw / 2.0, sh / 2.0, sw / 2.0)
            grad.setColorAt(0.0, QColor(34, 28, 52, 78))
            grad.setColorAt(0.6, QColor(34, 28, 52, 34))
            grad.setColorAt(1.0, QColor(34, 28, 52, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(grad))
            p.drawEllipse(QRectF(0, 0, sw, sh))
            p.end()
            self._shadow_pixmap = pm
            self._shadow_cache_key = key
        return self._shadow_pixmap

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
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

    def _draw_character(self, painter: QPainter, now: int) -> None:
        moving = not self.settings["reduce_motion"]
        state = self.current_state
        pose = state
        if self._dragged:
            pose = "drag"
        elif self._blink and "blink" in self.sprites:
            pose = "blink"

        base_top = round(59 * self.scale)
        view = QRect(0, base_top, self.width(), self.height() - base_top).adjusted(
            8, round(8 * self.scale), -8, -round(11 * self.scale)
        )
        target = _fit_keep_aspect(self.sprites["idle"].size(), view)
        sprite = self._sprite_at_size(pose, target)
        dx, dy, angle, stretch = self._motion(now) if moving else (0.0, 0.0, 0.0, 0.0)

        # 脚底柔和接地阴影（随离地高度动态缩放与变淡）
        shadow = self._contact_shadow(target.width())
        sw = shadow.width() / shadow.devicePixelRatio()
        sh = shadow.height() / shadow.devicePixelRatio()
        lift_ratio = max(0.0, min(1.0, -dy / 14.0))
        shadow_scale = (0.76 if self._dragged else 1.0) * (1.0 - lift_ratio * 0.22) * (1.0 - stretch * 0.7)
        shadow_alpha = (0.45 if self._dragged else 1.0) * (1.0 - lift_ratio * 0.45)
        painter.save()
        painter.setOpacity(max(0.15, min(1.0, shadow_alpha)))
        cx = target.center().x() + 0.5 + dx * self.scale * 0.4
        cy = target.bottom() + 1.0
        painter.drawPixmap(
            QRectF(cx - sw * shadow_scale / 2.0, cy - sh * shadow_scale / 2.0, sw * shadow_scale, sh * shadow_scale),
            shadow,
            QRectF(shadow.rect()),
        )
        painter.restore()

        pivot = QPointF(target.center().x() + 0.5, target.bottom() + 0.5)
        painter.save()
        painter.translate(pivot + QPointF(dx * self.scale, dy * self.scale))
        painter.rotate(angle)
        painter.scale(1.0 - stretch * 0.58, 1.0 + stretch)
        painter.drawPixmap(QRectF(target).translated(-pivot), sprite, QRectF(sprite.rect()))
        painter.restore()

        if moving and not self._dragged:
            if state == "idle":
                self._draw_time_sand(painter, target, now)
                if _in_span(now, self._wake_start, WAKE_GLOW_MS):
                    self._draw_wake_glow(painter, target, now - self._wake_start)
            elif state == "happy":
                self._draw_glints(painter, target, now - self._reaction_start)
            elif state == "sleep":
                self._draw_sleep(painter, target, now)

    def _motion(self, now: int) -> tuple[float, float, float, float]:
        # 立绘切换轻弹缩放补偿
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
            # 阻尼压扁再轻弹，并融合松手后的残余弹簧摆动
            squash = -0.075 * math.sin(math.pi * min(t * 1.45, 1.0)) * math.exp(-t * 2.1)
            rebound = 0.022 * math.sin(math.pi * max(0.0, (t - 0.45) / 0.55))
            return 0.0, 0.0, self._drag_angle, squash + rebound + switch_stretch

        if self.current_state == "sleep":
            phase = math.tau * now / SLEEP_BREATH_CYCLE_MS
            return 0.0, 0.0, 0.25 * math.sin(phase * 0.5), 0.019 * math.sin(phase) + switch_stretch

        # 待机：柔和呼吸 + 错相微摆 + 偶发抖耳 + 低频看向光标
        phase = math.tau * now / BREATH_CYCLE_MS
        secondary = 0.42 * math.sin(math.tau * now / 2300.0 + 0.8)
        twitch = 0.0
        if _in_span(now, self._twitch_start, EAR_TWITCH_MS):
            tt = (now - self._twitch_start) / EAR_TWITCH_MS
            twitch = 1.9 * math.sin(tt * math.tau * 2.0) * (1.0 - tt)
        dx = self._gaze_x * 2.1
        dy = -1.35 * (1.0 + math.sin(phase))
        angle = 0.36 * math.sin(phase) + secondary + twitch + self._gaze_x * 1.45 + self._drag_angle
        stretch = 0.017 * math.sin(phase) + switch_stretch
        return dx, dy, angle, stretch

    def _draw_time_sand(self, painter: QPainter, rect: QRect, now: int) -> None:
        painter.setPen(Qt.NoPen)
        for rx, ry, phase, period, radius, hex_color in _TIME_SAND_SPECS:
            progress = ((now + phase * 1000.0) % period) / period
            strength = math.sin(math.pi * progress)
            if strength <= 0.06:
                continue
            color = QColor(hex_color)
            color.setAlpha(round(135 * strength))
            painter.setBrush(color)
            cx = rect.left() + rect.width() * rx + math.sin(progress * math.tau + phase) * 4.5 * self.scale
            cy = rect.top() + rect.height() * ry - progress * 16.0 * self.scale
            r = radius * (0.75 + 0.45 * strength) * self.scale
            painter.drawEllipse(QPointF(cx, cy), r, r)

    def _draw_wake_glow(self, painter: QPainter, rect: QRect, elapsed: int) -> None:
        t = elapsed / WAKE_GLOW_MS
        strength = math.sin(math.pi * max(0.0, min(1.0, t)))
        if strength <= 0.02:
            return
        cx = rect.left() + rect.width() * 0.56
        cy = rect.top() + rect.height() * 0.64
        radius = (11.0 + 10.0 * t) * self.scale
        grad = QRadialGradient(cx, cy, radius)
        grad.setColorAt(0.0, QColor(246, 224, 152, round(175 * strength)))
        grad.setColorAt(0.55, QColor(235, 200, 118, round(85 * strength)))
        grad.setColorAt(1.0, QColor(235, 200, 118, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(grad))
        painter.drawEllipse(QPointF(cx, cy), radius, radius)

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
    path.closeSubpath()
    painter.drawPath(path)


def _in_span(now: int, start: int, duration: int) -> bool:
    return 0 <= now - start < duration


def _fit_keep_aspect(size: QSize, rect: QRect, breath: float = 1.0) -> QRect:
    """Fit a sprite while preserving its aspect ratio."""
    width, height = max(size.width(), 1), max(size.height(), 1)
    factor = min(rect.width() / width, rect.height() / height) * breath
    width, height = max(round(width * factor), 1), max(round(height * factor), 1)
    return QRect(rect.x() + (rect.width() - width) // 2, rect.y() + (rect.height() - height) // 2, width, height)
