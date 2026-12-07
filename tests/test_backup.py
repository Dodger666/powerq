import sqlite3
from datetime import date

from conftest import TZ, utc

from powerq.backup import backup_now, seconds_until_next_backup


def test_backup_copies_and_prunes(tmp_path, conn):
    conn.execute("INSERT INTO solar_daily VALUES ('2026-06-01', 1.0, 0)")
    conn.commit()
    backups = tmp_path / "backup"
    backups.mkdir()
    old = backups / "powerq-2026-05-01.db"
    old.write_bytes(b"")
    keep = backups / "powerq-2026-05-25.db"
    keep.write_bytes(b"")
    db_path = conn.execute("PRAGMA database_list").fetchone()[2]

    target = backup_now(db_path, backups, 14, date(2026, 6, 1))

    assert target.name == "powerq-2026-06-01.db"
    assert not old.exists()
    assert keep.exists()
    copy = sqlite3.connect(target)
    assert copy.execute("SELECT COUNT(*) FROM solar_daily").fetchone()[0] == 1
    copy.close()


def test_next_backup_time():
    assert seconds_until_next_backup(utc(2026, 6, 1, 3, 0), TZ) == 1800
    assert seconds_until_next_backup(utc(2026, 6, 1, 4, 0), TZ) == 23.5 * 3600
