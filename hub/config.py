# SPDX-License-Identifier: GPL-3.0-or-later
#
# Screen Hub settings, stored in hub-config.yaml (created on first save).

import copy

import yaml

from hub.paths import DATA_DIRECTORY, RESOURCE_DIRECTORY
from library.log import logger

MAIN_DIRECTORY = RESOURCE_DIRECTORY  # bundled resources (res/)
HUB_CONFIG_FILE = DATA_DIRECTORY / "hub-config.yaml"

MODES = ("fixed", "rotate")  # one screen / rotation between screens
DEFAULT_ROTATION_S = 30
DEFAULT_DISPLAY = {"revision": "A", "com_port": "AUTO", "width": 320, "height": 480, "brightness": 20,
                   "orientation": "landscape", "partial_updates": True}


def load(screen_classes) -> dict:
    screen_ids = [s.id for s in screen_classes]
    cfg = {"display": dict(DEFAULT_DISPLAY), "mode": "rotate", "fixed_screen": screen_ids[0], "rotation": [],
           "screens": {}, "check_updates": True}
    if HUB_CONFIG_FILE.exists():
        try:
            with open(HUB_CONFIG_FILE, "rt", encoding="utf8") as f:
                saved = yaml.safe_load(f) or {}
            cfg["display"].update(saved.get("display") or {})
            cfg["check_updates"] = bool(saved.get("check_updates", True))
            if saved.get("mode") in MODES:
                cfg["mode"] = saved["mode"]
            if saved.get("fixed_screen") in screen_ids:
                cfg["fixed_screen"] = saved["fixed_screen"]
            for entry in saved.get("rotation") or []:
                if entry.get("screen") in screen_ids:
                    cfg["rotation"].append({"screen": entry["screen"], "enabled": bool(entry.get("enabled", True)),
                                            "seconds": max(5, int(entry.get("seconds", DEFAULT_ROTATION_S)))})
            for sid, settings in (saved.get("screens") or {}).items():
                if sid in screen_ids and isinstance(settings, dict):
                    cfg["screens"][sid] = settings
        except Exception as e:
            logger.error(f"Invalid {HUB_CONFIG_FILE.name}, using defaults: {e}")

    # Screens not listed yet (e.g. newly added) are appended to the rotation
    known = {e["screen"] for e in cfg["rotation"]}
    for cls in screen_classes:
        if cls.id not in known:
            cfg["rotation"].append({"screen": cls.id, "enabled": cls.rotation_default,
                                    "seconds": DEFAULT_ROTATION_S})
        settings = {f.key: f.default for f in cls.fields}
        settings.update({k: v for k, v in cfg["screens"].get(cls.id, {}).items() if k in settings})
        if settings:
            cfg["screens"][cls.id] = settings
    return cfg


def save(cfg: dict):
    with open(HUB_CONFIG_FILE, "wt", encoding="utf8") as f:
        f.write("# Screen Hub settings - edited from screen-hub.py window\n")
        yaml.safe_dump(copy.deepcopy(cfg), f, sort_keys=False, allow_unicode=True)
