"""Paired ShijiPet Windows executable startup and idle profile."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
from statistics import mean
import subprocess
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import psutil


MIB = 1024 ** 2
LOGICAL_CORES = os.cpu_count()
WindowCallback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.EnumWindows.argtypes = (WindowCallback, wintypes.LPARAM)
user32.IsWindowVisible.argtypes = (wintypes.HWND,)
user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
user32.IsHungAppWindow.argtypes = (wintypes.HWND,)
user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)


@dataclass
class Sample:
    elapsed: float
    cpu_seconds: float
    resident_bytes: int
    private_bytes: int
    members: int


def find_window(pids: set[int]) -> int | None:
    found = None

    @WindowCallback
    def inspect(window, _):
        nonlocal found
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        if pid.value not in pids or not user32.IsWindowVisible(window):
            return True
        if user32.GetWindowTextLengthW(window) and not user32.IsHungAppWindow(window):
            found = window
            return False
        return True

    user32.EnumWindows(inspect, 0)
    return found


def read_tree(root: psutil.Process, start: float) -> tuple[Sample, set[int]]:
    members = root.children(recursive=True)
    members.append(root)
    pids = set()
    cpu = resident = private = 0
    for member in members:
        try:
            with member.oneshot():
                memory = member.memory_info()
                times = member.cpu_times()
        except psutil.NoSuchProcess:
            continue
        pids.add(member.pid)
        cpu += times.user + times.system
        resident += memory.rss
        private += memory.private
    return Sample(perf_counter() - start, cpu, resident, private, len(pids)), pids


def sample_cpu(before: Sample, after: Sample) -> float:
    return 100 * (after.cpu_seconds - before.cpu_seconds) / (
        (after.elapsed - before.elapsed) * LOGICAL_CORES
    )


def measure(executable: Path, idle_seconds: float, reduced_motion: bool) -> dict:
    startup_seconds = 5
    with TemporaryDirectory(prefix="shijipet-settings-", dir=Path(__file__).parent) as isolated:
        if reduced_motion:
            profile = Path(isolated) / "ShijiPet"
            profile.mkdir()
            (profile / "settings.json").write_text(
                json.dumps({"reduce_motion": True}), encoding="utf-8"
            )
        environment = {**os.environ, "APPDATA": isolated}
        environment.pop("QT_QPA_PLATFORM", None)
        start = perf_counter()
        pet = subprocess.Popen([str(executable)], cwd=executable.parent, env=environment)
        root = psutil.Process(pet.pid)
        startup: list[Sample] = []
        ready = None
        try:
            while perf_counter() - start < startup_seconds:
                sample, pids = read_tree(root, start)
                startup.append(sample)
                if ready is None and find_window(pids):
                    ready = sample.elapsed
                sleep(0.075)
            sample, pids = read_tree(root, start)
            startup.append(sample)
            if pet.poll() is not None or not ready:
                raise RuntimeError(f"{executable} did not keep a visible responding window.")
            output = {
                "ready_seconds": round(ready, 3),
                "avg_cpu_first_5s_pct": round(
                    sample_cpu(Sample(0, 0, 0, 0, 0), sample), 3
                ),
                "peak_ws_first_5s_mib": round(max(row.resident_bytes for row in startup) / MIB, 2),
                "peak_private_first_5s_mib": round(max(row.private_bytes for row in startup) / MIB, 2),
            }
            if idle_seconds:
                sleep(max(0, 10 - (perf_counter() - start)))
                first, _ = read_tree(root, start)
                idle = [first]
                while idle[-1].elapsed - first.elapsed < idle_seconds:
                    sleep(1)
                    result, pids = read_tree(root, start)
                    if result.members != first.members or not find_window(pids):
                        raise RuntimeError(f"{executable} lost the visible window or a process.")
                    idle.append(result)
                output.update({
                    "idle_seconds": round(idle[-1].elapsed - first.elapsed, 2),
                    "idle_avg_cpu_pct": round(sample_cpu(first, idle[-1]), 3),
                    "idle_peak_1s_cpu_pct": round(max(
                        sample_cpu(before, after) for before, after in zip(idle, idle[1:])
                    ), 3),
                    "idle_ws_mib": [
                        round(calculation(row.resident_bytes for row in idle) / MIB, 2)
                        for calculation in (min, mean, max)
                    ],
                    "idle_private_mib": [
                        round(calculation(row.private_bytes for row in idle) / MIB, 2)
                        for calculation in (min, mean, max)
                    ],
                    "processes": first.members,
                })
            return output
        finally:
            if root.is_running():
                for child in reversed(root.children(recursive=True)):
                    try:
                        child.terminate()
                    except psutil.NoSuchProcess:
                        pass
                try:
                    pet.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pet.terminate()
                    pet.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executables", type=Path, nargs="+")
    parser.add_argument("--trials", default=3, type=int)
    parser.add_argument("--idle", default=30, type=float)
    parser.add_argument("--reduce-motion", action="store_true")
    options = parser.parse_args()
    print(json.dumps({"logical_cores": LOGICAL_CORES}), flush=True)
    for index in range(options.trials):
        for path in options.executables:
            exe = path.absolute()
            idle = options.idle if index == options.trials - 1 else 0
            stats = measure(exe, idle, options.reduce_motion)
            print(json.dumps({
                "trial": index + 1, "exe": str(exe), "exe_bytes": exe.stat().st_size,
                "reduced_motion": options.reduce_motion, **stats
            }), flush=True)
