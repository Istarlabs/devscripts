#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""One entry point for trying an app in the Android emulator: start it, operate the app, look at it.

    python3 Scripts/emulator.py list                       the emulators on this machine, and which one runs
    python3 Scripts/emulator.py start [--discard] [--window]  start it on the graphics card, wait for the boot, unlock it
    python3 Scripts/emulator.py status                     device, renderer, app version, screen in front, settings
    python3 Scripts/emulator.py stop

    python3 Scripts/emulator.py install [--fresh] [--grant]  the newest .apk of `dotnet.py android build`
                                                           or `cpp.py android build --emulator`
    python3 Scripts/emulator.py open | close               start the app and wait until it is in front | stop it
    python3 Scripts/emulator.py certificate CA.crt         bring a certificate authority in, for a server of your own

    python3 Scripts/emulator.py screen                     what is on screen: text, position, * = reacts to a tap
    python3 Scripts/emulator.py tap "Orders" [--long]      by text or description; --at 540,1200 by position
    python3 Scripts/emulator.py type "one" --into Search [--clear]     --file F types a secret without printing it
    python3 Scripts/emulator.py key back                   back, home, enter, tab, delete, recents, or a key code
    python3 Scripts/emulator.py swipe up
    python3 Scripts/emulator.py hide-keyboard
    python3 Scripts/emulator.py wait "Saved" [--gone] [--timeout 20]
    python3 Scripts/emulator.py shot NAME [--out DIR]      a screenshot at half size (--full for all pixels)
    python3 Scripts/emulator.py sheet OUT.png A.png B.png  several screenshots side by side

    python3 Scripts/emulator.py set theme dark             theme dark|light, font 1.5, network on|off,
                                                           rotation portrait|landscape

    python3 Scripts/emulator.py do "tap Manga" "type one --into Search" "key enter" "shot search"
                                                           several of these in one call; stops at the first that fails

Only an emulator is ever addressed: a phone attached at the same time is left alone. With two emulators running,
{PREFIX}_EMULATOR=emulator-5556 names the one meant.

tap, type and wait look for the element until it is there (10 seconds by default), so no `sleep` is needed
between two steps. An exact match wins over a part of a text, and one that reacts to taps over one that does not.
Texts are those on screen, in the emulator's language. A field is found by its hint as well, also once it is filled in;
`screen` then shows the hint in brackets.

`start` forces the host's graphics card and refuses to go on when the emulator falls back to software rendering,
which costs whole CPU cores and crashed here without a window. Its window stays hidden, so it never takes the focus
from the program somebody is working in; `--window` shows it. `--discard` throws away everything done in the
session when it stops, so an emulator that holds another app's data can be used without leaving a trace.

An app that forbids screenshots (FLAG_SECURE) gives a black `shot`; `screen` still reads it.

Configuration, in Scripts/project.toml:

    [android.emulator]
    avd = "Test"            optional while there is only one
    pin = "1234"            optional: its screen lock, typed by `start` and `unlock`
    sdk = "~/Android/Sdk"   optional: the SDK that holds the emulator, when the build uses another one

Exit code 0 only when the step worked, 1 when it did not, 2 when it was refused.
"""
import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import android
from project import project

KEYS = {"back": 4, "home": 3, "enter": 66, "tab": 61, "delete": 67, "escape": 111, "recents": 187}
SWIPES = {"up": (0.5, 0.75, 0.5, 0.25), "down": (0.5, 0.35, 0.5, 0.8),
          "left": (0.85, 0.5, 0.15, 0.5), "right": (0.15, 0.5, 0.85, 0.5)}
STEPS = ("open", "close", "screen", "tap", "type", "key", "swipe", "hide-keyboard", "wait", "shot", "set", "unlock")

BOOT_TIMEOUT = 180
# Right after a cold boot Android 17 kills even the app in front (LOW_MEMORY), with a default AVD's 2 GB and with 4.
MEMORY_MEGABYTES = 8192
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "devscripts" / "emulator"

fail = android.fail


class StepFailed(Exception):
    """The step was fine to ask for, but did not work: exit code 1."""


# ---------------------------------------------------------------- the emulator itself

def emulator_binary():
    path = Path(android.emulator_sdk_path()) / "emulator" / "emulator"

    if not path.is_file():
        fail(f"no emulator in {android.emulator_sdk_path()} - install the SDK package `emulator`")

    return str(path)


def sdk_environment():
    return {**os.environ, "ANDROID_HOME": android.emulator_sdk_path(), "ANDROID_SDK_ROOT": android.emulator_sdk_path()}


def avds():
    output = subprocess.run([emulator_binary(), "-list-avds"], capture_output=True, text=True, env=sdk_environment()).stdout

    # The emulator prints its own INFO lines between the names.
    return [line.strip() for line in output.splitlines() if re.fullmatch(r"[\w.-]+", line.strip())]


def parse_devices(output):
    """serial -> state of the emulators in `adb devices`; phones are left out."""
    rows = [line.split() for line in output.splitlines()[1:] if line.strip()]

    return {row[0]: row[1] for row in rows if len(row) > 1 and row[0].startswith("emulator-")}


def running():
    return parse_devices(subprocess.run([android.adb_path(), "devices"], capture_output=True, text=True).stdout)


def serial():
    named = project.env("EMULATOR")
    found = running()

    if named:
        if named not in found:
            fail(f"{project.env_name('EMULATOR')} is {named}, which is not running")

        return named

    if not found:
        fail("no emulator is running - `emulator.py start`")

    if len(found) > 1:
        fail(f"{len(found)} emulators are running ({', '.join(found)}): set {project.env_name('EMULATOR')}")

    return next(iter(found))


def adb(*arguments, binary=False, check=True, timeout=60, errors=False):
    """adb against the emulator, never against whatever else is attached. `errors` adds what it wrote to stderr."""
    command = [android.adb_path(), "-s", serial(), *arguments]

    try:
        completed = subprocess.run(command, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise StepFailed(f"adb {arguments[0]} did not answer within {timeout} s") from None

    if check and completed.returncode != 0:
        raise StepFailed(f"adb {' '.join(arguments[:3])}: {(completed.stderr or completed.stdout).decode(errors='replace').strip()}")

    if binary:
        return completed.stdout

    return (completed.stdout + (completed.stderr if errors else b"")).decode(errors="replace")


def shell(*arguments, check=True):
    """A command on the device. adb joins its arguments and a shell there splits them again, hence the quoting."""
    return adb("shell", " ".join(shlex.quote(str(argument)) for argument in arguments), check=check).strip()


def avd_of(device):
    output = subprocess.run([android.adb_path(), "-s", device, "emu", "avd", "name"], capture_output=True, text=True).stdout

    return output.splitlines()[0].strip() if output.strip() else "?"


def renderer(log_text):
    """'host' for the graphics card, another name for software, None while the log does not say."""
    match = re.search(r"gles_mode_selected:(\w+)", log_text)

    return match.group(1) if match else None


def log_file(avd):
    return CACHE / f"{avd}.log"


def last_lines(path, count=12):
    return "\n".join(path.read_text(errors="replace").splitlines()[-count:]) if path.is_file() else ""


def command_list(_):
    active = {avd_of(device): device for device in running()}
    configured = project.get("android.emulator.avd")

    for name in avds():
        notes = [note for note in (f"running as {active[name]}" if name in active else "",
                                   "configured for this project" if name == configured else "") if note]
        print(f"{name}{'  (' + ', '.join(notes) + ')' if notes else ''}")


def command_start(arguments):
    known = avds()
    name = arguments.avd or project.get("android.emulator.avd") or (known[0] if len(known) == 1 else None)

    if name is None:
        fail(f"which one? --avd or android.emulator.avd in project.toml; there are: {', '.join(known) or 'none'}")

    if name not in known:
        fail(f"no emulator named {name}; there are: {', '.join(known) or 'none'}")

    if running():
        fail(f"already running: {', '.join(f'{avd_of(device)} ({device})' for device in running())}")

    log = log_file(name)
    log.parent.mkdir(parents=True, exist_ok=True)
    # No snapshot is ever loaded, so none is saved either: saving one opens a "Saving state" window at the end.
    # After a crash the next start asks whether the report may be sent, and waits for the answer before it boots.
    command = [emulator_binary(), "-avd", name, "-gpu", "host", "-no-snapshot", "-crash-report-mode", "never",
               "-no-boot-anim", "-no-audio", "-memory", str(MEMORY_MEGABYTES)]

    if not arguments.window:
        # Hidden, not -no-window: without a window the emulator picks a software renderer whatever -gpu says.
        command.append("-qt-hide-window")

    if arguments.discard:
        command.append("-read-only")

    started = time.monotonic()

    with open(log, "wb") as handle:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                                   env=sdk_environment(), start_new_session=True)

    while time.monotonic() - started < BOOT_TIMEOUT:
        if process.poll() is not None:
            raise StepFailed(f"the emulator ended with exit code {process.returncode}\n{last_lines(log)}\n  whole log: {log}")

        mode = renderer(log.read_text(errors="replace"))

        if mode not in (None, "host"):
            process.terminate()
            raise StepFailed(f"the emulator chose software rendering ({mode}) and was stopped\n  whole log: {log}")

        if "device" in running().values() and shell("getprop", "sys.boot_completed", check=False) == "1":
            break

        time.sleep(1)
    else:
        raise StepFailed(f"{name} did not boot within {BOOT_TIMEOUT} s; it is still running\n  whole log: {log}")

    print(f"{name} runs as {serial()} on the graphics card, booted in {time.monotonic() - started:.0f} s"
          f"{', changes are discarded at the end' if arguments.discard else ''}")
    command_unlock(arguments)


def command_stop(_):
    device = serial()
    adb("emu", "kill")
    deadline = time.monotonic() + 40

    while device in running():
        if time.monotonic() > deadline:
            raise StepFailed(f"{device} is still there after 40 s")

        time.sleep(0.5)

    print(f"stopped {device}")


def locked():
    return bool(re.search(r"(mDreamingLockscreen|isKeyguardShowing|mShowingLockscreen)=true", shell("dumpsys", "window")))


def command_unlock(_):
    shell("input", "keyevent", "224")
    shell("wm", "dismiss-keyguard", check=False)
    pin = project.get("android.emulator.pin")

    for attempt in range(8):
        if not locked():
            print("unlocked")
            return

        # The PIN pad needs a moment to appear, and a PIN typed too early goes nowhere.
        if attempt in (1, 5) and pin:
            shell("input", "text", str(pin))
            shell("input", "keyevent", str(KEYS["enter"]))

        time.sleep(1)

    raise StepFailed("the screen is still locked" + ("" if pin else " - set android.emulator.pin in project.toml"))


def focused_activity():
    match = re.search(r"topResumedActivity=\S*\{\S+ \S+ ([\w.]+)/([\w.$]+)", shell("dumpsys", "activity", "activities"))

    return match.groups() if match else ("?", "?")


def installed_version():
    match = re.search(r"versionName=(\S+)", shell("dumpsys", "package", android.application_id(), check=False))

    return match.group(1) if match else None


def command_status(_):
    device = serial()
    name = avd_of(device)
    log = log_file(name)
    package, activity = focused_activity()
    rows = {
        "emulator": f"{name} ({device})",
        "renderer": (renderer(log.read_text(errors="replace")) if log.is_file() else None) or "unknown, not started by this script",
        "app": f"{android.application_id()} {installed_version() or 'not installed'}",
        "in front": f"{package} {activity.rsplit('.', 1)[-1]}",
        "language": shell("getprop", "persist.sys.locale") or shell("getprop", "ro.product.locale"),
        "theme": shell("cmd", "uimode", "night").replace("Night mode:", "night mode"),
        "font scale": shell("settings", "get", "system", "font_scale"),
        "free space": shell("df", "-h", "/data").splitlines()[-1].split()[3],
    }

    for label, value in rows.items():
        print(f"{label:<11} {value}")


# ---------------------------------------------------------------- the app

def command_install(arguments):
    apk = Path(arguments.apk) if arguments.apk else android.emulator_apk()

    if apk is None or not apk.is_file():
        fail("no .apk for the emulator built yet - `dotnet.py android build` or `cpp.py android build --emulator` first" if apk is None else f"{apk} does not exist")

    application = android.application_id()

    if arguments.fresh and installed_version():
        adb("uninstall", application)
        print(f"removed the installed copy and its data in {avd_of(serial())}")

    output = adb("install", "--no-incremental", "-r", *(["-g"] if arguments.grant else []), str(apk), check=False, timeout=180, errors=True)

    if "INSUFFICIENT_STORAGE" in output:
        raise StepFailed("not installed: no space left - every installation leaves about 130 MB behind until the emulator restarts\n"
                         "  `emulator.py stop`, then `emulator.py start --discard`")

    if "Success" not in output:
        raise StepFailed(f"not installed: {output.strip() or 'see `logs.py --android`'}\n"
                         "  signed with another key than the installed copy? --fresh removes that one with its data")

    print(f"installed {application} {installed_version()} from {apk.name}")


def command_certificate(arguments):
    source = Path(arguments.file)

    if not source.is_file():
        fail(f"{source} does not exist")

    if "PRIVATE KEY" in source.read_text(errors="replace"):
        fail(f"{source} holds a private key, which does not belong into an emulator")

    adb("push", str(source), f"/sdcard/Download/{source.name}")
    shell("am", "start", "-a", "android.settings.SECURITY_SETTINGS")
    print(f"{source.name} is in the emulator's downloads, and its security settings are open\n"
          "  Android installs a certificate authority only by hand: go on with `screen` and `tap`\n"
          "  Android 17 had forgotten it after each restart: install it in the session that needs it")


def exit_reason(output):
    """Why Android says the app's last process ended (the newest entry comes first). None without one."""
    match = re.search(r"reason=\d+ \(([^)]+)\)", output)

    return match.group(1) if match else None


def command_open(arguments):
    application = android.application_id()
    component = shell("cmd", "package", "resolve-activity", "--brief", application).splitlines()[-1]

    if "/" not in component:
        raise StepFailed(f"{application} is not installed - `emulator.py install`")

    shell("am", "start", "-n", component)
    deadline = time.monotonic() + arguments.timeout
    seen = 0

    while time.monotonic() < deadline:
        package = focused_activity()[0]

        if "permissioncontroller" in package:
            print("a permission dialog is in front: `screen` shows it, `install --grant` avoids it")
            return

        # A process that dies while starting is in front for a moment as well.
        alive = package == application and shell("pidof", application, check=False)
        seen = seen + 1 if alive else 0

        if seen == 4:
            print(f"{application} is in front")
            return

        time.sleep(0.5)

    reason = exit_reason(shell("dumpsys", "activity", "exit-info", application, check=False))
    raise StepFailed(f"{application} is not in front after {arguments.timeout:.0f} s"
                     f"{f'; Android gives as its last end: {reason}' if reason else ''}\n"
                     "  `logs.py --android --crash` shows a crash")


def command_close(_):
    shell("am", "force-stop", android.application_id())
    print(f"stopped {android.application_id()}")


# ---------------------------------------------------------------- operating it

def parse_screen(xml):
    """The elements of a uiautomator dump that say something or react, in reading order of the dump."""
    start = xml.find("<?xml")
    end = xml.rfind("</hierarchy>")

    if start < 0 or end < 0:
        return []

    elements = []

    for node in ElementTree.fromstring(xml[start:end + len("</hierarchy>")]).iter("node"):
        box = tuple(int(value) for value in re.findall(r"-?\d+", node.get("bounds", "")))
        text = node.get("text") or node.get("content-desc") or node.get("hint") or ""
        element = {
            "text": text,
            # The name of a field that is filled in: its text is the value then.
            "hint": node.get("hint", "") if node.get("hint") != text else "",
            "kind": node.get("class", "").rsplit(".", 1)[-1],
            "box": box,
            "reacts": "true" in (node.get("clickable"), node.get("checkable")),
            "marks": [name for name in ("checked", "selected", "focused") if node.get(name) == "true"]
                     + (["disabled"] if node.get("enabled") == "false" else []),
        }

        if len(box) == 4 and (element["text"] or element["reacts"]):
            elements.append(element)

    return elements


def find_element(elements, text):
    """Exact before partial, reacting before passive, then the first on screen. None when nothing matches."""
    wanted = text.casefold()

    def says(element):
        return element["text"].casefold(), element["hint"].casefold()

    matches = [element for element in elements if any(wanted in part for part in says(element))]

    return min(matches, key=lambda element: (wanted not in says(element), not element["reacts"]), default=None)


def centre(element):
    left, top, right, bottom = element["box"]

    return (left + right) // 2, (top + bottom) // 2


def read_screen():
    for _ in range(3):
        elements = parse_screen(adb("exec-out", "uiautomator", "dump", "/dev/tty", check=False))

        if elements:
            return elements

        # "could not get idle state": something on screen is animating.
        time.sleep(0.5)

    raise StepFailed("the screen could not be read (something keeps moving?); `shot` still works")


def await_element(text, timeout):
    deadline = time.monotonic() + timeout

    while True:
        elements = read_screen()
        element = find_element(elements, text)

        if element:
            return element

        if time.monotonic() >= deadline:
            seen = [entry["text"] for entry in elements if entry["text"]]
            raise StepFailed(f"\"{text}\" is not on screen after {timeout:.0f} s. There is: {' | '.join(seen[:25])}")

        time.sleep(0.3)


def command_screen(_):
    package, activity = focused_activity()
    print(f"{package} {activity.rsplit('.', 1)[-1]}")

    for element in read_screen():
        left, top, right, bottom = element["box"]
        marks = f"  [{', '.join(element['marks'])}]" if element["marks"] else ""
        hint = f"  ({element['hint']})" if element["hint"] else ""
        print(f"{'*' if element['reacts'] else ' '} {left:>4},{top:<4} {right - left:>4}x{bottom - top:<4} {element['kind']:<12} {element['text']}{hint}{marks}")


def position(value):
    match = re.fullmatch(r"(\d+),(\d+)", value)

    if not match:
        raise argparse.ArgumentTypeError("a position is X,Y, for example 540,1200")

    return int(match.group(1)), int(match.group(2))


def press(point, long=False):
    x, y = point

    if long:
        shell("input", "swipe", x, y, x, y, 900)
    else:
        shell("input", "tap", x, y)


def command_tap(arguments):
    if (arguments.text is None) == (arguments.at is None):
        fail("tap needs either a text or --at X,Y")

    point, label = arguments.at, "the position"

    if arguments.text is not None:
        element = await_element(arguments.text, arguments.timeout)

        if "disabled" in element["marks"]:
            raise StepFailed(f"\"{element['text']}\" is disabled")

        point, label = centre(element), f"\"{element['text']}\""

    press(point, arguments.long)
    print(f"{'long-pressed' if arguments.long else 'tapped'} {label} at {point[0]},{point[1]}")


def command_type(arguments):
    if (arguments.text is None) == (arguments.file is None):
        fail("type needs either a text or --file")

    text = arguments.text if arguments.file is None else Path(arguments.file).expanduser().read_text(encoding="utf-8").strip()

    # `input text` knows the key map of a US keyboard and drops or crashes on everything else.
    if not text.isascii() or not text.isprintable():
        fail("adb can only type plain ASCII characters")

    if arguments.into:
        press(centre(await_element(arguments.into, arguments.timeout)))

    if arguments.clear:
        field = next((entry for entry in read_screen() if "focused" in entry["marks"] and entry["kind"] == "EditText"), None)

        if field is None:
            raise StepFailed("no text field has the focus - name one with --into")

        shell("input", "keyevent", 123, *[KEYS["delete"]] * len(field["text"]))

    if text:
        # %s is adb's spelling of a space.
        shell("input", "text", text.replace(" ", "%s"))

    print(f"typed {len(text)} characters" if arguments.file else f"typed \"{text}\"")


def command_key(arguments):
    code = KEYS.get(arguments.name.lower(), arguments.name)

    if not str(code).isdigit():
        fail(f"no key {arguments.name}; known: {', '.join(KEYS)}, or a number")

    shell("input", "keyevent", code)
    print(f"pressed {arguments.name}")


def command_swipe(arguments):
    width, height = (int(value) for value in re.findall(r"(\d+)x(\d+)", shell("wm", "size"))[-1])
    points = [round(share * size) for share, size in zip(SWIPES[arguments.direction], (width, height) * 2)]
    shell("input", "swipe", *points, 300)
    print(f"swiped {arguments.direction}")


def keyboard_open():
    return "mInputShown=true" in shell("dumpsys", "input_method")


def command_hide_keyboard(_):
    # Escape and not back: back leaves the page when the keyboard is already gone.
    if not keyboard_open():
        print("the keyboard is not open")
        return

    shell("input", "keyevent", KEYS["escape"])
    deadline = time.monotonic() + 3

    while keyboard_open():
        if time.monotonic() > deadline:
            raise StepFailed("the keyboard is still open")

        time.sleep(0.2)

    print("closed the keyboard")


def command_wait(arguments):
    if not arguments.gone:
        print(f"\"{await_element(arguments.text, arguments.timeout)['text']}\" is on screen")
        return

    deadline = time.monotonic() + arguments.timeout

    while find_element(read_screen(), arguments.text):
        if time.monotonic() >= deadline:
            raise StepFailed(f"\"{arguments.text}\" is still on screen after {arguments.timeout:.0f} s")

        time.sleep(0.3)

    print(f"\"{arguments.text}\" is gone")


def magick():
    found = shutil.which("magick")

    if not found:
        fail("ImageMagick (`magick`) is not installed; `shot --full` works without it")

    return found


def command_shot(arguments):
    converter = None if arguments.full else magick()
    folder = Path(arguments.out).expanduser() if arguments.out else Path(tempfile.gettempdir()) / "emulator-shots" / project.name
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{arguments.name.removesuffix('.png')}.png"
    data, before = adb("exec-out", "screencap", "-p", binary=True), None
    deadline = time.monotonic() + 3

    # Not in the middle of a page change: two pictures in a row have to be the same. A blinking cursor never is.
    while data != before and time.monotonic() < deadline:
        time.sleep(0.2)
        data, before = adb("exec-out", "screencap", "-p", binary=True), data

    if not data.startswith(b"\x89PNG"):
        raise StepFailed("the emulator returned no picture")

    path.write_bytes(data)

    if converter:
        subprocess.run([converter, str(path), "-resize", "50%", str(path)], check=True)

    print(path)


def command_sheet(arguments):
    missing = [name for name in arguments.shots if not Path(name).is_file()]

    if missing:
        fail(f"does not exist: {', '.join(missing)}")

    subprocess.run([magick(), *arguments.shots, "-background", "white", "-splice", "12x0", "+append", arguments.target], check=True)
    print(arguments.target)


SETTINGS = {
    "theme": ("dark", "light"),
    "network": ("on", "off"),
    "rotation": ("portrait", "landscape"),
    "font": None,
}


def command_set(arguments):
    name, value = arguments.setting, arguments.value
    allowed = SETTINGS[name]

    if allowed and value not in allowed:
        fail(f"{name} is one of: {', '.join(allowed)}")

    if name == "font" and not (re.fullmatch(r"\d(\.\d+)?", value) and 0.5 <= float(value) <= 2):
        fail("font is a scale from 0.5 to 2, 1.0 is normal")

    if name == "theme":
        shell("cmd", "uimode", "night", "yes" if value == "dark" else "no")
    elif name == "network":
        for radio in ("wifi", "data"):
            shell("svc", radio, "enable" if value == "on" else "disable")
    elif name == "rotation":
        shell("settings", "put", "system", "accelerometer_rotation", 0)
        shell("settings", "put", "system", "user_rotation", 1 if value == "landscape" else 0)
    else:
        shell("settings", "put", "system", "font_scale", value)

    # Android rebuilds the page in front, and nothing says when it is done.
    time.sleep(1)
    print(f"{name}: {value}")


def command_do(arguments):
    steps = []

    # All of them are read before the first one runs, so a typo in step five does not leave four steps done.
    for text in arguments.steps:
        words = shlex.split(text)

        if not words or words[0] not in STEPS:
            fail(f"not a step: {text!r}; steps are {', '.join(STEPS)}")

        steps.append((text, build_parser().parse_args(words)))

    for number, (text, step) in enumerate(steps, 1):
        try:
            step.run(step)
        except StepFailed as error:
            raise StepFailed(f"step {number} of {len(steps)} ({text}): {error}") from None


def build_parser():
    parser = argparse.ArgumentParser(prog="emulator.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def command(name, run, text):
        entry = commands.add_parser(name, help=text, description=text)
        entry.set_defaults(run=run)
        return entry

    def timeout(entry):
        entry.add_argument("--timeout", type=float, default=10, metavar="SECONDS", help="how long to look for it (default 10)")

    command("list", command_list, "the emulators on this machine")

    entry = command("start", command_start, "start an emulator, wait for the boot and unlock it")
    entry.add_argument("--avd", help="which one (default: android.emulator.avd)")
    entry.add_argument("--discard", action="store_true", help="forget everything done in this session when it stops")
    entry.add_argument("--window", action="store_true", help="show the emulator's window, to operate it by hand")

    command("stop", command_stop, "shut the running emulator down")
    command("status", command_status, "device, app, screen in front and settings")
    command("unlock", command_unlock, "wake the screen and unlock it")

    entry = command("install", command_install, "install the newest Debug .apk")
    entry.add_argument("apk", nargs="?", help="another .apk")
    entry.add_argument("--fresh", action="store_true", help="remove the installed copy and its data first")
    entry.add_argument("--grant", action="store_true", help="grant its permissions, so no dialog asks for them")

    entry = command("certificate", command_certificate, "bring a certificate authority in, for a server of your own")
    entry.add_argument("file", help="its public certificate (.crt)")

    entry = command("open", command_open, "start the app and wait until it is in front")
    entry.add_argument("--timeout", type=float, default=20, metavar="SECONDS", help="(default 20)")
    command("close", command_close, "stop the app")

    command("screen", command_screen, "the texts and controls on screen")

    entry = command("tap", command_tap, "tap an element by its text, or a position")
    entry.add_argument("text", nargs="?")
    entry.add_argument("--at", type=position, metavar="X,Y")
    entry.add_argument("--long", action="store_true", help="press and hold")
    timeout(entry)

    entry = command("type", command_type, "type into the field that has the focus")
    entry.add_argument("text", nargs="?")
    entry.add_argument("--into", metavar="TEXT", help="tap this element first")
    entry.add_argument("--clear", action="store_true", help="empty the field first")
    entry.add_argument("--file", help="type this file's content without printing it")
    timeout(entry)

    entry = command("key", command_key, "press a key")
    entry.add_argument("name", help=f"{', '.join(KEYS)}, or a key code")

    entry = command("swipe", command_swipe, "swipe across the middle of the screen")
    entry.add_argument("direction", choices=SWIPES)

    command("hide-keyboard", command_hide_keyboard, "close the on-screen keyboard if it is open")

    entry = command("wait", command_wait, "wait for a text")
    entry.add_argument("text")
    entry.add_argument("--gone", action="store_true", help="wait until it is no longer there")
    timeout(entry)

    entry = command("shot", command_shot, "take a screenshot")
    entry.add_argument("name")
    entry.add_argument("--out", metavar="DIR", help="(default: emulator-shots in the temporary directory)")
    entry.add_argument("--full", action="store_true", help="all pixels instead of half the size")

    entry = command("sheet", command_sheet, "put screenshots side by side")
    entry.add_argument("target")
    entry.add_argument("shots", nargs="+")

    entry = command("set", command_set, "change a setting of the emulator")
    entry.add_argument("setting", choices=SETTINGS)
    entry.add_argument("value")

    entry = command("do", command_do, "several steps in one call")
    entry.add_argument("steps", nargs="+", metavar="STEP")

    return parser


def main():
    arguments = build_parser().parse_args()

    try:
        arguments.run(arguments)
    except StepFailed as error:
        sys.stderr.write(f"failed: {error}\n")
        return 1

    return 0


if __name__ == "__main__":
    # Progress is worth reading as it happens, also through a pipe.
    sys.stdout.reconfigure(line_buffering=True)
    sys.exit(main())
