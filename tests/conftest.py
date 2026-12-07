from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from powerq import db

TZ = ZoneInfo("Europe/Brussels")


def utc(*args: int) -> int:
    """Epoch seconds of a Brussels wall-clock time."""
    return int(datetime(*args, tzinfo=TZ).timestamp())


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    yield c
    c.close()
