"""设置持久化：读写用户 AppData 目录下的 settings.json。"""
from __future__ import annotations

import json
import math
import os
import tempfile

from .paths import ART_STYLES, CONFIG_DIR, CONFIG_PATH

DEFAULTS = {
    "always_on_top": True,
    "reduce_motion": False,
    "art_style": "chibi",
    "scale": 1.0,
    "opacity": 1.0,
    "click_through": False,
    "fps_mode": "high",  # eco / balanced / high
    "hourly_chime": True,
    "sedentary_remind": True,
    "night_auto_sleep": True,
    "lock_auto_sleep": True,
    "fullscreen_mode": "quiet",  # off / quiet / hide
    "perch_mode": "free",  # free / taskbar / window
    "edge_snap": True,
    "pos": None,  # [x, y] 窗口左上角，None 表示首次启动靠右下角
    "state": "idle",  # idle / happy / sleep
    "click_action": "bubble",  # bubble / happy
}

VALID_STATES = {"idle", "happy", "sleep"}
VALID_CLICK = {"bubble", "happy"}
VALID_FPS_MODES = {"eco", "balanced", "high"}
VALID_FULLSCREEN_MODES = {"off", "quiet", "hide"}
VALID_PERCH_MODES = {"free", "taskbar", "window"}
SCALE_MIN, SCALE_MAX = 0.5, 2.0
OPACITY_MIN, OPACITY_MAX = 0.4, 1.0


def _is_finite_number(v) -> bool:
    """严格有限数值：排除 bool、NaN、inf。"""
    if isinstance(v, bool):
        return False
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        return False

    return math.isfinite(f)


def _sanitize(data: dict) -> dict:
    """校验并修正非法值，保证启动不崩溃（含 list/dict/NaN/inf 等异常输入）。"""
    out = dict(DEFAULTS)

    for key in (
        "always_on_top",
        "reduce_motion",
        "click_through",
        "hourly_chime",
        "sedentary_remind",
        "night_auto_sleep",
        "lock_auto_sleep",
        "edge_snap",
    ):
        if isinstance(data.get(key), bool):
            out[key] = data[key]

    style = data.get("art_style")
    if isinstance(style, str) and style in ART_STYLES:
        out["art_style"] = style

    fps_mode = data.get("fps_mode")
    if isinstance(fps_mode, str) and fps_mode in VALID_FPS_MODES:
        out["fps_mode"] = fps_mode

    fs_mode = data.get("fullscreen_mode")
    if isinstance(fs_mode, str) and fs_mode in VALID_FULLSCREEN_MODES:
        out["fullscreen_mode"] = fs_mode

    perch_mode = data.get("perch_mode")
    if isinstance(perch_mode, str) and perch_mode in VALID_PERCH_MODES:
        out["perch_mode"] = perch_mode

    # scale
    try:
        value = data.get("scale", 1.0)
        scale = 1.0 if isinstance(value, bool) else float(value)

        if not (math.isfinite(scale) and SCALE_MIN <= scale <= SCALE_MAX):
            scale = 1.0
    except (TypeError, ValueError, OverflowError):
        scale = 1.0
    out["scale"] = round(scale, 2)

    # opacity
    try:
        op_val = data.get("opacity", 1.0)
        opacity = 1.0 if isinstance(op_val, bool) else float(op_val)
        if not (math.isfinite(opacity) and OPACITY_MIN <= opacity <= OPACITY_MAX):
            opacity = 1.0
    except (TypeError, ValueError, OverflowError):
        opacity = 1.0
    out["opacity"] = round(opacity, 2)

    # pos: 必须为 [有限数值, 有限数值]，且排除 bool/NaN/inf
    pos = data.get("pos")
    if (
        isinstance(pos, (list, tuple))
        and len(pos) == 2
        and all(_is_finite_number(v) and abs(float(v)) <= 1_000_000 for v in pos)
    ):
        try:
            out["pos"] = [int(float(pos[0])), int(float(pos[1]))]
        except (OverflowError, ValueError):
            out["pos"] = None
    else:
        out["pos"] = None

    # state：先保证是字符串，再 membership
    state = data.get("state", "idle")
    if isinstance(state, str) and state in VALID_STATES:
        out["state"] = state
    else:
        out["state"] = "idle"

    # click_action：先保证是字符串，再 membership
    click = data.get("click_action", "bubble")
    if isinstance(click, str) and click in VALID_CLICK:
        out["click_action"] = click
    else:
        out["click_action"] = "bubble"

    return out


def _ensure_dir() -> None:
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
    except Exception:
        pass


def load_settings() -> dict:
    data = dict(DEFAULTS)
    _ensure_dir()
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                data.update(saved)
    except Exception:
        # 配置损坏时回退默认值，不阻断启动。
        pass
    return _sanitize(data)


def save_settings(data: dict) -> None:
    _ensure_dir()
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=CONFIG_DIR, prefix=".settings-", delete=False
        ) as temp:
            temp_path = temp.name
            json.dump(data, temp, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(temp_path, CONFIG_PATH)
        temp_path = None
    except (OSError, ValueError, TypeError):
        pass
    finally:
        if temp_path is not None:
            try:
                os.unlink(temp_path)
            except OSError:
                pass
