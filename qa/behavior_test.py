"""无头行为测试：用 offscreen 平台验证核心逻辑，不弹真实窗口。

覆盖：
1. 模块导入
2. 配置校验（非法 scale/pos/state 不崩溃）
3. 三态精灵生成（含 fallback + PNG 加载）
4. 窗口构建（offscreen）
5. 气泡换行
"""
from __future__ import annotations

import os
import sys

# 强制 offscreen，避免需要显示器
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

RESULTS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    status = "PASS" if cond else "FAIL"
    RESULTS.append((name, status, detail))
    print(f"[{status}] {name} {detail}")


def main() -> int:
    # 1. 先构造 QApplication（QPixmap 依赖它）
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication(sys.argv)

    # 2. 导入
    try:
        from shijipet.config import load_settings, _sanitize
        from shijipet.sprites import all_sprites
        from shijipet.window import PetWindow, _fit_keep_aspect
        check("import", True)
    except Exception as e:
        check("import", False, repr(e))
        return 1

    # 2. 配置校验
    s = _sanitize({"scale": "bad", "pos": "x", "state": "evil", "click_action": "??"})
    check("config:scale", s["scale"] == 1.0)
    check("config:pos", s["pos"] is None)
    check("config:state", s["state"] == "idle")
    check("config:click", s["click_action"] == "bubble")
    s2 = _sanitize({"scale": 5.0, "pos": [10, 20], "state": "sleep"})
    check("config:scale-clamp", s2["scale"] == 1.0)
    check("config:pos-keep", s2["pos"] == [10, 20])
    check("config:state-valid", s2["state"] == "sleep")

    # 崩溃输入加固
    import math
    s3 = _sanitize({"state": [], "click_action": {}, "pos": [float("nan"), 1]})
    check("config:state-list", s3["state"] == "idle")
    check("config:click-dict", s3["click_action"] == "bubble")
    check("config:pos-nan", s3["pos"] is None)
    s4 = _sanitize({"pos": [float("inf"), -1], "scale": float("inf")})
    check("config:pos-inf", s4["pos"] is None)
    check("config:scale-inf", s4["scale"] == 1.0)
    s5 = _sanitize({"pos": [True, 3]})  # bool 应被排除
    check("config:pos-bool", s5["pos"] is None)

    # 3. 精灵
    sprites = all_sprites()
    for k in ("idle", "happy", "sleep"):
        ok = k in sprites and sprites[k] is not None and not sprites[k].isNull()
        check(f"sprite:{k}", ok, f"{sprites[k].width()}x{sprites[k].height()}" if ok else "")

    # 4. 气泡换行
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QPixmap
    r = _fit_keep_aspect(QPixmap(512, 768).size(), QRect(0, 0, 260, 160))
    check("fit:aspect", r.width() > 0 and r.height() > 0, f"{r.width()}x{r.height()}")

    # 5. 窗口构建
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication(sys.argv)
        w = PetWindow()
        check("window:build", True)
        w._happy()
        check("window:happy", w.current_state == "happy")
        w._sleep()
        check("window:sleep", w.current_state == "sleep")
        w._wake_show()
        check("window:wake", w.current_state == "idle")
        w.close()
    except Exception as e:
        check("window:build", False, repr(e))

    # 汇总
    failed = [r for r in RESULTS if r[1] == "FAIL"]
    print(f"\n=== 结果：{len(RESULTS) - len(failed)}/{len(RESULTS)} 通过 ===")
    if failed:
        for name, _, detail in failed:
            print(f"  FAIL {name} {detail}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
