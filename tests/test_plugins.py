# SPDX-License-Identifier: GPL-3.0-or-later

from hub import plugins

GOOD = '''
from PIL import Image
from hub.screens.base import Screen, Field


class HelloScreen(Screen):
    id = "hello"
    name = "Hello"
    fields = [Field("text", "Text", "str", "Hello")]

    def fetch(self):
        return True

    def render(self, width, height):
        return Image.new("RGB", (width, height), (0, 0, 0))
'''


def test_plugins_are_loaded_and_broken_ones_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(plugins, "PLUGIN_DIRECTORY", tmp_path)
    (tmp_path / "hello.py").write_text(GOOD, encoding="utf-8")
    (tmp_path / "syntax.py").write_text("def broken(:\n", encoding="utf-8")
    (tmp_path / "empty.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "clash.py").write_text(GOOD.replace('"hello"', '"clock"'), encoding="utf-8")
    (tmp_path / "crash.py").write_text(GOOD.replace('"hello"', '"crash"').replace(
        "return Image.new", "return 1 / 0  # Image.new"), encoding="utf-8")
    (tmp_path / "_helper.py").write_text("raise RuntimeError('never imported')\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")

    found = plugins.load_plugins(["clock", "pc"])
    assert [cls.id for cls in found] == ["hello"]
    assert found[0]().render(480, 320).size == (480, 320)
    assert set(plugins.errors) == {"syntax.py", "empty.py", "clash.py", "crash.py"}
    assert "already used" in plugins.errors["clash.py"]


def test_no_plugin_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(plugins, "PLUGIN_DIRECTORY", tmp_path / "missing")
    assert plugins.load_plugins([]) == [] and plugins.errors == {}
