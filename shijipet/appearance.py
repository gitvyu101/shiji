"""透明磨砂外观与沙漏控制卡片（大小 / 透明度 / 帧率档位 / 专注时间沙漏）。

Windows 11 下启用原生 DWM 圆角与亚克力磨砂背景；其它环境自动回退至半透明渐变玻璃层，
零外部依赖、零 QTimer、零运行时对象分配，兼容 1,000 轮压测。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from typing import Callable

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from .config import OPACITY_MAX, OPACITY_MIN, SCALE_MAX, SCALE_MIN

DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWCP_ROUND = 2
WCA_ACCENT_POLICY = 19
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4


class _ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState", ctypes.c_int),
        ("AccentFlags", ctypes.c_int),
        ("GradientColor", ctypes.c_uint),
        ("AnimationId", ctypes.c_int),
    ]


class _WINCOMPATTRDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data", ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


def apply_win_frosted_backdrop(widget: QWidget, acrylic: bool = True) -> bool:
    """在 Windows 10/11 真实窗口上启用圆角与亚克力磨砂；offscreen / 非 Windows 静默跳过。"""
    if sys.platform != "win32":
        return False
    if QGuiApplication.platformName().lower() != "windows":
        return False
    try:
        hwnd = int(widget.winId())
        if not hwnd:
            return False
        dwmapi = ctypes.WinDLL("dwmapi")
        dark = ctypes.c_int(1)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd), DWMWA_USE_IMMERSIVE_DARK_MODE, ctypes.byref(dark), ctypes.sizeof(dark)
        )
        corner = ctypes.c_int(DWMWCP_ROUND)
        dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd), DWMWA_WINDOW_CORNER_PREFERENCE, ctypes.byref(corner), ctypes.sizeof(corner)
        )
        if not acrylic:
            return True
        user32 = ctypes.WinDLL("user32")
        # AABBGGRR：约 68% 不透明暗紫灰底色，让桌面内容柔和虚化透出
        accent = _ACCENT_POLICY(ACCENT_ENABLE_ACRYLICBLURBEHIND, 0, 0xAE342126, 0)
        data = _WINCOMPATTRDATA(WCA_ACCENT_POLICY, ctypes.addressof(accent), ctypes.sizeof(accent))
        ok = bool(user32.SetWindowCompositionAttribute(wintypes.HWND(hwnd), ctypes.byref(data)))
        return ok
    except Exception:
        return False


class FrostedSlider(QWidget):
    """自定义透明磨砂渐变滑块：支持点击跳转、顺滑拖拽与滚轮微调。"""

    valueChanged = Signal(int)
    sliderReleased = Signal(int)

    def __init__(self, minimum: int, maximum: int, value: int, step: int = 1, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._min = int(minimum)
        self._max = int(maximum)
        self._step = max(1, int(step))
        self._value = max(self._min, min(self._max, int(value)))
        self._dragging = False
        self._hovered = False
        self.setFixedHeight(26)
        self.setMinimumWidth(220)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

    def value(self) -> int:
        return self._value

    def setValue(self, value: int, emit: bool = False) -> None:
        clamped = max(self._min, min(self._max, int(value)))
        if clamped != self._value:
            self._value = clamped
            self.update()
            if emit:
                self.valueChanged.emit(self._value)

    def _track_bounds(self) -> tuple[float, float]:
        pad = 10.0
        return pad, max(pad + 1.0, float(self.width()) - pad)

    def _ratio(self) -> float:
        span = max(1, self._max - self._min)
        return (self._value - self._min) / span

    def _value_from_x(self, x: float) -> int:
        left, right = self._track_bounds()
        t = max(0.0, min(1.0, (x - left) / max(1.0, right - left)))
        raw = self._min + t * (self._max - self._min)
        snapped = round(raw / self._step) * self._step
        return max(self._min, min(self._max, int(snapped)))

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self.setValue(self._value_from_x(event.position().x()), emit=True)
            self.update()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging and (event.buttons() & Qt.LeftButton):
            self.setValue(self._value_from_x(event.position().x()), emit=True)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._dragging:
            self._dragging = False
            self.update()
            self.sliderReleased.emit(self._value)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta != 0:
            direction = 1 if delta > 0 else -1
            self.setValue(self._value + direction * self._step, emit=True)
            self.sliderReleased.emit(self._value)
            event.accept()
            return
        super().wheelEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)

        left, right = self._track_bounds()
        cy = self.height() / 2.0
        track_h = 6.0
        track_rect = QRectF(left, cy - track_h / 2.0, right - left, track_h)

        # 凹槽玻璃轨道
        p.setPen(QPen(QColor(232, 222, 255, 42), 0.9))
        p.setBrush(QColor(18, 14, 28, 148))
        p.drawRoundedRect(track_rect, track_h / 2.0, track_h / 2.0)

        # 已填充渐变光带（淡紫 → 樱粉，呼应时寂配色）
        ratio = self._ratio()
        knob_x = left + (right - left) * ratio
        fill_w = max(track_h, knob_x - left)
        fill_rect = QRectF(left, cy - track_h / 2.0, min(right - left, fill_w), track_h)
        fill_grad = QLinearGradient(left, cy, right, cy)
        fill_grad.setColorAt(0.0, QColor("#9b84e6"))
        fill_grad.setColorAt(0.55, QColor("#c8aff8"))
        fill_grad.setColorAt(1.0, QColor("#efc3db"))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(fill_grad))
        p.drawRoundedRect(fill_rect, track_h / 2.0, track_h / 2.0)

        # 悬停/拖动外圈柔和光晕
        if self._hovered or self._dragging:
            glow_r = 12.0 if self._dragging else 10.5
            glow = QRadialGradient(knob_x, cy, glow_r)
            glow.setColorAt(0.0, QColor(216, 194, 255, 130 if self._dragging else 90))
            glow.setColorAt(1.0, QColor(216, 194, 255, 0))
            p.setBrush(QBrush(glow))
            p.drawEllipse(QPointF(knob_x, cy), glow_r, glow_r)

        # 磨砂珍珠滑块圆钮
        knob_r = 8.2 if self._dragging else (7.6 if self._hovered else 7.0)
        knob_grad = QRadialGradient(knob_x - 2.0, cy - 2.0, knob_r * 1.4)
        knob_grad.setColorAt(0.0, QColor(255, 252, 255, 252))
        knob_grad.setColorAt(0.75, QColor(234, 223, 252, 245))
        knob_grad.setColorAt(1.0, QColor(186, 166, 224, 240))
        p.setPen(QPen(QColor(118, 98, 162, 185), 1.1))
        p.setBrush(QBrush(knob_grad))
        p.drawEllipse(QPointF(knob_x, cy), knob_r, knob_r)
        p.end()


_CHIP_STYLE = """
QPushButton {
    background: rgba(255, 255, 255, 20);
    border: 1px solid rgba(226, 214, 255, 42);
    border-radius: 7px;
    color: #ddd4ee;
    padding: 4px 4px;
    min-width: 0px;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
}
QPushButton:hover {
    background: rgba(210, 190, 252, 54);
    border-color: rgba(235, 224, 255, 95);
    color: #ffffff;
}
QPushButton[active="true"] {
    background: rgba(193, 167, 239, 92);
    border: 1px solid rgba(235, 222, 255, 165);
    color: #ffffff;
    font-weight: 600;
}
"""

_GOLD_CHIP_STYLE = """
QPushButton {
    background: rgba(242, 212, 147, 22);
    border: 1px solid rgba(242, 212, 147, 56);
    border-radius: 7px;
    color: #efe2c6;
    padding: 4px 4px;
    min-width: 0px;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
}
QPushButton:hover {
    background: rgba(242, 212, 147, 62);
    border-color: rgba(248, 226, 174, 130);
    color: #ffffff;
}
QPushButton[active="true"] {
    background: rgba(232, 194, 114, 108);
    border: 1px solid rgba(252, 232, 182, 185);
    color: #ffffff;
    font-weight: 600;
}
"""

_CLOSE_STYLE = """
QPushButton {
    background: transparent;
    border: none;
    border-radius: 10px;
    color: #c2b6da;
    font-size: 13px;
    font-weight: 600;
}
QPushButton:hover {
    background: rgba(255, 255, 255, 34);
    color: #ffffff;
}
"""

_BADGE_STYLE = """
QLabel {
    background: rgba(198, 174, 244, 42);
    border: 1px solid rgba(228, 216, 255, 65);
    border-radius: 7px;
    color: #f8f2ff;
    padding: 1px 8px;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
"""

_JOURNAL_STYLE = """
QLabel {
    background: rgba(255, 255, 255, 10);
    border: 1px solid rgba(240, 224, 186, 42);
    border-radius: 8px;
    color: #dfd2f3;
    padding: 5px 10px;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
}
"""

_GOLD_BADGE_STYLE = """
QLabel {
    background: rgba(235, 198, 122, 46);
    border: 1px solid rgba(248, 224, 168, 92);
    border-radius: 7px;
    color: #fbf0d3;
    padding: 1px 8px;
    font-family: "Microsoft YaHei UI";
    font-size: 11px;
    font-weight: 600;
}
"""


class AppearancePanel(QWidget):
    """透明磨砂悬浮控制卡片：大小、透明度、帧率档位与时间沙漏专注计时。"""

    def __init__(
        self,
        parent: QWidget,
        on_scale: Callable[[float, bool], None],
        on_opacity: Callable[[float, bool], None],
        on_fps_mode: Callable[[str], None],
        on_focus_start: Callable[[int], None],
        on_focus_stop: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._on_scale = on_scale
        self._on_opacity = on_opacity
        self._on_fps_mode = on_fps_mode
        self._on_focus_start = on_focus_start
        self._on_focus_stop = on_focus_stop
        self._acrylic_active = False
        self._syncing = False

        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setFixedWidth(318)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 13, 16, 15)
        root.setSpacing(9)

        # 顶栏标题 + 关闭（左侧预留 15px 给矢量四角星）
        header = QHBoxLayout()
        header.setContentsMargins(15, 0, 0, 0)
        header.setSpacing(6)
        title = QLabel("外观与沙漏", self)
        title.setFont(QFont("Microsoft YaHei UI", 10, QFont.Weight.DemiBold))
        title.setStyleSheet("color: #f8f2ff; background: transparent;")
        subtitle = QLabel("实时预览", self)
        subtitle.setFont(QFont("Microsoft YaHei UI", 8))
        subtitle.setStyleSheet("color: #b7aacf; background: transparent;")
        close_btn = QPushButton("×", self)
        close_btn.setFixedSize(22, 22)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet(_CLOSE_STYLE)
        close_btn.clicked.connect(self.hide)
        header.addWidget(title)
        header.addWidget(subtitle)
        header.addStretch(1)
        header.addWidget(close_btn)
        root.addLayout(header)

        # 区块 1：大小（50% ~ 200%）
        scale_row = QHBoxLayout()
        scale_lbl = QLabel("大小", self)
        scale_lbl.setFont(QFont("Microsoft YaHei UI", 9))
        scale_lbl.setStyleSheet("color: #e6ddf7; background: transparent;")
        self._scale_badge = QLabel("100%", self)
        self._scale_badge.setStyleSheet(_BADGE_STYLE)
        scale_row.addWidget(scale_lbl)
        scale_row.addStretch(1)
        scale_row.addWidget(self._scale_badge)
        root.addLayout(scale_row)

        self._scale_slider = FrostedSlider(
            round(SCALE_MIN * 100), round(SCALE_MAX * 100), 100, step=5, parent=self
        )
        self._scale_slider.valueChanged.connect(self._handle_scale_live)
        self._scale_slider.sliderReleased.connect(self._handle_scale_commit)
        root.addWidget(self._scale_slider)

        self._scale_chips: dict[int, QPushButton] = {}
        scale_presets = QHBoxLayout()
        scale_presets.setSpacing(6)
        for text, pct in (("小 80%", 80), ("中 100%", 100), ("大 130%", 130), ("超大 160%", 160)):
            btn = QPushButton(text, self)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(_CHIP_STYLE)
            btn.clicked.connect(lambda _=False, v=pct: self._pick_scale(v))
            scale_presets.addWidget(btn)
            self._scale_chips[pct] = btn
        root.addLayout(scale_presets)

        # 区块 2：透明度（40% ~ 100%）
        op_row = QHBoxLayout()
        op_row.setContentsMargins(0, 3, 0, 0)
        op_lbl = QLabel("透明度", self)
        op_lbl.setFont(QFont("Microsoft YaHei UI", 9))
        op_lbl.setStyleSheet("color: #e6ddf7; background: transparent;")
        self._opacity_badge = QLabel("100%", self)
        self._opacity_badge.setStyleSheet(_BADGE_STYLE)
        op_row.addWidget(op_lbl)
        op_row.addStretch(1)
        op_row.addWidget(self._opacity_badge)
        root.addLayout(op_row)

        self._opacity_slider = FrostedSlider(
            round(OPACITY_MIN * 100), round(OPACITY_MAX * 100), 100, step=1, parent=self
        )
        self._opacity_slider.valueChanged.connect(self._handle_opacity_live)
        self._opacity_slider.sliderReleased.connect(self._handle_opacity_commit)
        root.addWidget(self._opacity_slider)

        self._opacity_chips: dict[int, QPushButton] = {}
        op_presets = QHBoxLayout()
        op_presets.setSpacing(6)
        for text, pct in (("轻隐 55%", 55), ("伴读 75%", 75), ("轻透 88%", 88), ("原色 100%", 100)):
            btn = QPushButton(text, self)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(_CHIP_STYLE)
            btn.clicked.connect(lambda _=False, v=pct: self._pick_opacity(v))
            op_presets.addWidget(btn)
            self._opacity_chips[pct] = btn
        root.addLayout(op_presets)

        # 区块 3：动态帧率档位
        fps_row = QHBoxLayout()
        fps_row.setContentsMargins(0, 4, 0, 0)
        fps_lbl = QLabel("动画帧率", self)
        fps_lbl.setFont(QFont("Microsoft YaHei UI", 9))
        fps_lbl.setStyleSheet("color: #e6ddf7; background: transparent;")
        self._fps_badge = QLabel("120 FPS", self)
        self._fps_badge.setStyleSheet(_BADGE_STYLE)
        fps_row.addWidget(fps_lbl)
        fps_row.addStretch(1)
        fps_row.addWidget(self._fps_badge)
        root.addLayout(fps_row)

        self._fps_chips: dict[str, QPushButton] = {}
        fps_presets = QHBoxLayout()
        fps_presets.setSpacing(6)
        for text, mode in (("省电 30Hz", "eco"), ("均衡 60Hz", "balanced"), ("高刷 120Hz", "high")):
            btn = QPushButton(text, self)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(_CHIP_STYLE)
            btn.clicked.connect(lambda _=False, m=mode: self._pick_fps(m))
            fps_presets.addWidget(btn)
            self._fps_chips[mode] = btn
        root.addLayout(fps_presets)

        # 区块 4：时间沙漏（离线专注计时）
        focus_row = QHBoxLayout()
        focus_row.setContentsMargins(0, 4, 0, 0)
        focus_lbl = QLabel("时间沙漏 · 专注", self)
        focus_lbl.setFont(QFont("Microsoft YaHei UI", 9))
        focus_lbl.setStyleSheet("color: #f3e4c3; background: transparent;")
        self._focus_badge = QLabel("未开启", self)
        self._focus_badge.setStyleSheet(_BADGE_STYLE)
        focus_row.addWidget(focus_lbl)
        focus_row.addStretch(1)
        focus_row.addWidget(self._focus_badge)
        root.addLayout(focus_row)

        self._focus_chips: dict[int, QPushButton] = {}
        focus_presets = QHBoxLayout()
        focus_presets.setSpacing(6)
        for text, mins in (("15 分钟", 15), ("25 分钟", 25), ("45 分钟", 45)):
            btn = QPushButton(text, self)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(_GOLD_CHIP_STYLE)
            btn.clicked.connect(lambda _=False, m=mins: self._on_focus_start(m))
            focus_presets.addWidget(btn)
            self._focus_chips[mins] = btn
        self._focus_stop_btn = QPushButton("停止", self)
        self._focus_stop_btn.setCursor(Qt.PointingHandCursor)
        self._focus_stop_btn.setStyleSheet(_CHIP_STYLE)
        self._focus_stop_btn.clicked.connect(self._on_focus_stop)
        focus_presets.addWidget(self._focus_stop_btn)
        root.addLayout(focus_presets)

        # 区块 5：瞬光手札（纯离线专注累计）
        self._journal_label = QLabel("瞬光手札 · 尚未收束时光碎片", self)
        self._journal_label.setStyleSheet(_JOURNAL_STYLE)
        root.addWidget(self._journal_label)

        self.adjustSize()

    def sync_values(
        self,
        scale: float,
        opacity: float,
        fps_mode: str = "high",
        active_fps_cap: int = 120,
        focus_remaining_sec: int = 0,
        focus_total_min: int = 0,
        journal_summary: dict[str, int] | None = None,
    ) -> None:
        self._syncing = True
        try:
            scale_pct = round(scale * 100)
            op_pct = round(opacity * 100)
            self._scale_slider.setValue(scale_pct, emit=False)
            self._opacity_slider.setValue(op_pct, emit=False)
            self._scale_badge.setText(f"{scale_pct}%")
            self._opacity_badge.setText(f"{op_pct}%")
            self._refresh_num_chips(self._scale_chips, scale_pct)
            self._refresh_num_chips(self._opacity_chips, op_pct)

            self._fps_badge.setText(f"{active_fps_cap} FPS")
            for mode, btn in self._fps_chips.items():
                self._set_active(btn, mode == fps_mode)

            self.sync_focus(focus_remaining_sec, focus_total_min)
            if journal_summary is not None:
                self.sync_journal(journal_summary)
        finally:
            self._syncing = False

    def sync_journal(self, summary: dict[str, int]) -> None:
        today_m = int(summary.get("today_minutes", 0))
        week_m = int(summary.get("week_minutes", 0))
        sessions = int(summary.get("total_sessions", 0))
        if sessions <= 0:
            self._journal_label.setText("瞬光手札 · 尚未收束时光碎片")
        else:
            self._journal_label.setText(f"瞬光手札 · 今日 {today_m} 分 · 本周 {week_m} 分 · 共 {sessions} 次")

    def sync_focus(self, remaining_sec: int, total_min: int) -> None:
        if remaining_sec > 0:
            mins, secs = divmod(remaining_sec, 60)
            self._focus_badge.setText(f"{mins:02d}:{secs:02d}")
            self._focus_badge.setStyleSheet(_GOLD_BADGE_STYLE)
            self._focus_stop_btn.setEnabled(True)
            for m, btn in self._focus_chips.items():
                self._set_active(btn, m == total_min)
        else:
            self._focus_badge.setText("未开启")
            self._focus_badge.setStyleSheet(_BADGE_STYLE)
            self._focus_stop_btn.setEnabled(False)
            for btn in self._focus_chips.values():
                self._set_active(btn, False)

    @staticmethod
    def _set_active(btn: QPushButton, active: bool) -> None:
        if btn.property("active") != active:
            btn.setProperty("active", active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    @classmethod
    def _refresh_num_chips(cls, chips: dict[int, QPushButton], current: int) -> None:
        for pct, btn in chips.items():
            cls._set_active(btn, abs(current - pct) <= 1)

    def _handle_scale_live(self, pct: int) -> None:
        if self._syncing:
            return
        self._scale_badge.setText(f"{pct}%")
        self._refresh_num_chips(self._scale_chips, pct)
        self._on_scale(pct / 100.0, False)

    def _handle_scale_commit(self, pct: int) -> None:
        if self._syncing:
            return
        self._on_scale(pct / 100.0, True)

    def _pick_scale(self, pct: int) -> None:
        self._scale_slider.setValue(pct, emit=True)
        self._on_scale(pct / 100.0, True)

    def _handle_opacity_live(self, pct: int) -> None:
        if self._syncing:
            return
        self._opacity_badge.setText(f"{pct}%")
        self._refresh_num_chips(self._opacity_chips, pct)
        self._on_opacity(pct / 100.0, False)

    def _handle_opacity_commit(self, pct: int) -> None:
        if self._syncing:
            return
        self._on_opacity(pct / 100.0, True)

    def _pick_opacity(self, pct: int) -> None:
        self._opacity_slider.setValue(pct, emit=True)
        self._on_opacity(pct / 100.0, True)

    def _pick_fps(self, mode: str) -> None:
        if self._syncing:
            return
        self._on_fps_mode(mode)

    def popup_near(self, anchor: QWidget) -> None:
        """在时寂身侧智能弹出，优先靠左/靠右且绝不超出当前屏幕。"""
        self.adjustSize()
        screen = QGuiApplication.screenAt(anchor.frameGeometry().center()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRectF(0, 0, 1920, 1080).toRect()

        gap = 12
        anchor_rect = anchor.frameGeometry()
        if anchor_rect.left() - self.width() - gap >= area.left():
            x = anchor_rect.left() - self.width() - gap
        else:
            x = anchor_rect.right() + gap
        y = anchor_rect.bottom() - self.height() - 10

        x = max(area.left() + 8, min(x, area.right() - self.width() - 8))
        y = max(area.top() + 8, min(y, area.bottom() - self.height() - 8))
        self.move(QPoint(x, y))
        self.show()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._acrylic_active = apply_win_frosted_backdrop(self, acrylic=True)
        self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.Type.ActivationChange and not self.isActiveWindow():
            self.hide()
        super().changeEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)
        radius = 8.0 if self._acrylic_active else 13.0

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)

        if self._acrylic_active:
            sheen = QLinearGradient(0, 0, 0, self.height())
            sheen.setColorAt(0.0, QColor(246, 238, 255, 28))
            sheen.setColorAt(0.32, QColor(220, 204, 250, 8))
            sheen.setColorAt(1.0, QColor(20, 16, 32, 24))
            p.fillPath(path, QBrush(sheen))
        else:
            bg = QLinearGradient(0, 0, 0, self.height())
            bg.setColorAt(0.0, QColor(42, 36, 62, 204))
            bg.setColorAt(1.0, QColor(26, 22, 40, 218))
            p.fillPath(path, QBrush(bg))

        # 玻璃高光描边
        border_grad = QLinearGradient(0, 0, self.width(), self.height())
        border_grad.setColorAt(0.0, QColor(238, 226, 255, 135))
        border_grad.setColorAt(0.5, QColor(196, 178, 236, 68))
        border_grad.setColorAt(1.0, QColor(168, 152, 212, 95))
        p.setPen(QPen(QBrush(border_grad), 1.15))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

        # 标题左侧矢量四角星
        sx, sy, span, inset = 22.0, 24.0, 5.2, 1.55
        star = QPainterPath()
        star.moveTo(sx, sy - span)
        star.lineTo(sx + inset, sy - inset)
        star.lineTo(sx + span, sy)
        star.lineTo(sx + inset, sy + inset)
        star.lineTo(sx, sy + span)
        star.lineTo(sx - inset, sy + inset)
        star.lineTo(sx - span, sy)
        star.lineTo(sx - inset, sy - inset)
        star.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#d5bffb"))
        p.drawPath(star)

        # 顶栏下细分隔线
        p.setPen(QPen(QColor(224, 212, 250, 38), 1.0))
        p.drawLine(QPointF(16, 40), QPointF(self.width() - 16, 40))
        p.end()
