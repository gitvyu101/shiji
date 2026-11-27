"""程序绘制 fallback 精灵：用 QPainter 绘制「时寂」三态形象。

优先加载 assets/ 下的透明 PNG，缺素材时使用这里的绘制结果。
三态：idle（待机）、happy（开心）、sleep（睡觉）。
时寂形象：苍灰长发、异色瞳（左黑右白）、深灰长裙、怀表、黑伞。
"""
from __future__ import annotations

import os

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)

from .paths import ART_STYLES, OPTIONAL_ART_STYLES, SPRITE_FILES

CANVAS = 256

# 配色
HAIR = QColor("#c9ced6")       # 灰白发
HAIR_DARK = QColor("#a7aeb8")
EAR_OUTER = QColor("#c9ced6")  # 灰白猫耳外
EAR_INNER = QColor("#f2c6d0")  # 淡粉内耳
DRESS = QColor("#4a4f58")      # 深灰裙
DRESS_DARK = QColor("#3a3e45")
SKIN = QColor("#f2e8e0")
SKIN_SHADE = QColor("#dccfc5")
EYE_LEFT = QColor("#12141c")   # 左眼深邃如黑夜
EYE_RIGHT = QColor("#f4f6fa")  # 右眼苍白如迷雾
UMBRELLA = QColor("#2a2d33")   # 半透明黑伞
UMBRELLA_SEMI = QColor(42, 45, 51, 150)
POCKET_WATCH = QColor("#c8a24a")


def _load_png(state: str) -> QPixmap | None:
    path = SPRITE_FILES.get(state)
    if path and os.path.exists(path):
        pm = QPixmap(path)
        if not pm.isNull():
            return pm
    return None


def get_sprite(state: str) -> QPixmap:
    """获取指定状态的精灵图（原尺寸），优先 assets PNG，缺素材则程序绘制。

    缩放统一交给窗口层，按 KeepAspectRatio 在预留气泡区的绘图矩形内绘制，
    避免 512x768 等大图超出窗口或人物被裁。
    """
    pm = _load_png(state)
    if pm is not None:
        return pm
    return _draw_fallback(state)


def _draw_fallback(state: str) -> QPixmap:
    pm = QPixmap(CANVAS, CANVAS)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    cx = CANVAS / 2

    # 黑伞（顶部）
    _draw_umbrella(p, cx, 48)

    # 长发（灰白，垂落）
    _draw_hair(p, cx)

    # 猫耳（灰白外耳 + 淡粉内耳）
    _draw_ears(p, cx)

    # 头
    _draw_head(p, cx, 96, state)

    # 身体/深灰裙
    _draw_body(p, cx, 150, state)

    # 怀表（腰间）
    _draw_watch(p, cx, 182, state)

    p.end()
    return pm


def _draw_umbrella(p: QPainter, cx: float, y: float) -> None:
    """半透明黑伞。"""
    p.save()
    path = QPainterPath()
    path.moveTo(cx - 78, y)
    path.quadTo(cx, y - 46, cx + 78, y)
    path.closeSubpath()
    p.setPen(QPen(UMBRELLA, 2))
    p.setBrush(QBrush(UMBRELLA_SEMI))
    p.drawPath(path)
    # 伞柄
    p.setPen(QPen(UMBRELLA, 3))
    p.drawLine(QPointF(cx, y), QPointF(cx, y + 58))
    # 伞尖
    p.drawLine(QPointF(cx, y + 58), QPointF(cx - 12, y + 72))
    p.restore()


def _draw_ears(p: QPainter, cx: float) -> None:
    """灰白猫耳 + 淡粉内耳。"""
    p.save()
    p.setPen(Qt.NoPen)
    # 左耳
    outer = QPainterPath()
    outer.moveTo(cx - 40, 74)
    outer.lineTo(cx - 58, 34)
    outer.lineTo(cx - 18, 54)
    outer.closeSubpath()
    p.setBrush(QBrush(EAR_OUTER))
    p.drawPath(outer)
    inner = QPainterPath()
    inner.moveTo(cx - 38, 68)
    inner.lineTo(cx - 50, 42)
    inner.lineTo(cx - 26, 56)
    inner.closeSubpath()
    p.setBrush(QBrush(EAR_INNER))
    p.drawPath(inner)
    # 右耳
    outer2 = QPainterPath()
    outer2.moveTo(cx + 40, 74)
    outer2.lineTo(cx + 58, 34)
    outer2.lineTo(cx + 18, 54)
    outer2.closeSubpath()
    p.setBrush(QBrush(EAR_OUTER))
    p.drawPath(outer2)
    inner2 = QPainterPath()
    inner2.moveTo(cx + 38, 68)
    inner2.lineTo(cx + 50, 42)
    inner2.lineTo(cx + 26, 56)
    inner2.closeSubpath()
    p.setBrush(QBrush(EAR_INNER))
    p.drawPath(inner2)
    p.restore()


def _draw_hair(p: QPainter, cx: float) -> None:
    """灰白长发垂落到裙摆。"""
    p.save()
    grad = QLinearGradient(cx - 40, 80, cx + 40, 200)
    grad.setColorAt(0, HAIR)
    grad.setColorAt(1, HAIR_DARK)
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(grad))
    path = QPainterPath()
    path.moveTo(cx - 46, 90)
    path.cubicTo(cx - 70, 130, cx - 58, 190, cx - 40, 210)
    path.lineTo(cx - 20, 215)
    path.lineTo(cx - 26, 90)
    path.closeSubpath()
    p.drawPath(path)
    path2 = QPainterPath()
    path2.moveTo(cx + 46, 90)
    path2.cubicTo(cx + 70, 130, cx + 58, 190, cx + 40, 210)
    path2.lineTo(cx + 20, 215)
    path2.lineTo(cx + 26, 90)
    path2.closeSubpath()
    p.drawPath(path2)
    p.restore()


def _draw_head(p: QPainter, cx: float, cy: float, state: str) -> None:
    """头部 + 异色瞳 + 表情。"""
    p.save()
    # 脸
    p.setPen(QPen(SKIN_SHADE, 2))
    p.setBrush(QBrush(SKIN))
    p.drawEllipse(QPointF(cx, cy), 40, 42)
    # 刘海
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(HAIR))
    fringe = QPainterPath()
    fringe.moveTo(cx - 40, cy - 14)
    fringe.quadTo(cx, cy - 58, cx + 40, cy - 14)
    fringe.lineTo(cx + 40, cy - 24)
    fringe.quadTo(cx, cy - 46, cx - 40, cy - 24)
    fringe.closeSubpath()
    p.drawPath(fringe)

    # 眼睛：左黑右白（异色瞳）
    eye_y = cy + 2
    if state == "sleep":
        # 闭眼（弧线）
        p.setPen(QPen(QColor("#6a7280"), 3))
        p.drawArc(QRectF(cx - 22, eye_y - 2, 16, 10), 200 * 16, 140 * 16)
        p.drawArc(QRectF(cx + 6, eye_y - 2, 16, 10), 200 * 16, 140 * 16)
    else:
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(EYE_LEFT))
        p.drawEllipse(QPointF(cx - 14, eye_y), 7, 8)
        p.setBrush(QBrush(EYE_RIGHT))
        p.drawEllipse(QPointF(cx + 14, eye_y), 7, 8)
        # 高光
        p.setBrush(QBrush(QColor(255, 255, 255, 200)))
        p.drawEllipse(QPointF(cx - 12, eye_y - 3), 2, 2)
        p.drawEllipse(QPointF(cx + 12, eye_y - 3), 2, 2)

    # 嘴
    if state == "happy":
        p.setPen(QPen(QColor("#b06a6a"), 3))
        p.drawArc(QRectF(cx - 10, cy + 12, 20, 16), 200 * 16, 140 * 16)
    elif state == "sleep":
        p.setPen(QPen(QColor("#b06a6a"), 2))
        p.drawEllipse(QPointF(cx, cy + 16), 3, 3)
    else:
        p.setPen(QPen(QColor("#b06a6a"), 2))
        p.drawArc(QRectF(cx - 8, cy + 10, 16, 12), 200 * 16, 140 * 16)

    # 腮红
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(QColor(255, 170, 170, 90)))
    p.drawEllipse(QPointF(cx - 26, cy + 12), 6, 4)
    p.drawEllipse(QPointF(cx + 26, cy + 12), 6, 4)
    p.restore()


def _draw_body(p: QPainter, cx: float, y: float, state: str) -> None:
    """深灰长裙身体。"""
    p.save()
    grad = QLinearGradient(cx - 30, y, cx + 30, y + 80)
    grad.setColorAt(0, DRESS)
    grad.setColorAt(1, DRESS_DARK)
    p.setPen(QPen(DRESS_DARK, 2))
    p.setBrush(QBrush(grad))
    path = QPainterPath()
    path.moveTo(cx - 22, y)
    path.quadTo(cx - 40, y + 60, cx - 34, y + 92)
    path.lineTo(cx + 34, y + 92)
    path.quadTo(cx + 40, y + 60, cx + 22, y)
    path.closeSubpath()
    p.drawPath(path)
    p.restore()


def _draw_watch(p: QPainter, cx: float, y: float, state: str) -> None:
    """腰间怀表（指针停转）。"""
    p.save()
    p.setPen(QPen(QColor("#8a7540"), 2))
    p.setBrush(QBrush(POCKET_WATCH))
    p.drawEllipse(QPointF(cx - 30, y), 9, 9)
    # 表盘
    p.setPen(QPen(QColor("#5a4a20"), 1))
    p.drawLine(QPointF(cx - 30, y), QPointF(cx - 30, y - 5))  # 停转的指针
    p.drawLine(QPointF(cx - 30, y), QPointF(cx - 26, y + 2))
    p.restore()


def all_sprites(style: str = "chibi") -> dict[str, QPixmap]:
    """Load one style. QImage avoids keeping inactive poses in Qt's file cache."""
    sprites = {}
    for state, path in ART_STYLES[style].items():
        image = QImage(path)
        if not image.isNull():
            sprites[state] = QPixmap.fromImage(image)
    for state in ("idle", "happy", "sleep"):
        if state not in sprites:
            sprites[state] = get_sprite(state)
    if "drag" not in sprites:
        sprites["drag"] = sprites["idle"]
    return sprites


def load_optional_sprite(style: str, pose: str) -> QPixmap | None:
    """按需惰性解码扩展姿态，仅在首次触发时加载，保持启动常驻内存极低。"""
    path = OPTIONAL_ART_STYLES.get(style, {}).get(pose)
    if not path or not os.path.exists(path):
        return None
    image = QImage(path)
    if image.isNull():
        return None
    pixmap = QPixmap.fromImage(image)
    return None if pixmap.isNull() else pixmap
