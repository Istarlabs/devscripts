#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks the pure parts of godot.py: the key events of `frames`. Run after touching them:

    python3 ~/dev/tools/devscripts/shared/build/godot.test.py
"""

import contextlib
import importlib.util
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKOUT = os.path.dirname(os.path.dirname(HERE))

# Importing the module looks up its project; this checkout carries its own Scripts/project.toml.
os.environ.setdefault("DEVSCRIPTS_PROJECT", CHECKOUT)
sys.path[:0] = [CHECKOUT, *(entry.path for entry in os.scandir(os.path.dirname(HERE)) if entry.is_dir())]

spec = importlib.util.spec_from_file_location("godot", os.path.join(HERE, "godot.py"))
godot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(godot)


def refused(spec_text):
    with contextlib.redirect_stderr(io.StringIO()):
        try:
            godot.parse_keys(spec_text)
        except SystemExit as exit_:
            return exit_.code == 2
    return False


assert godot.parse_keys(None) == []
assert godot.parse_keys("") == []
assert godot.parse_keys("5:+D, 40:-D") == [(5, "D", True), (40, "D", False)]
assert godot.parse_keys("45:7") == [(45, "7", True), (46, "7", False)], "a bare key is a tap"
assert godot.parse_keys("40:-D,5:+Shift,") == [(5, "Shift", True), (40, "D", False)], "sorted, empty items skipped"
assert refused("3:-"), "a sign alone is no key"
assert refused("D"), "no frame"
assert refused("x:D"), "frame is not a number"
assert refused("5:++D"), "one sign at most"

print("godot.test.py: ok")
