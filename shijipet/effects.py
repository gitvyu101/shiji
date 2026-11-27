"""时寂程序化微特效与昼夜节律模块（零 Qt 对象、固定槽位零泄漏）。

包含：
1. 日影随刻（按小时段变化的脚底柔和投影参数 + 昼夜呼吸节律）
2. 可交互「时之沙」粒子（光标轻斥绕行、拖拽逆流、落地微散）
3. 伞沿「时间之雨」微涟漪（极淡银滴落伞化开细环）
4. 怀表金色双涟漪（唤醒 / 整点报刻 / 专注完成）
5. 「时间沙漏」脚底紫金专注进度弧与悬停倒计时胶囊
"""
from __future__ import annotations

import math
import random

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)

# 预分配「时之沙」基础锚点 (rx, ry, phase, period_ms, radius, hex_color)
_SAND_BASE = (
    (0.13, 0.74, 0.2, 5200.0, 1.85, "#d8cef0"),
    (0.87, 0.68, 1.4, 5900.0, 1.65, "#ebd7a7"),
    (0.19, 0.48, 2.8, 4800.0, 1.45, "#eef0f8"),
    (0.85, 0.38, 4.1, 5600.0, 1.75, "#cbb5fb"),
    (0.50, 0.21, 2.2, 6400.0, 1.35, "#f4cedc"),
    (0.28, 0.82, 3.6, 5500.0, 1.50, "#dfd2f8"),
    (0.76, 0.80, 0.9, 6200.0, 1.40, "#f2dfb5"),
    (0.10, 0.58, 5.1, 6000.0, 1.30, "#c8b9eb"),
    (0.91, 0.52, 2.0, 5100.0, 1.55, "#f5d7e5"),
)


def solar_shadow_profile(hour: int) -> tuple[str, float, float, QColor, QColor]:
    """按现实小时返回 (时段键, 水平偏移比例, 宽度伸缩比, 核心色, 中圈色)。"""
    if 6 <= hour < 11:
        # 清晨：偏冷灰紫，向左侧略长斜影
        return ("morning", -0.09, 1.16, QColor(36, 38, 66, 76), QColor(36, 38, 66, 32))
    if 11 <= hour < 15:
        # 正午：紧凑居中投影
        return ("noon", 0.0, 0.94, QColor(30, 26, 46, 84), QColor(30, 26, 46, 36))
    if 15 <= hour < 19:
        # 黄昏：偏暖暮紫，向右侧柔和斜影
        return ("sunset", 0.09, 1.16, QColor(56, 34, 54, 80), QColor(56, 34, 54, 34))
    # 夜晚：深靛紫静谧柔和投影
    return ("night", 0.0, 1.04, QColor(24, 22, 44, 72), QColor(24, 22, 44, 30))


def circadian_breath_params(hour: int, is_sleep: bool) -> tuple[float, float]:
    """返回昼夜节律 (呼吸周期 ms, 呼吸幅值系数)。"""
    if is_sleep:
        return (5000.0 if (hour >= 22 or hour < 6) else 4600.0, 1.0)
    if 6 <= hour < 18:
        return (3550.0, 1.04)  # 白天略轻快
    if 18 <= hour < 23:
        return (4000.0, 0.96)  # 傍晚舒缓
    return (4650.0, 0.82)  # 深夜更沉静缓慢


class TimeSandSystem:
    """固定槽位可交互「时之沙」粒子：支持光标轻推绕行、拖拽逆流、落地微散。"""

    def __init__(self) -> None:
        n = len(_SAND_BASE)
        self._ox = [0.0] * n
        self._oy = [0.0] * n
        self._vx = [0.0] * n
        self._vy = [0.0] * n
        self._colors = [QColor(item[5]) for item in _SAND_BASE]

    def reset(self) -> None:
        for i in range(len(_SAND_BASE)):
            self._ox[i] = self._oy[i] = self._vx[i] = self._vy[i] = 0.0

    def trigger_landing_burst(self) -> None:
        for i, item in enumerate(_SAND_BASE):
            side = -1.0 if item[0] < 0.5 else 1.0
            self._vx[i] += side * (16.0 + (i % 3) * 6.0)
            self._vy[i] -= 10.0 + (i % 2) * 5.0

    def step(
        self,
        dt_sec: float,
        now: int,
        rect: QRect,
        scale: float,
        cursor_local: QPointF | None,
        is_dragged: bool,
        focus_mode: bool = False,
    ) -> None:
        repel_r = 42.0 * scale
        repel_r_sq = repel_r * repel_r
        drag_k = math.exp(-dt_sec * 4.2)

        for i, (rx, ry, phase, period, _rad, _hex) in enumerate(_SAND_BASE):
            # 回归弹簧（让受扰粒子柔和归位）
            self._vx[i] += -self._ox[i] * 5.5 * dt_sec
            self._vy[i] += -self._oy[i] * 5.5 * dt_sec

            if is_dragged:
                # 拎起时轻微逆流上浮
                self._vy[i] -= 28.0 * dt_sec
            elif focus_mode:
                # 专注沙漏态：细沙轻缓下沉沉淀
                self._vy[i] += 14.0 * dt_sec

            if cursor_local is not None and not is_dragged:
                progress = ((now + phase * 1000.0) % period) / period
                base_x = rect.left() + rect.width() * rx + math.sin(progress * math.tau + phase) * 4.5 * scale
                base_y = rect.top() + rect.height() * ry - progress * 16.0 * scale
                px = base_x + self._ox[i] * scale
                py = base_y + self._oy[i] * scale
                dx = px - cursor_local.x()
                dy = py - cursor_local.y()
                d2 = dx * dx + dy * dy
                if 1.0 < d2 < repel_r_sq:
                    dist = math.sqrt(d2)
                    strength = (1.0 - dist / repel_r) * 145.0 * dt_sec
                    nx, ny = dx / dist, dy / dist
                    # 径向轻推 + 微弱切向绕行，形成流沙拂开感
                    self._vx[i] += (nx * 0.82 - ny * 0.35) * strength
                    self._vy[i] += (ny * 0.82 + nx * 0.35) * strength

            self._vx[i] *= drag_k
            self._vy[i] *= drag_k
            self._ox[i] = max(-24.0, min(24.0, self._ox[i] + self._vx[i] * dt_sec))
            self._oy[i] = max(-28.0, min(24.0, self._oy[i] + self._vy[i] * dt_sec))

    def draw(self, painter: QPainter, rect: QRect, now: int, scale: float, is_dragged: bool) -> None:
        painter.setPen(Qt.NoPen)
        alpha_cap = 155 if is_dragged else 138
        for i, (rx, ry, phase, period, radius, _hex) in enumerate(_SAND_BASE):
            progress = ((now + phase * 1000.0) % period) / period
            strength = math.sin(math.pi * progress)
            if strength <= 0.05:
                continue
            color = self._colors[i]
            color.setAlpha(round(alpha_cap * strength))
            painter.setBrush(color)
            cx = (
                rect.left()
                + rect.width() * rx
                + (math.sin(progress * math.tau + phase) * 4.5 + self._ox[i]) * scale
            )
            cy = rect.top() + rect.height() * ry + (-progress * 16.0 + self._oy[i]) * scale
            r = radius * (0.75 + 0.45 * strength) * scale
            painter.drawEllipse(QPointF(cx, cy), r, r)


class TimeRainSystem:
    """伞沿「时间之雨」微特效：固定 3 槽位极淡银雨滴，落至伞沿化开小涟漪。"""

    def __init__(self) -> None:
        # 每槽状态：[active, start_ms, fall_ms, ripple_ms, x_ratio, hit_y_ratio]
        self._drops = [
            [False, 0, 520, 580, 0.76, 0.62],
            [False, 0, 560, 620, 0.82, 0.67],
            [False, 0, 500, 560, 0.24, 0.56],
        ]
        self._next_spawn_ms = 2400

    def reset(self, now: int) -> None:
        for d in self._drops:
            d[0] = False
        self._next_spawn_ms = now + random.randint(2400, 5000)

    def draw(self, painter: QPainter, rect: QRect, now: int, scale: float, art_style: str) -> None:
        # 周期性低频触发一滴细雨，克制优雅不抢戏
        if now >= self._next_spawn_ms:
            self._next_spawn_ms = now + random.randint(2600, 5600)
            for d in self._drops:
                if not d[0]:
                    d[0] = True
                    d[1] = now
                    d[2] = random.randint(440, 600)
                    d[3] = random.randint(480, 660)
                    if art_style == "original":
                        # 原版伞在画面左侧
                        d[4] = random.uniform(0.18, 0.34)
                        d[5] = random.uniform(0.55, 0.68)
                    else:
                        # Q 版伞在画面右下侧
                        d[4] = random.uniform(0.70, 0.86)
                        d[5] = random.uniform(0.60, 0.72)
                    break

        for d in self._drops:
            if not d[0]:
                continue
            elapsed = now - d[1]
            fall_ms = d[2]
            ripple_ms = d[3]
            if elapsed < 0 or elapsed >= fall_ms + ripple_ms:
                d[0] = False
                continue

            hx = rect.left() + rect.width() * d[4]
            hy = rect.top() + rect.height() * d[5]

            if elapsed < fall_ms:
                t = elapsed / fall_ms
                eased = t * t
                start_y = hy - 44.0 * scale
                cy = start_y + (hy - start_y) * eased
                alpha = round(145 * math.sin(math.pi * min(1.0, t * 1.15)))
                pen = QPen(QColor(218, 224, 248, max(0, alpha)), max(1.0, 1.2 * scale))
                pen.setCapStyle(Qt.RoundCap)
                painter.setPen(pen)
                painter.drawLine(QPointF(hx, cy - 6.5 * scale), QPointF(hx, cy))
            else:
                rt = (elapsed - fall_ms) / ripple_ms
                fade = (1.0 - rt) ** 1.4
                rx = (2.5 + 8.5 * rt) * scale
                ry = rx * 0.42
                pen = QPen(QColor(212, 206, 245, round(135 * fade)), max(0.9, 1.05 * scale))
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(hx, hy), rx, ry)


def draw_watch_ripple(
    painter: QPainter,
    rect: QRect,
    elapsed: int,
    duration_ms: int,
    scale: float,
    art_style: str,
    double_ring: bool = False,
) -> None:
    """在怀表附近绘制柔和淡金光晕与扩展涟漪（唤醒 / 报刻 / 专注完成）。"""
    if elapsed < 0 or elapsed >= duration_ms:
        return
    t = elapsed / duration_ms
    strength = math.sin(math.pi * max(0.0, min(1.0, t)))
    cx = rect.left() + rect.width() * (0.55 if art_style == "original" else 0.56)
    cy = rect.top() + rect.height() * (0.43 if art_style == "original" else 0.65)

    # 核心柔和金晕
    radius = (11.0 + 12.0 * t) * scale
    grad = QRadialGradient(cx, cy, radius)
    grad.setColorAt(0.0, QColor(248, 226, 156, round(175 * strength)))
    grad.setColorAt(0.55, QColor(235, 200, 118, round(85 * strength)))
    grad.setColorAt(1.0, QColor(235, 200, 118, 0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(grad))
    painter.drawEllipse(QPointF(cx, cy), radius, radius)

    # 报刻/专注完成时加双圈细金环
    if double_ring:
        for delay in (0.0, 0.24):
            rt = (t - delay) / (1.0 - delay)
            if 0.0 < rt < 1.0:
                ring_r = (7.0 + 24.0 * rt) * scale
                ring_alpha = round(165 * (1.0 - rt) ** 1.3)
                painter.setPen(QPen(QColor(246, 218, 142, ring_alpha), max(1.0, 1.3 * scale)))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(cx, cy), ring_r, ring_r)


def draw_focus_arc(
    painter: QPainter,
    target: QRect,
    widget_height: int,
    scale: float,
    progress: float,
) -> None:
    """专注模式：在脚底阴影外圈浮现完整紫金进度光环（严格钳位在窗口底边内不裁切）。"""
    cx = target.center().x() + 0.5
    cy = target.bottom() - 4.5 * scale
    rx = max(24.0, target.width() * 0.37)
    max_ry = max(5.0, widget_height - cy - 3.5)
    ry = min(max_ry, max(6.0, rx * 0.20))
    arc_rect = QRectF(cx - rx, cy - ry, rx * 2.0, ry * 2.0)

    # 底层微光轨
    painter.setBrush(Qt.NoBrush)
    painter.setPen(QPen(QColor(186, 168, 232, 68), max(1.6, 2.0 * scale)))
    painter.drawEllipse(arc_rect)

    # 紫金渐变剩余进度弧
    clamped = max(0.0, min(1.0, progress))
    if clamped > 0.005:
        grad = QConicalGradient(cx, cy, 90.0)
        grad.setColorAt(0.0, QColor("#f4d694"))
        grad.setColorAt(0.5, QColor("#cbb2fa"))
        grad.setColorAt(1.0, QColor("#f4d694"))
        pen = QPen(QBrush(grad), max(2.0, 2.5 * scale))
        pen.setCapStyle(Qt.RoundCap)
        painter.setPen(pen)
        span_16 = -round(360.0 * 16.0 * clamped)
        painter.drawArc(arc_rect, 90 * 16, span_16)


def draw_focus_pill(
    painter: QPainter,
    target: QRect,
    widget_height: int,
    remaining_sec: int,
    label_font: QFont,
) -> None:
    """悬停前景层：在脚边绘制精致半透明紫金倒计时胶囊。"""
    mins, secs = divmod(max(0, remaining_sec), 60)
    text = f"{mins:02d}:{secs:02d}"
    metrics = QFontMetrics(label_font)
    tw = metrics.horizontalAdvance(text) + 16
    th = metrics.height() + 5
    cx = target.center().x() + 0.5
    top = min(widget_height - th - 2.0, target.bottom() - th * 0.72)
    pill = QRectF(cx - tw / 2.0, top, tw, th)
    painter.setPen(QPen(QColor(242, 214, 152, 165), 1.0))
    painter.setBrush(QColor(32, 26, 48, 222))
    painter.drawRoundedRect(pill, th / 2.0, th / 2.0)
    painter.setFont(label_font)
    painter.setPen(QColor("#faeacc"))
    painter.drawText(pill, Qt.AlignCenter, text)


def build_shadow_pixmap(sw: int, sh: int, dpr: float, core: QColor, mid: QColor) -> QPixmap:
    """按时段色调生成单张预渲染脚底柔和投影。"""
    pm = QPixmap(math.ceil(sw * dpr), math.ceil(sh * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    grad = QRadialGradient(sw / 2.0, sh / 2.0, sw / 2.0)
    grad.setColorAt(0.0, core)
    grad.setColorAt(0.58, mid)
    grad.setColorAt(1.0, QColor(core.red(), core.green(), core.blue(), 0))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(grad))
    p.drawEllipse(QRectF(0, 0, sw, sh))
    p.end()
    return pm
