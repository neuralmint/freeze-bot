from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from freeze_bot.state import StateStore  # noqa: E402


@pytest.fixture()
def store(tmp_path):
    state = StateStore(str(tmp_path / "state.sqlite3"))
    try:
        yield state
    finally:
        state.close()
