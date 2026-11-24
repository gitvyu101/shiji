"""时寂桌面窗口、动作和菜单。"""
from __future__ import annotations

import math
import random
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QActionGroup, QColor, QFont, QFontMetrics, QGuiApplication, QIcon, QPainter,
    QPainterPath, QPen, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QWidget

from .config import load_settings, save_settings
from .paths import ASSETS_DIR
from .sprites import all_sprites

DRAG_THRESHOLD = 8
BREATH_CYCLE_MS = 3800
BLINK_DURATION_MS = 145
REACTION_MS = 1250
LANDING_MS = 360
IDLE_FRAME_MS = 56
ACTIVE_FRAME_MS = 32
SLEEP_FRAME_MS = 82

LINES = (
    "你回来了。那就多停留一刻吧。",
    "听见了吗？雨停在伞沿上。",
    "这只怀表不走了。我还是会记得今天。",
    "忙完这一页，就给自己留一点时间吧。",
    "万物皆有定时，而我只是见证。",
    "我也在这里。慢慢来。",
)
MENU_STYLE = """
QMenu {
    background: #282637;
    border: 1px solid #58526c;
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
    def __init__(self) -> None:
        super().__init__()
        self.settings = load_settings()
        self.scale = float(self.settings["scale"])
        self.current_state = "sleep" if self.settings["state"] == "sleep" else "idle"
        self.sprites = all_sprites(self.settings["art_style"])
        self._scaled_sprites: dict[str, QPixmap] = {}
        self._sprite_cache_key: tuple[int, int, float] | None = None
        self._drag_offset: QPoint | None = None
        self._drag_start: QPoint | None = None
        self._dragged = False
        self._drag_angle = 0.0
        self._drag_target_angle = 0.0
        self._last_drag_x = 0
        self._reaction_start = -REACTION_MS
        self._landing_start = -LANDING_MS
        self._wake_start = -LANDING_MS
        self._blink = False
        self._blink_until = 0
        self._bubble_text: str | None = None
        self._bubble_art: QPixmap | None = None
        self._bubble_rect = QRect()
        self._bubble_font = QFont("Microsoft YaHei UI", 10)
        self._sleep_font = QFont("Segoe UI", 10, QFont.Weight.DemiBold)

        self._clock = QElapsedTimer()
        self._clock.start()
        self._next_blink = self._new_blink_time(0)
        self._anim = QTimer(self)
        self._anim.timeout.connect(self._tick)
        self._bubble_timer = QTimer(self, singleShot=True)
        self._bubble_timer.timeout.connect(self._clear_bubble)
        self._reaction_timer = QTimer(self, singleShot=True)
        self._reaction_timer.timeout.connect(self._finish_reaction)

        self._build_ui()
        self._restore_position()

    def _build_ui(self) -> None:
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.settings["always_on_top"])
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("时寂")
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

        motion_action = self.menu.addAction("减少动态")
        motion_action.setCheckable(True)
        motion_action.setChecked(self.settings["reduce_motion"])
        motion_action.toggled.connect(self._set_reduce_motion)
        self._hide_action = self.menu.addAction("隐藏到托盘", self.hide)
        self.menu.addSeparator()
        self.menu.addAction("退出", self._quit)
        self.menu.aboutToShow.connect(self._sync_menu)

    def _sync_menu(self) -> None:
        self._sleep_action.setText("叫醒时寂" if self.current_state == "sleep" else "打个盹")
        self._hide_action.setEnabled(self.isVisible() and self.tray.isVisible())

    def _set_art_style(self, style: str) -> None:
        if self.settings["art_style"] == style:
            return
        self.sprites = all_sprites(style)
        self._scaled_sprites.clear()
        self._sprite_cache_key = None
        self.settings["art_style"] = style
        self._art_actions[style].setChecked(True)
        self._blink = False
        self._blink_until = 0
        self._next_blink = self._new_blink_time(self._clock.elapsed())
        self.update(self._animation_region())
        self._persist()

    def _set_reduce_motion(self, enabled: bool) -> None:
        self.settings["reduce_motion"] = enabled
        self._blink = False
        self._drag_angle = self._drag_target_angle = 0.0
        self._next_blink = self._new_blink_time(self._clock.elapsed())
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

    def _restore_position(self) -> None:
        pos = self.settings["pos"]
        screen = QGuiApplication.primaryScreen()
        if pos is not None:
            self.move(*pos)
        elif screen:
            area = screen.availableGeometry()
            self.move(area.right() - self.width() - 23, area.bottom() - self.height() - 19)
        self._clamp_to_screen()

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
        self.settings["scale"] = self.scale
        save_settings(self.settings)

    def _resize_pet(self) -> None:
        self.setFixedSize(round(244 * self.scale), round(263 * self.scale))
        self._bubble_font.setPointSize(max(8, min(11, round(10 * self.scale**0.45))))
        self._scaled_sprites.clear()
        self._sprite_cache_key = None

    def _set_scale(self, factor: float) -> None:
        if self.scale == factor:
            return
        center = self.x() + self.width() // 2
        bottom = self.y() + self.height()
        self.scale = factor
        self._resize_pet()
        self.move(center - self.width() // 2, bottom - self.height())
        self._clamp_to_screen()
        if factor in self._size_actions:
            self._size_actions[factor].setChecked(True)
        if self._bubble_text:
            self._render_bubble()
        self._persist()
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._next_blink = self._new_blink_time(self._clock.elapsed())
        self._sync_animation()

    def hideEvent(self, event) -> None:
        self._anim.stop()
        self._blink = False
        self._reset_drag()
        self._clear_bubble()
        super().hideEvent(event)

    @staticmethod
    def _new_blink_time(now: int) -> int:
        return now + random.randint(2900, 5200)

    def _sync_animation(self) -> None:
        if not self.isVisible() or self.settings["reduce_motion"]:
            self._anim.stop()
            return
        now = self._clock.elapsed()
        if self._dragged or self.current_state == "happy" or _in_motion(now, self._wake_start, self._landing_start):
            interval = ACTIVE_FRAME_MS
        else:
            interval = SLEEP_FRAME_MS if self.current_state == "sleep" else IDLE_FRAME_MS
        if not self._anim.isActive() or self._anim.interval() != interval:
            self._anim.start(interval)

    def _tick(self) -> None:
        now = self._clock.elapsed()
        if self.current_state == "idle" and not self._dragged:
            if now >= self._next_blink:
                self._blink_until = now + BLINK_DURATION_MS
                self._next_blink = self._new_blink_time(now)
            self._blink = now < self._blink_until
        else:
            self._blink = False
        if self._dragged:
            self._drag_angle += (self._drag_target_angle - self._drag_angle) * 0.4
            self._drag_target_angle *= 0.75
        self._sync_animation()
        self.update(self._animation_region())

    def _animation_region(self) -> QRect:
        top = round(59 * self.scale)
        return QRect(0, top, self.width(), self.height() - top)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        start = event.globalPosition().toPoint()
        self._drag_offset = start - self.frameGeometry().topLeft()
        self._drag_start = start
        self._last_drag_x = start.x()
        event.accept()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_start is None or not event.buttons() & Qt.LeftButton:
            super().mouseMoveEvent(event)
            return
        cursor = event.globalPosition().toPoint()
        if not self._dragged and (cursor - self._drag_start).manhattanLength() > DRAG_THRESHOLD:
            self._dragged = True
            self._clear_bubble()
            self._sync_animation()
        if self._dragged:
            self._drag_target_angle = max(-9.0, min(9.0, (self._last_drag_x - cursor.x()) * 0.32))
            self._last_drag_x = cursor.x()
            self.move(cursor - self._drag_offset)
            self.update(self._animation_region())
        event.accept()

    def _reset_drag(self) -> None:
        self._drag_start = self._drag_offset = None
        self._dragged = False
        self._drag_angle = self._drag_target_angle = 0.0

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or self._drag_start is None:
            super().mouseReleaseEvent(event)
            return
        was_dragged = self._dragged
        self._reset_drag()
        if was_dragged:
            self._landing_start = self._clock.elapsed()
            self._clamp_to_screen()
            self._persist()
            self._sync_animation()
            self.update(self._animation_region())
        else:
            self._on_click()
        event.accept()

    def contextMenuEvent(self, event) -> None:
        self.menu.popup(event.globalPos())
        event.accept()

    def _on_click(self) -> None:
        if self.current_state == "sleep":
            self._wake_show()
            self._show_bubble("唔……现在是哪一刻？")
        else:
            self._happy()
            if self.settings["click_action"] == "bubble":
                self._show_bubble(random.choice(LINES))

    def _greet_from_menu(self) -> None:
        if not self.isVisible():
            self.show()
        self._happy()

    def _happy(self) -> None:
        was_sleeping = self.current_state == "sleep"
        self._blink = False
        self._reaction_start = self._clock.elapsed()
        self.current_state = "happy"
        self._reaction_timer.start(REACTION_MS)
        if was_sleeping:
            self._persist()
        self._sync_animation()
        self.update(self._animation_region())

    def _finish_reaction(self) -> None:
        if self.current_state == "happy":
            self.current_state = "idle"
            self._next_blink = self._new_blink_time(self._clock.elapsed())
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
        self._sync_animation()
        self._persist()
        self.update(self._animation_region())

    def _wake_show(self) -> None:
        was_sleeping = self.current_state == "sleep"
        self._reaction_timer.stop()
        self.current_state = "idle"
        self._wake_start = self._clock.elapsed() if was_sleeping else -LANDING_MS
        self._next_blink = self._new_blink_time(self._clock.elapsed())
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
        self._bubble_text = text
        self._render_bubble()
        self._bubble_timer.start(3000)

    def _wrap_text(self, text: str) -> list[str]:
        metrics = QFontMetrics(self._bubble_font)
        width = max(32, self.width() - 30)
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
        max_lines = max(2, (round(64 * self.scale) - 19) // line_height)
        if len(lines) > max_lines:
            lines = lines[:max_lines]
            lines[-1] = metrics.elidedText(lines[-1] + "…", Qt.TextElideMode.ElideRight, self.width() - 30)
        width = max(metrics.horizontalAdvance(line) for line in lines) + 26
        height = 12 + line_height * len(lines)
        dpr = min(self.devicePixelRatioF(), 3.0)
        art = QPixmap(math.ceil(width * dpr), math.ceil((height + 9) * dpr))
        art.setDevicePixelRatio(dpr)
        art.fill(Qt.transparent)
        painter = QPainter(art)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.moveTo(width / 2 - 5, height - 1)
        path.lineTo(width / 2, height + 6)
        path.lineTo(width / 2 + 5, height - 1)
        path.closeSubpath()
        panel = QPainterPath()
        panel.addRoundedRect(QRectF(1, 1, width - 2, height - 1), 10, 10)
        painter.setPen(QPen(QColor("#9489b2"), 1))
        painter.setBrush(QColor(249, 245, 255, 246))
        painter.drawPath(panel.united(path))
        painter.setFont(self._bubble_font)
        painter.setPen(QColor("#3d334e"))
        for index, line in enumerate(lines):
            painter.drawText(QRect(5, 6 + index * line_height, width - 10, line_height), Qt.AlignCenter, line)
        painter.end()
        self._bubble_art = art
        self._bubble_rect = QRect((self.width() - width) // 2, 5, width, height + 9)
        self.update(previous.united(self._bubble_rect))

    def _clear_bubble(self) -> None:
        self._bubble_timer.stop()
        if self._bubble_art is not None:
            self.update(self._bubble_rect)
        self._bubble_text = None
        self._bubble_art = None
        self._bubble_rect = QRect()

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

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        if event.rect().intersects(self._animation_region()):
            self._draw_character(painter)
        if self._bubble_art is not None and event.rect().intersects(self._bubble_rect):
            painter.drawPixmap(self._bubble_rect.topLeft(), self._bubble_art)
        painter.end()

    def _draw_character(self, painter: QPainter) -> None:
        now = self._clock.elapsed()
        moving = not self.settings["reduce_motion"]
        state = self.current_state
        pose = state
        if self._dragged:
            pose = "drag"
        elif self._blink and "blink" in self.sprites:
            pose = "blink"

        view = self._animation_region().adjusted(8, round(8 * self.scale), -8, -round(11 * self.scale))
        target = _fit_keep_aspect(self.sprites["idle"].size(), view)
        sprite = self._sprite_at_size(pose, target)
        dx, dy, angle, stretch = self._motion(now) if moving else (0.0, 0.0, 0.0, 0.0)
        pivot = QPointF(target.center().x() + 0.5, target.bottom() + 0.5)
        painter.save()
        painter.translate(pivot + QPointF(dx * self.scale, dy * self.scale))
        painter.rotate(angle)
        painter.scale(1.0 - stretch * 0.55, 1.0 + stretch)
        painter.drawPixmap(QRectF(target).translated(-pivot), sprite, QRectF(sprite.rect()))
        painter.restore()
        if moving and not self._dragged:
            if state == "happy":
                self._draw_glints(painter, target, now - self._reaction_start)
            elif state == "sleep":
                self._draw_sleep(painter, target, now)

    def _motion(self, now: int) -> tuple[float, float, float, float]:
        phase = math.tau * now / BREATH_CYCLE_MS
        if self._dragged:
            return 0.0, -4.0, self._drag_angle, 0.015
        if self.current_state == "happy":
            age = (now - self._reaction_start) / 1000
            lift = math.sin(math.pi * min(age / 0.42, 1.0))
            sway = math.sin(age * math.tau * 3.2) * max(0.0, 1.0 - age / 1.1)
            return 0.0, -8.0 * lift, 4.2 * sway, 0.023 * lift
        if _in_motion(now, self._wake_start):
            phase = math.pi * (now - self._wake_start) / LANDING_MS
            return 0.0, -5.0 * math.sin(phase), -2.0 * math.sin(phase), 0.055 * math.sin(phase)
        if _in_motion(now, self._landing_start):
            phase = math.pi * (now - self._landing_start) / LANDING_MS
            return 0.0, 0.0, 1.7 * math.sin(phase * 2), -0.06 * math.sin(phase)
        if self.current_state == "sleep":
            return 0.0, 0.0, 0.0, 0.013 * math.sin(phase)
        return 0.0, -1.2 * (1.0 + math.sin(phase)), 0.38 * math.sin(phase), 0.012 * math.sin(phase)

    def _draw_glints(self, painter: QPainter, rect: QRect, elapsed: int) -> None:
        painter.setPen(Qt.NoPen)
        for index, (x, y, color) in enumerate(((0.88, 0.28, "#cbb5fb"), (0.96, 0.43, "#f4cedc"), (0.13, 0.34, "#f4dbaa"))):
            progress = (elapsed - index * 90) / 840
            if not 0 < progress < 1:
                continue
            strength = math.sin(math.pi * progress)
            brush = QColor(color)
            brush.setAlpha(round(245 * strength))
            painter.setBrush(brush)
            cx = rect.left() + rect.width() * x
            cy = rect.top() + rect.height() * y - 10 * progress * self.scale
            span = (3.0 + 4 * strength) * self.scale
            inset = span * 0.31
            painter.drawPolygon(QPolygonF([
                QPointF(cx, cy - span), QPointF(cx + inset, cy - inset),
                QPointF(cx + span, cy), QPointF(cx + inset, cy + inset),
                QPointF(cx, cy + span), QPointF(cx - inset, cy + inset),
                QPointF(cx - span, cy), QPointF(cx - inset, cy - inset),
            ]))

    def _draw_sleep(self, painter: QPainter, rect: QRect, now: int) -> None:
        painter.setFont(self._sleep_font)
        pos = QPointF(rect.left() + rect.width() * 0.77, rect.bottom() - rect.height() * 0.55)
        for index in range(2):
            progress = ((now + index * 760) % 1520) / 1520
            color = QColor("#c6b3eb")
            color.setAlpha(round(225 * math.sin(math.pi * progress)))
            painter.setPen(QPen(color))
            painter.drawText(pos + QPointF(15 * progress, -22 * progress) * self.scale, "z")


def _in_motion(now: int, *starts: int) -> bool:
    return any(0 <= now - start < LANDING_MS for start in starts)


def _fit_keep_aspect(size: QSize, rect: QRect, breath: float = 1.0) -> QRect:
    """Fit a sprite while preserving its aspect ratio."""
    width, height = max(size.width(), 1), max(size.height(), 1)
    factor = min(rect.width() / width, rect.height() / height) * breath
    width, height = max(round(width * factor), 1), max(round(height * factor), 1)
    return QRect(rect.x() + (rect.width() - width) // 2, rect.y() + (rect.height() - height) // 2, width, height)

