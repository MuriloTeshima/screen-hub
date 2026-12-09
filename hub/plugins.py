# SPDX-License-Identifier: GPL-3.0-or-later
#
# Screens written by the user: every .py file in the "screens" folder of the data directory is imported
# when the hub starts, and the Screen subclasses it defines are added after the built-in ones.
# A plugin is ordinary Python code running with the hub's rights: only put there files you trust.

import importlib.util
import inspect

from hub.paths import DATA_DIRECTORY
from hub.screens.base import Screen
from library.log import logger

PLUGIN_DIRECTORY = DATA_DIRECTORY / "screens"
errors = {}  # {file name: why it was not loaded}, shown in the Preferences page


def load_plugins(known_ids):
    """Screen classes found in the plugin folder, skipping broken files and ids that already exist."""
    found = []
    errors.clear()
    if not PLUGIN_DIRECTORY.is_dir():
        return found
    taken = set(known_ids)
    for path in sorted(PLUGIN_DIRECTORY.glob("*.py")):
        if path.name.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f"screen_hub_plugin_{path.stem}", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            classes = [c for c in vars(module).values()
                       if inspect.isclass(c) and issubclass(c, Screen) and c.__module__ == module.__name__]
            if not classes:
                raise ValueError("no Screen subclass in the file")
            for cls in classes:
                if not cls.id or not cls.name:
                    raise ValueError(f"{cls.__name__} needs an id and a name")
                if cls.id in taken:
                    raise ValueError(f"the id '{cls.id}' is already used by another screen")
                cls().render(480, 320)  # a screen that cannot even draw would take the display thread down
                taken.add(cls.id)
                found.append(cls)
                logger.info(f"Plugin screen loaded: {cls.name} ({path.name})")
        except Exception as e:
            errors[path.name] = f"{type(e).__name__}: {e}"
            logger.error(f"Plugin {path.name} not loaded: {type(e).__name__}: {e}")
    return found
