# SPDX-License-Identifier: GPL-3.0-or-later
#
# Test setup. The hub decides where its data goes when it is imported, so the temporary data folder is
# chosen here, before any test imports it. Nothing in the tests opens a real display or the user's settings.

import os
import sys
import tempfile
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parent.parent
DATA = Path(tempfile.mkdtemp(prefix="screen-hub-tests-"))
(DATA / "hub-config.yaml").write_text("display:\n  revision: SIMU\n", encoding="utf8")
os.environ["SCREEN_HUB_DATA_DIR"] = str(DATA)
os.chdir(DATA)  # the display library writes its log in the current directory
sys.path.insert(0, str(PROJECT))


@pytest.fixture
def data_dir():
    return DATA


@pytest.fixture(autouse=True)
def default_prefs():
    """Every test starts with Celsius and the 24-hour clock, and leaves no notice behind."""
    from hub import notify, prefs
    prefs.configure({})
    while not notify.pending.empty():
        notify.pending.get()
    yield
    prefs.configure({})


@pytest.fixture
def silent(monkeypatch):
    """No sound during the tests."""
    from hub import notify
    monkeypatch.setattr(notify, "play_sound", lambda: None)
