"""多姿态动作状态机与预乘透明 125ms 交叉淡化合成器（零 QObject，支持惰性解码与中断平滑衔接）。"""
from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage, QPainter, QPixmap

from .sprites import load_optional_sprite

POSE_FADE_MS = 125
YAWN_MS = 780
STRETCH_MS = 650

POSE_FALLBACK = {
    "blush": "happy",
    "focus": "idle",
    "yawn": "sleep",
    "stretch": "happy",
}


def in_span(now: int, start: int, duration: int) -> bool:
    return 0 <= now - start < duration


class PoseController:
    """管理当前姿态、哈欠/伸懒腰过渡、失败加载缓存与预乘交叉淡化缓冲。"""

    def __init__(self) -> None:
        self.yawn_start = -YAWN_MS
        self.stretch_start = -STRETCH_MS
        self.last_pose: str | None = None
        self.prev_pose: str | None = None
        self.fade_start = -POSE_FADE_MS
        self.missing_poses: set[tuple[str, str]] = set()
        self._fade_buffer: QImage | None = None
        self._fade_buffer_valid = False
        self._interrupted_from: QImage | None = None

    def clear_buffer(self) -> None:
        self._fade_buffer = None
        self._fade_buffer_valid = False
        self._interrupted_from = None

    def reset_fade(self, *, clear_missing: bool = False) -> None:
        self.last_pose = None
        self.prev_pose = None
        self.fade_start = -POSE_FADE_MS
        self.clear_buffer()
        if clear_missing:
            self.missing_poses.clear()

    def reset_all(self, *, clear_missing: bool = False) -> None:
        self.yawn_start = -YAWN_MS
        self.stretch_start = -STRETCH_MS
        self.reset_fade(clear_missing=clear_missing)

    def trigger_yawn(self, now: int, moving: bool) -> None:
        self.yawn_start = now if moving else -YAWN_MS
        self.stretch_start = -STRETCH_MS

    def trigger_stretch(self, now: int, moving: bool) -> None:
        self.yawn_start = -YAWN_MS
        self.stretch_start = now if moving else -STRETCH_MS

    def clear_transitions(self) -> None:
        self.yawn_start = -YAWN_MS
        self.stretch_start = -STRETCH_MS

    def has_active_motion(self, now: int) -> bool:
        return (
            in_span(now, self.yawn_start, YAWN_MS)
            or in_span(now, self.stretch_start, STRETCH_MS)
            or in_span(now, self.fade_start, POSE_FADE_MS)
        )

    def resolve_sprite_key(self, pose: str, style: str, sprites: dict[str, QPixmap]) -> str:
        """扩展姿态按需惰性解码，缺帧/损坏按 (style, pose) 缓存失败并优雅回退核心姿态。"""
        if pose in sprites:
            return pose
        cache_key = (style, pose)
        if cache_key not in self.missing_poses:
            loaded = load_optional_sprite(style, pose)
            if loaded is not None:
                sprites[pose] = loaded
                return pose
            self.missing_poses.add(cache_key)
        fallback = POSE_FALLBACK.get(pose, "idle")
        return fallback if fallback in sprites else "idle"

    def resolve_pose(
        self,
        *,
        now: int,
        moving: bool,
        current_state: str,
        dragged: bool,
        blink: bool,
        reaction_is_pat: bool,
        focus_active: bool,
        style: str,
        sprites: dict[str, QPixmap],
    ) -> str:
        """优先级：拖拽 > 眨眼 > 摸头脸红/开心/伸懒腰 > 睡前哈欠/打盹 > 伸懒腰 > 专注 > 待机。"""
        if dragged:
            return self.resolve_sprite_key("drag", style, sprites)
        if blink and "blink" in sprites:
            return "blink"
        if current_state == "happy":
            if reaction_is_pat:
                return self.resolve_sprite_key("blush", style, sprites)
            if moving and in_span(now, self.stretch_start, STRETCH_MS):
                return self.resolve_sprite_key("stretch", style, sprites)
            return "happy"
        if current_state == "sleep":
            if moving and in_span(now, self.yawn_start, YAWN_MS):
                return self.resolve_sprite_key("yawn", style, sprites)
            return "sleep"
        if moving and in_span(now, self.stretch_start, STRETCH_MS):
            return self.resolve_sprite_key("stretch", style, sprites)
        if focus_active:
            return self.resolve_sprite_key("focus", style, sprites)
        return "idle"

    def update_pose_fade(
        self,
        *,
        now: int,
        moving: bool,
        current_state: str,
        dragged: bool,
        blink: bool,
        reaction_is_pat: bool,
        focus_active: bool,
        style: str,
        sprites: dict[str, QPixmap],
    ) -> str:
        """更新姿态与 125ms 交叉淡化锚点（眨眼与拖拽进出即时切换；淡化中途切态无缝衔接快照）。"""
        pose = self.resolve_pose(
            now=now,
            moving=moving,
            current_state=current_state,
            dragged=dragged,
            blink=blink,
            reaction_is_pat=reaction_is_pat,
            focus_active=focus_active,
            style=style,
            sprites=sprites,
        )
        if self.last_pose is None:
            self.last_pose = pose
            self.prev_pose = None
            self.fade_start = -POSE_FADE_MS
            self._fade_buffer_valid = False
            self._interrupted_from = None
            return pose
        if pose != self.last_pose:
            if (
                moving
                and not dragged
                and pose not in ("blink", "drag")
                and self.last_pose not in ("blink", "drag")
                and self.last_pose in sprites
            ):
                if (
                    self.prev_pose is not None
                    and in_span(now, self.fade_start, POSE_FADE_MS)
                    and self._fade_buffer is not None
                    and self._fade_buffer_valid
                ):
                    self._interrupted_from = self._fade_buffer.copy()
                else:
                    self._interrupted_from = None
                self.prev_pose = self.last_pose
                self.fade_start = now
                self._fade_buffer_valid = False
            else:
                self.prev_pose = None
                self.fade_start = -POSE_FADE_MS
                self._fade_buffer_valid = False
                self._interrupted_from = None
            self.last_pose = pose
        elif self.prev_pose is not None and not in_span(now, self.fade_start, POSE_FADE_MS):
            self.prev_pose = None
            self._fade_buffer_valid = False
            self._interrupted_from = None
        return pose

    def fade_alpha(self, now: int, moving: bool, sprites: dict[str, QPixmap]) -> float | None:
        if (
            not moving
            or self.prev_pose is None
            or self.prev_pose not in sprites
            or not in_span(now, self.fade_start, POSE_FADE_MS)
        ):
            return None
        t = (now - self.fade_start) / POSE_FADE_MS
        return 1.0 - (1.0 - t) ** 2

    def blend_fade_image(self, prev_sprite: QPixmap, curr_sprite: QPixmap, alpha: float) -> QImage:
        """在复用预乘透明缓冲中用 Source+opacity 精确线性插值两帧，保证重叠实心区域 100% 不透出桌面。"""
        size = curr_sprite.size()
        if self._fade_buffer is None or self._fade_buffer.size() != size:
            self._fade_buffer = QImage(size, QImage.Format_ARGB32_Premultiplied)
        self._fade_buffer.fill(0)
        dst = QRectF(0.0, 0.0, float(size.width()), float(size.height()))
        buf_painter = QPainter(self._fade_buffer)
        buf_painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        buf_painter.setCompositionMode(QPainter.CompositionMode_Source)
        buf_painter.setOpacity(1.0)
        if self._interrupted_from is not None and self._interrupted_from.size() == size:
            buf_painter.drawImage(dst, self._interrupted_from, QRectF(self._interrupted_from.rect()))
        else:
            buf_painter.drawPixmap(dst, prev_sprite, QRectF(prev_sprite.rect()))
        buf_painter.setOpacity(alpha)
        buf_painter.drawPixmap(dst, curr_sprite, QRectF(curr_sprite.rect()))
        buf_painter.end()
        self._fade_buffer_valid = True
        return self._fade_buffer
