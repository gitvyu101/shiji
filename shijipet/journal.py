"""「瞬光手札」纯离线专注陪伴统计（%APPDATA%/ShijiPet/journal.json，带文件锁防覆盖，零隐私外传）。"""
from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import json
import os
import sys
import tempfile
import time

from .paths import CONFIG_DIR, JOURNAL_PATH

MAX_RETENTION_DAYS = 90


def _sanitize_int(value, minimum: int = 0, maximum: int = 10_000_000) -> int:
    if isinstance(value, bool):
        return minimum
    try:
        num = int(value)
    except (TypeError, ValueError, OverflowError):
        return minimum
    return max(minimum, min(maximum, num))


def _parse_date(text: str) -> dt.date | None:
    if not isinstance(text, str) or len(text) != 10:
        return None
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        return None


def _sanitize_time(text) -> str:
    if not isinstance(text, str) or len(text) != 5 or text[2] != ":":
        return ""
    hh, mm = text[:2], text[3:]
    if not (hh.isascii() and hh.isdigit() and mm.isascii() and mm.isdigit()):
        return ""
    if 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59:
        return text
    return ""


@contextmanager
def _journal_file_lock(path: str):
    """基于伴生锁文件的短时跨进程互斥锁，保护「重读 → 追加 → 裁剪 → 替换」原子事务。"""
    lock_path = path + ".lock"
    parent = os.path.dirname(lock_path) or CONFIG_DIR
    fd = None
    locked = False
    try:
        try:
            os.makedirs(parent, exist_ok=True)
            fd = os.open(lock_path, os.O_CREAT | os.O_RDWR)
            if sys.platform == "win32":
                import msvcrt

                deadline = time.monotonic() + 0.25
                while True:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            break
                        time.sleep(0.01)
            else:
                locked = True
        except OSError:
            locked = False
        yield locked
    finally:
        if fd is not None:
            if locked and sys.platform == "win32":
                try:
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except OSError:
                    pass
            try:
                os.close(fd)
            except OSError:
                pass


class FocusJournal:
    """记录由时寂时间沙漏完成的离线专注片段；不记录任何应用名或窗口标题。"""

    def __init__(self, path: str | None = None) -> None:
        self._path = path or JOURNAL_PATH
        self._loaded = False
        self._sessions: list[dict] = []
        self._total_minutes = 0
        self._total_sessions = 0

    def _read_disk(self) -> tuple[bool, list[dict], int, int]:
        """从磁盘读取并清洗数据；返回 (ok, sessions, total_minutes, total_sessions)。
        文件不存在视为干净空表 (ok=True)；临时 I/O 锁定返回 ok=False 以避免拿空数据覆写完好文件。
        """
        if not os.path.exists(self._path):
            return True, [], 0, 0
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except FileNotFoundError:
            return True, [], 0, 0
        except (ValueError, json.JSONDecodeError):
            # JSON 语法损坏时安全回退空表（可重新写入恢复）
            return True, [], 0, 0
        except OSError:
            return False, [], 0, 0

        if not isinstance(raw, dict):
            return True, [], 0, 0
        sessions = raw.get("sessions", [])
        cleaned: list[dict] = []
        if isinstance(sessions, list):
            for item in sessions:
                if not isinstance(item, dict):
                    continue
                day = _parse_date(item.get("date", ""))
                mins = _sanitize_int(item.get("minutes", 0), 0, 180)
                if day is None or mins <= 0:
                    continue
                cleaned.append(
                    {
                        "date": day.isoformat(),
                        "minutes": mins,
                        "ended_at": _sanitize_time(item.get("ended_at", "")),
                    }
                )
        cleaned = cleaned[-500:]
        recent_mins = sum(item["minutes"] for item in cleaned)
        recent_cnt = len(cleaned)
        total_minutes = max(recent_mins, _sanitize_int(raw.get("total_minutes", recent_mins)))
        total_sessions = max(recent_cnt, _sanitize_int(raw.get("total_sessions", recent_cnt)))
        return True, cleaned, total_minutes, total_sessions

    def _ensure_loaded(self) -> bool:
        if self._loaded:
            return True
        ok, sessions, total_minutes, total_sessions = self._read_disk()
        if not ok:
            return False
        self._sessions = sessions
        self._total_minutes = total_minutes
        self._total_sessions = total_sessions
        self._loaded = True
        return True

    def _write_disk(self, sessions: list[dict], total_minutes: int, total_sessions: int) -> bool:
        parent = os.path.dirname(self._path) or CONFIG_DIR
        temp_path = None
        try:
            os.makedirs(parent, exist_ok=True)
            payload = {
                "version": 1,
                "total_minutes": total_minutes,
                "total_sessions": total_sessions,
                "sessions": sessions,
            }
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=parent, prefix=".journal-", delete=False
            ) as temp:
                temp_path = temp.name
                json.dump(payload, temp, ensure_ascii=False, indent=2)
            os.replace(temp_path, self._path)
            temp_path = None
            return True
        except (OSError, ValueError, TypeError):
            return False
        finally:
            if temp_path is not None:
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass

    @staticmethod
    def _prune(sessions: list[dict], today: dt.date) -> list[dict]:
        cutoff = today - dt.timedelta(days=MAX_RETENTION_DAYS)
        return [
            item
            for item in sessions
            if (d := _parse_date(item["date"])) is not None and d >= cutoff
        ][-500:]

    def record_session(self, minutes: int, now_dt: dt.datetime | None = None) -> tuple[bool, dict[str, int]]:
        """在跨进程锁下执行 重读 → 追加 → 裁剪 → 原子替换，成功后再更新内存缓存。"""
        mins = _sanitize_int(minutes, 1, 180)
        stamp = now_dt or dt.datetime.now()
        today = stamp.date()
        saved = False
        with _journal_file_lock(self._path) as locked:
            if locked:
                ok, sessions, total_minutes, total_sessions = self._read_disk()
                if ok:
                    sessions.append(
                        {
                            "date": today.isoformat(),
                            "minutes": mins,
                            "ended_at": _sanitize_time(stamp.strftime("%H:%M")),
                        }
                    )
                    total_minutes += mins
                    total_sessions += 1
                    sessions = self._prune(sessions, today)
                    if self._write_disk(sessions, total_minutes, total_sessions):
                        self._sessions = sessions
                        self._total_minutes = total_minutes
                        self._total_sessions = total_sessions
                        self._loaded = True
                        saved = True
        return saved, self.summary(stamp)

    def summary(self, now_dt: dt.datetime | None = None) -> dict[str, int]:
        self._ensure_loaded()
        today = (now_dt or dt.datetime.now()).date()
        week_start = today - dt.timedelta(days=today.weekday())
        today_minutes = 0
        week_minutes = 0
        active_days: set[dt.date] = set()
        for item in self._sessions:
            d = _parse_date(item["date"])
            if d is None:
                continue
            mins = item["minutes"]
            active_days.add(d)
            if d == today:
                today_minutes += mins
            if week_start <= d <= today:
                week_minutes += mins
        streak = 0
        cursor = today if today in active_days else today - dt.timedelta(days=1)
        while cursor in active_days:
            streak += 1
            cursor -= dt.timedelta(days=1)
        return {
            "today_minutes": today_minutes,
            "week_minutes": week_minutes,
            "total_minutes": self._total_minutes,
            "total_sessions": self._total_sessions,
            "streak_days": streak,
        }
