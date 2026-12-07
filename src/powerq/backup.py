"""Nightly online backup of the SQLite database, with pruning."""

import asyncio
import logging
import re
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from powerq import db
from powerq.config import Settings
from powerq.timeutil import local_to_utc

log = logging.getLogger(__name__)

BACKUP_TIME = (3, 30)
_NAME_RE = re.compile(r"^powerq-(\d{4}-\d{2}-\d{2})\.db$")


def backup_now(db_path: Path, backup_dir: Path, keep_days: int, today: date) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"powerq-{today.isoformat()}.db"
    tmp = target.with_name(target.name + ".tmp")
    tmp.unlink(missing_ok=True)
    with closing(sqlite3.connect(db_path)) as src, closing(sqlite3.connect(tmp)) as dst:
        src.backup(dst)
    tmp.replace(target)

    cutoff = today - timedelta(days=keep_days)
    for path in backup_dir.iterdir():
        match = _NAME_RE.match(path.name)
        if match and date.fromisoformat(match.group(1)) <= cutoff:
            path.unlink()
    return target


def seconds_until_next_backup(now_utc: float, tz: ZoneInfo) -> float:
    local = datetime.fromtimestamp(now_utc, tz).replace(tzinfo=None)
    target = local.replace(hour=BACKUP_TIME[0], minute=BACKUP_TIME[1], second=0, microsecond=0)
    if target <= local:
        target += timedelta(days=1)
    ts = local_to_utc(target, tz) or int(now_utc) + 86400
    return max(1.0, ts - now_utc)


async def backup_loop(conn: sqlite3.Connection, settings: Settings) -> None:
    while True:
        await asyncio.sleep(seconds_until_next_backup(time.time(), settings.tz))
        now = int(time.time())
        today = datetime.fromtimestamp(now, settings.tz).date()
        try:
            path = await asyncio.to_thread(
                backup_now,
                settings.powerq_db_path,
                settings.powerq_backup_dir,
                settings.powerq_backup_keep_days,
                today,
            )
            conn.execute("PRAGMA optimize")
        except Exception as exc:
            log.exception("backup failed")
            db.set_status(conn, "backup", now, error=f"{type(exc).__name__}: {exc}")
        else:
            log.info("backup written to %s", path)
            db.set_status(conn, "backup", now, payload={"file": path.name})
