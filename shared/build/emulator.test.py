#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks for emulator.py, without an emulator: python3 shared/build/emulator.test.py"""

import importlib.util
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
root = tempfile.TemporaryDirectory()
(Path(root.name) / "Scripts").mkdir()
(Path(root.name) / "Scripts" / "project.toml").write_text('name = "Test"\nenv_prefix = "TST"\n')
os.environ["DEVSCRIPTS_PROJECT"] = root.name
sys.path[:0] = [str(HERE), str(HERE.parent / "lib")]

spec = importlib.util.spec_from_file_location("emulator", HERE / "emulator.py")
emulator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(emulator)

DEVICES = "List of devices attached\nemulator-5554\tdevice\n192.168.1.50:37123\tdevice\nemulator-5556\toffline\n\n"
assert emulator.parse_devices(DEVICES) == {"emulator-5554": "device", "emulator-5556": "offline"}, "a phone is never addressed"
assert emulator.parse_devices("List of devices attached\n\n") == {}

assert emulator.renderer("INFO | emuglConfig_init: vulkan_mode_selected:host gles_mode_selected:host") == "host"
assert emulator.renderer("vulkan_mode_selected:lavapipe gles_mode_selected:swangle") == "swangle"
assert emulator.renderer("") is None

NODE = '<node text="{}" content-desc="{}" class="android.widget.{}" bounds="{}" clickable="{}" password="{}" enabled="{}" />'
XML = ("<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation=\"0\">"
       + NODE.format("Save token", "", "TextView", "[0,0][100,50]", "false", "false", "true")
       + NODE.format("Save", "", "TextView", "[0,60][100,100]", "false", "false", "true")
       + NODE.format("Save", "", "Button", "[0,100][100,200]", "true", "false", "true")
       + NODE.format("", "Tom &amp; Co", "ImageButton", "[10,300][30,340]", "true", "false", "false")
       + NODE.format("", "", "FrameLayout", "[0,0][1080,2400]", "false", "false", "true")
       + "</hierarchy>UI hierchary dumped to: /dev/tty\n")
elements = emulator.parse_screen(XML)
assert [element["text"] for element in elements] == ["Save token", "Save", "Save", "Tom & Co"], "what says nothing is left out"
assert emulator.find_element(elements, "save")["kind"] == "Button", "exact and reacting wins"
assert emulator.find_element(elements, "token")["text"] == "Save token"
assert emulator.find_element(elements, "Cancel") is None
assert emulator.centre(elements[3]) == (20, 320)
assert elements[3]["marks"] == ["disabled"]
assert emulator.parse_screen("ERROR: could not get idle state.") == []

FIELD = '<node text="{}" hint="Email" class="android.widget.{}" bounds="[0,0][9,9]" clickable="{}" enabled="true" />'
FORM = '<?xml version="1.0"?><hierarchy><node text="Email" class="android.widget.TextView" bounds="[0,0][9,9]" />{}</hierarchy>'
empty, filled = (emulator.parse_screen(FORM.format(FIELD.format(value, "EditText", "true"))) for value in ("", "me"))
assert [(element["text"], element["hint"]) for element in (empty[1], filled[1])] == [("Email", ""), ("me", "Email")]
assert emulator.find_element(filled, "email")["kind"] == "EditText", "a filled field is found by its hint, before its label"

EXIT_INFO = "ApplicationExitInfo #0:\\n pid=9 reason=3 (LOW_MEMORY) subreason=0 (UNKNOWN)\\n #1:\\n pid=8 reason=4 (CRASH)"
assert emulator.exit_reason(EXIT_INFO) == "LOW_MEMORY"
assert emulator.exit_reason("") is None

parser = emulator.build_parser()
assert parser.parse_args(["tap", "--at", "5,9"]).at == (5, 9)


def refused(*arguments):
    """Whether the command stops with exit code 2 before anything touches a device."""
    stderr, sys.stderr = sys.stderr, open(os.devnull, "w")

    try:
        parsed = parser.parse_args(arguments)
        parsed.run(parsed)
    except SystemExit as error:
        return error.code == 2
    finally:
        sys.stderr.close()
        sys.stderr = stderr

    return False


assert refused("tap"), "neither a text nor a position"
assert refused("tap", "Save", "--at", "1,2")
assert refused("type", "größer"), "adb cannot type it"
assert refused("set", "theme", "blue")
assert refused("set", "font", "9")
assert refused("key", "launch")
assert refused("do", "tap Save", "start"), "only steps, and all are read before the first one runs"

# A CMake project: the .apk made for the emulator, never the one for the phone, and the emulator's own SDK.
android = emulator.android
android.project.get = {"cpp": {"binary": "app"}, "android.sdk": "/build-sdk", "android.emulator.sdk": "/emulator-sdk"}.get
android.project.root = Path(root.name)
phone = Path(root.name) / "build" / "android" / "app_build_apk" / "app-arm64-v8a.apk"
phone.parent.mkdir(parents=True)
phone.touch()
assert android.emulator_apk() is None
made = Path(root.name) / "build" / "android-emulator" / "app_build_apk" / "app-arm64-v8a.apk"
made.parent.mkdir(parents=True)
made.touch()
assert android.emulator_apk() == made
assert (android.sdk_path(), android.emulator_sdk_path()) == ("/build-sdk", "/emulator-sdk")
android.project.get = {"android.sdk": "/build-sdk"}.get
assert android.emulator_sdk_path() == "/build-sdk"

root.cleanup()
print("ok")
