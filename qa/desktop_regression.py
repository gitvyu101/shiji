"""Exercise ShijiPet interactions and report object counts and Windows process memory.

Run with an isolated settings directory and Qt's offscreen plugin:
    python qa/desktop_regression.py --rounds 1000
"""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import gc
import hashlib
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


class ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("page_faults", wintypes.DWORD),
        ("peak_working_set", ctypes.c_size_t),
        ("working_set", ctypes.c_size_t),
        ("peak_paged_pool", ctypes.c_size_t),
        ("paged_pool", ctypes.c_size_t),
        ("peak_nonpaged_pool", ctypes.c_size_t),
        ("nonpaged_pool", ctypes.c_size_t),
        ("pagefile", ctypes.c_size_t),
        ("peak_pagefile", ctypes.c_size_t),
        ("private_bytes", ctypes.c_size_t),
    ]


def process_memory() -> dict[str, float]:
    """Sample committed private bytes separately from the resident working set."""
    if sys.platform != "win32":
        return {}
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    current_process = kernel.GetCurrentProcess
    current_process.restype = wintypes.HANDLE
    get_memory = kernel.K32GetProcessMemoryInfo
    get_memory.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(ProcessMemoryCounters),
        wintypes.DWORD,
    ]
    get_memory.restype = wintypes.BOOL
    result = ProcessMemoryCounters()
    result.size = ctypes.sizeof(result)
    if not get_memory(current_process(), ctypes.byref(result), result.size):
        raise ctypes.WinError(ctypes.get_last_error())
    return {
        "private_mib": round(result.private_bytes / (1024 ** 2), 3),
        "working_set_mib": round(result.working_set / (1024 ** 2), 3),
    }


def run_checks(rounds: int, require_chibi: bool) -> None:
    from PySide6.QtCore import (
        QCoreApplication, QEvent, QObject, QPoint, QTimer, Qt, qInstallMessageHandler,
    )
    from PySide6.QtGui import QContextMenuEvent, QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

    from shijipet.config import load_settings
    from shijipet.paths import CHIBI_SPRITE_FILES, SPRITE_FILES
    from shijipet.window import PetWindow

    def qt_message(message_type, context, message: str) -> None:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            if message in {
                "This plugin does not support raise()",
                "This plugin does not support grabbing the keyboard",
                "This plugin does not support propagateSizeHints()",
                "This plugin does not support setting window masks",
            } or message.startswith("QObject::connect: No such signal QPlatformNativeInterface"):
                return
        print(f"Qt: {message}", file=sys.stderr)

    qInstallMessageHandler(qt_message)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    window = PetWindow()
    window.show()
    app.processEvents()
    menu = window.menu
    if window.tray.contextMenu() is not menu:
        raise AssertionError("The tray and the pet did not share their persistent menu.")
    if require_chibi:
        expected = ("idle", "happy", "sleep", "drag", "blink")
        dimensions = set()
        hashes = set()
        for pose in expected:
            art = QImage(CHIBI_SPRITE_FILES[pose])
            if art.isNull() or pose not in window.sprites or art.size() != window.sprites[pose].size():
                raise AssertionError(f"The matching chibi asset was not loaded for {pose}.")
            corners = ((0, 0), (art.width() - 1, 0), (0, art.height() - 1),
                       (art.width() - 1, art.height() - 1))
            if not art.hasAlphaChannel() or any(art.pixelColor(*corner).alpha() for corner in corners):
                raise AssertionError(f"The chibi asset for {pose} does not have transparent corners.")
            dimensions.add((art.width(), art.height()))
            hashes.add(hashlib.blake2b(art.constBits(), digest_size=16).digest())
        if len(dimensions) != 1 or len(hashes) != len(expected):
            raise AssertionError("Chibi poses do not have a common size and distinct frames.")
        print(f"PASS {len(expected)} distinct and transparent chibi poses, {dimensions.pop()}")

    def frame_digest() -> bytes:
        image = window.grab().toImage()
        return hashlib.blake2b(image.constBits(), digest_size=16).digest()

    def click_position() -> QPoint:
        return QPoint(window.width() // 2, window.height() * 3 // 4)

    def count_state() -> dict[str, int]:
        return {
            "objects": len(window.findChildren(QObject)),
            "timers": len(window.findChildren(QTimer)),
            "menus": len(window.findChildren(QMenu)),
            "widgets": len(app.allWidgets()),
        }

    def flush_events() -> None:
        app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()
        app.processEvents()

    def open_context_menu() -> None:
        local = click_position()
        event = QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, local, window.mapToGlobal(local)
        )
        QTimer.singleShot(0, menu.hide)
        QApplication.sendEvent(window, event)
        app.processEvents()
        if not event.isAccepted() or window.menu is not menu:
            raise AssertionError("The right-click context event did not reuse the pet menu.")

    def drag(offset: QPoint) -> None:
        start = click_position()
        QTest.mousePress(window, Qt.MouseButton.LeftButton, pos=start)
        QTest.mouseMove(window, start + offset, 1)
        QTest.mouseRelease(window, Qt.MouseButton.LeftButton, pos=start + offset)

    image = window.grab().toImage()
    if not any(
        image.pixelColor(x, y).alpha() > 200
        for y in range(image.height() // 2, image.height(), 9)
        for x in range(image.width() // 4, image.width() * 3 // 4, 9)
    ):
        raise AssertionError("The pet failed to render opaque pixels in its art area.")
    art_menu = next(action.menu() for action in menu.actions() if action.text() == "立绘")
    art_actions = {action.text(): action for action in art_menu.actions()}
    chibi_action = art_actions["Q 版立绘"]
    original_action = art_actions["原版立绘"]
    initial_pos = window.pos()
    window._sleep()
    chibi_frame = frame_digest()
    original_action.trigger()
    if not original_action.isChecked() or chibi_action.isChecked():
        raise AssertionError("The selected artwork was not checked exclusively.")
    if window.pos() != initial_pos or window.current_state != "sleep":
        raise AssertionError("Switching artwork changed the pet's location or state.")
    if frame_digest() == chibi_frame or window.sprites["idle"].size() != QImage(SPRITE_FILES["idle"]).size():
        raise AssertionError("The original artwork did not render.")
    if load_settings()["art_style"] != "original":
        raise AssertionError("The selected artwork was not saved.")
    restored = PetWindow()
    if not restored._art_actions["original"].isChecked() or restored.current_state != "sleep":
        raise AssertionError("The new window did not restore the selected artwork and state.")
    restored.tray.hide()
    restored.close()
    restored.deleteLater()
    flush_events()
    chibi_action.trigger()
    if not chibi_action.isChecked() or load_settings()["art_style"] != "chibi":
        raise AssertionError("Switching back to chibi did not update the selection.")
    window._wake_show()
    QTest.qWait(370)
    print("PASS menu artwork switch, unchanged position and state, and startup restoration")
    original_frame = frame_digest()
    QTest.qWait(350)
    if frame_digest() == original_frame:
        raise AssertionError("Idle animation did not change the rendered frame.")
    print("PASS idle art and animated frame")
    if require_chibi:
        window._next_blink = window._clock.elapsed()
        window._tick()
        frame_digest()
        if not window._blink or "blink" not in window._scaled_sprites:
            raise AssertionError("The idle animation did not render its blink sprite.")
        print("PASS the idle animation renders the chibi blink pose")

    QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=click_position())
    if window._bubble_art is None:
        raise AssertionError("Clicking the awake pet did not show a speech bubble.")
    if window.current_state != "happy":
        raise AssertionError("Clicking the awake pet did not start the greeting pose.")
    first_wave = frame_digest()
    QTest.qWait(120)
    if frame_digest() == first_wave:
        raise AssertionError("The greeting did not advance to a different rendered frame.")
    window._sleep()
    QTest.qWait(1500)
    if window.current_state != "sleep":
        raise AssertionError("An old greeting reset the newer sleep state.")
    window._wake_show()
    if window.current_state != "idle":
        raise AssertionError("Wake did not return the pet to its idle state.")
    window.hide()
    QTest.qWait(120)
    if window._anim.isActive():
        raise AssertionError("The recurring animation timer kept running while hidden.")
    window._on_tray_activated(QSystemTrayIcon.ActivationReason.Trigger)
    if not window.isVisible() or not window._anim.isActive():
        raise AssertionError("Wake did not resume visible animation.")
    print("PASS rendered greeting, speech bubble, sleep race, wake and hidden timer")

    motion = next(action for action in menu.actions() if action.text() == "减少动态")
    motion.trigger()
    if not window.settings["reduce_motion"] or window._anim.isActive():
        raise AssertionError("Reducing motion did not disable continuous repainting.")
    window._happy()
    first_reduced = frame_digest()
    QTest.qWait(160)
    if frame_digest() != first_reduced:
        raise AssertionError("Reduced motion still animated the greeting frame.")
    motion.trigger()
    if window.settings["reduce_motion"] or not window._anim.isActive():
        raise AssertionError("Turning reduced motion off did not restore animation.")
    window._wake_show()
    print("PASS reduced-motion menu toggle and static greeting")

    available = app.primaryScreen().availableGeometry()
    window.move(available.center() - window.rect().center())
    before = window.pos()
    drag(QPoint(28, 12))
    if window.pos() == before:
        raise AssertionError("The drag gesture did not move the widget.")
    if not available.contains(window.frameGeometry()):
        raise AssertionError("The widget left the available screen.")
    landing = frame_digest()
    QTest.qWait(90)
    if frame_digest() == landing:
        raise AssertionError("The release did not advance the landing animation.")
    open_context_menu()
    nap = next(action for action in menu.actions() if action.text() == "打个盹")
    nap.trigger()
    open_context_menu()
    if window.current_state != "sleep" or nap.text() != "叫醒时寂":
        raise AssertionError("The menu did not reflect the new sleep state.")
    nap.trigger()
    if window.current_state != "idle":
        raise AssertionError("The sleep menu action did not wake the pet.")
    print("PASS Qt mouse drag, animated landing and right-click sleep/wake")

    sizes = (0.8, 1.0, 1.3)

    def interaction(round_number: int) -> None:
        window._set_scale(sizes[round_number % len(sizes)])
        QTest.mouseClick(window, Qt.MouseButton.LeftButton, pos=click_position())
        if round_number % 5 == 0:
            window._sleep()
            window._wake_show()
        if round_number % 12 == 0:
            open_context_menu()
        if round_number % 20 == 0:
            original_action.trigger()
            frame_digest()
            chibi_action.trigger()
        if round_number % 20 == 0:
            window.move(available.center() - window.rect().center())
            drag(QPoint(15, 10))
            QTest.qWait(8)
        app.processEvents()

    for index in range(120):
        interaction(index)
    flush_events()
    baseline_counts = count_state()
    samples = [{"rounds": 0, **process_memory()}]
    for index in range(1, rounds + 1):
        interaction(index)
        if index % 100 == 0 or index == rounds:
            flush_events()
            sample = {"rounds": index, **process_memory()}
            counts = count_state()
            if counts != baseline_counts:
                raise AssertionError(f"Qt counts changed: {baseline_counts} -> {counts}")
            if len(window._scaled_sprites) > len(window.sprites):
                raise AssertionError("The scaled artwork cache exceeded its pose count.")
            samples.append(sample)
            print(json.dumps({**sample, **counts}), flush=True)
    private_samples = [sample["private_mib"] for sample in samples if "private_mib" in sample]
    if private_samples and private_samples[-1] - min(private_samples) > 4:
        raise AssertionError(f"Private memory grew by more than 4 MiB: {private_samples}")
    saved = load_settings()
    if saved["scale"] != window.scale or saved["pos"] != [window.x(), window.y()]:
        raise AssertionError("The current scale and position failed to round-trip through settings.")
    window.close()
    app.processEvents()
    print(json.dumps({"rounds_completed": rounds, "object_counts": baseline_counts, "memory": samples}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=1000)
    parser.add_argument("--require-chibi", action="store_true")
    arguments = parser.parse_args()
    if arguments.rounds <= 0:
        parser.error("--rounds must be positive")
    sys.path.insert(0, str(Path(__file__).absolute().parent.parent))
    with TemporaryDirectory(
        prefix="shijipet-qa-", dir=os.environ.get("SHIJIPET_QA_TEMP_ROOT")
    ) as settings:
        os.environ["APPDATA"] = settings
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        fonts = Path(os.environ.get("WINDIR", "")) / "Fonts"
        if sys.platform == "win32" and fonts.is_dir():
            os.environ.setdefault("QT_QPA_FONTDIR", str(fonts))
        run_checks(arguments.rounds, arguments.require_chibi)
