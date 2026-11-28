"""Claude のクオータの消費率を `claude -p "/usage"` から読む。

/usage は Claude Code が手元で答えるコマンドで、モデルを呼ばないのでクオータを使わない。
--no-session-persistence でセッションのログも残さない。出てくるのは人が読むための文なので、
次のような行だけを拾う。

    Current session: 5% used · resets Nov 29 at 6:39am (Asia/Tokyo)
    Current week (all models): 2% used · resets Dec 4 at 10:59pm (Asia/Tokyo)
    Current week (Fable): 0% used · resets Dec 4 at 11pm (Asia/Tokyo)

値はアカウント全体のもので、Desktop・ADE・Claude Code Action での消費も含む。
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import subprocess
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .. import db

LINE = re.compile(
    r"^\s*Current (?P<kind>session|week)(?: \((?P<scope>[^)]+)\))?:\s*"
    r"(?P<used><?\s*\d+(?:\.\d+)?)%\s*used"
    r"(?:\s*·\s*resets\s+(?P<reset>.+?))?\s*$"
)
RESET = re.compile(
    r"^(?:(?P<month>[A-Z][a-z]{2}) (?P<day>\d{1,2})(?:,? (?P<year>\d{4}))? at )?"
    r"(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*(?P<ampm>am|pm)"
    r"(?:\s*\((?P<tz>[^)]+)\))?$",
    re.IGNORECASE,
)
MONTHS = {m: i for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun",
                                       "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}  # fmt: skip


class UsageError(Exception):
    pass


def available() -> bool:
    return shutil.which("claude") is not None


def run_usage(timeout: int = 90) -> str:
    # A fixed working directory, so Claude Code keeps one project folder for these runs, not one per cwd.
    cwd = db.data_dir() / "claude-usage"
    cwd.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(
            ["claude", "-p", "/usage", "--no-session-persistence"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        raise UsageError(str(e)) from e
    if proc.returncode != 0:
        raise UsageError((proc.stderr or proc.stdout).strip()[:300] or f"終了コード {proc.returncode}")
    return proc.stdout


def window_name(kind: str, scope: str | None) -> tuple[str, int]:
    if kind == "session":
        return "five_hour", 300
    scope = (scope or "all models").strip().lower()
    if scope == "all models":
        return "seven_day", 10080
    return "seven_day_" + re.sub(r"[^a-z0-9]+", "_", scope).strip("_"), 10080


def parse_reset(text: str, now: datetime) -> int | None:
    """「Nov 29 at 6:39am (Asia/Tokyo)」や「11pm (Asia/Tokyo)」を UNIX 時刻にする。年は今に近い方を取る。"""
    m = RESET.match(text.strip())
    if not m:
        return None
    try:
        tz = ZoneInfo(m["tz"]) if m["tz"] else now.astimezone().tzinfo
    except (ZoneInfoNotFoundError, ValueError):
        return None
    hour = int(m["hour"]) % 12 + (12 if m["ampm"].lower() == "pm" else 0)
    minute = int(m["minute"] or 0)
    local_now = now.astimezone(tz)
    if m["month"]:
        month = MONTHS.get(m["month"].title())
        if month is None:
            return None
        year = int(m["year"]) if m["year"] else local_now.year
        candidates = [year] if m["year"] else [year - 1, year, year + 1]
        times = []
        for y in candidates:
            try:
                times.append(datetime(y, month, int(m["day"]), hour, minute, tzinfo=tz))
            except ValueError:
                continue
        if not times:
            return None
        reset = min(times, key=lambda t: abs((t - now).total_seconds()))
    else:
        reset = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if reset < local_now - timedelta(minutes=1):
            reset += timedelta(days=1)
    return int(reset.timestamp())


def parse(text: str, now: datetime) -> list[tuple[str, int, float, int | None]]:
    """(window, window_minutes, used_percent, resets_at) の並びを返す。"""
    out = []
    for line in text.splitlines():
        m = LINE.match(line)
        if not m:
            continue
        window, minutes = window_name(m["kind"], m["scope"])
        used = float(m["used"].lstrip("<").strip())
        reset = parse_reset(m["reset"], now) if m["reset"] else None
        out.append((window, minutes, used, reset))
    return out


def ingest(conn: sqlite3.Connection, text: str | None = None, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(UTC)
    if text is None:
        text = run_usage()
    rows = parse(text, now)
    if not rows:
        raise UsageError("/usage の出力から消費率を読めなかった(表示が変わったかもしれない)")
    ts = now.isoformat()
    added = 0
    for window, minutes, used, reset in rows:
        cur = conn.execute(
            "INSERT OR IGNORE INTO quota_samples VALUES ('claude', ?, ?, ?, ?, ?)",
            (window, ts, minutes, used, reset),
        )
        added += cur.rowcount
    conn.commit()
    return {"quota_samples": added}
