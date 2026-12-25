# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""What `dotnet.py android` and `logs.py --android` share: where adb is, which device, and which app.

Not a script of its own, like project.py. All of it comes from the `[android]` block of
Scripts/project.toml, and the machine-bound parts can be overridden by an environment variable:

    [android]
    project = "Some.App"                  the MAUI project (folder or .csproj), required
    # application_id = "org.some.app"     default: ApplicationId in that .csproj
    # adb = "~/Android/Sdk/platform-tools/adb"      default: PATH, then the SDK in dotnet.build_properties
    # device = "192.168.1.50:37123"     adb over WLAN; {PREFIX}_ANDROID_DEVICE overrides

    [android.release]                     `android release`: the APK built in a container, reproducibly
    containerfile = "deploy/android/Containerfile"
    script = "deploy/android/build.py"    runs inside it: --out DIR, optional --keystore/--alias/--*-password-file
    # image = "org.some.app-build"        default: {application_id}-build
    # nuget_volume = "org.some.app-nuget" default: {application_id}-nuget

    [android.signing]                     applied to --release only; the passwords stay in files
    keystore = "~/.config/some-signing/some.keystore"
    alias = "some"
    store_password_file = "~/.config/some-signing/password"
    key_password_file = "~/.config/some-signing/key-password"

A signing block is optional: a .csproj that signs by itself (conditions on a keystore that exists) keeps
doing so. {PREFIX}_ANDROID_ADB and {PREFIX}_ANDROID_KEYSTORE override the two paths.

    [android.publish.kurolab]             where `publish` sends the release, one table per target; a Godot
    type = "fdroid"                       project needs only these tables of the block
    repository = "tower:lab/fdroid-repo"

    [android.publish.play]                Google Play: not built yet, refused with a message
    type = "play"

    [android.emulator]                    what emulator.py starts (see there)
    avd = "Test"
    # sdk = "~/Android/Sdk"               default: the SDK the build uses

`publish` is what `dotnet.py android publish` and `godot.py publish` share; without names it serves every
target. An fdroid target gets the APK as <path>/incoming/{id}_{versionCode}.apk on that host and runs <path>/publish.sh there
(ops/fdroid-repo/publish.sh of this checkout), which indexes it and signs the index with the repository key,
so that key never leaves the server.
"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from project import project


def fail(message):
    sys.stderr.write(f"refused: {message}\n")
    sys.exit(2)


def expand(value):
    return os.path.expanduser(str(value))


def app_project():
    """The MAUI project's .csproj."""
    entry = project.require_path("android.project")

    if entry.is_file():
        return entry

    found = sorted(entry.glob("*.csproj"))

    if not found:
        fail(f"android.project {entry} holds no .csproj")

    return found[0]


def application_id():
    configured = project.get("android.application_id")

    if configured:
        return configured

    match = re.search(r"<ApplicationId>([^<]+)</ApplicationId>", app_project().read_text(encoding="utf-8-sig"))

    if not match:
        fail(f"no ApplicationId in {app_project()} - set android.application_id")

    return match.group(1).strip()


def adb_path():
    configured = project.env("ANDROID_ADB", project.get("android.adb"))

    if configured:
        return expand(configured)

    found = shutil.which("adb")

    if found:
        return found

    # The SDK the build already uses (dotnet.build_properties) has adb under platform-tools.
    sdk = (project.get("dotnet.build_properties") or {}).get("AndroidSdkDirectory")
    candidate = Path(expand(sdk)) / "platform-tools" / "adb" if sdk else None

    if candidate and candidate.is_file():
        return str(candidate)

    fail("adb not found: put it on PATH or set android.adb "
         f"(or {project.env_name('ANDROID_ADB')})")


def device():
    return project.env("ANDROID_DEVICE", project.get("android.device"))


def adb(*arguments, check=True):
    """Run adb against the configured device - connecting it first, when it is a WLAN address."""
    target = device()
    command = [adb_path(), *(["-s", target] if target else []), *arguments]
    completed = subprocess.run(command, capture_output=True, text=True, errors="replace")

    if check and completed.returncode != 0:
        fail(f"{' '.join(command)}\n{(completed.stderr or completed.stdout).strip()}")

    return completed


def connect():
    """`adb connect` for a configured WLAN device; a USB one (or none configured) needs nothing."""
    target = device()

    if target and ":" in target:
        result = subprocess.run([adb_path(), "connect", target], capture_output=True, text=True, errors="replace")
        output = (result.stdout + result.stderr).strip()

        if "connected to" not in output:
            fail(f"adb connect {target}: {output}\n"
                 "         Wireless debugging on, and the port current? It changes each time it is switched on.")


def require_device():
    """The attached device's serial, or a refusal. Connects a WLAN device first."""
    connect()
    lines = adb("devices").stdout.splitlines()[1:]
    online = [line.split()[0] for line in lines if line.strip().endswith("device")]

    if not online:
        fail("no Android device attached - " + (f"{device()} did not answer" if device() else
             "USB debugging on, or android.device set for WLAN"))

    if len(online) > 1 and not device():
        fail(f"{len(online)} devices attached ({', '.join(online)}): set android.device "
             f"or {project.env_name('ANDROID_DEVICE')}")

    return online[0]


def signing_properties():
    """MSBuild properties for a signed Release build, from [android.signing]; none when it is absent."""
    keystore = project.env("ANDROID_KEYSTORE", project.get("android.signing.keystore"))

    if not keystore:
        return []

    keystore = expand(keystore)

    if not os.path.isfile(keystore):
        fail(f"keystore {keystore} does not exist")

    properties = {
        "AndroidKeyStore": "true",
        "AndroidSigningKeyStore": keystore,
        "AndroidSigningKeyAlias": project.require("android.signing.alias"),
        "AndroidSigningStorePass": "file:" + expand(project.require("android.signing.store_password_file")),
        "AndroidSigningKeyPass": "file:" + expand(project.require("android.signing.key_password_file")),
    }

    return [f"-p:{key}={value}" for key, value in properties.items()]


def release_settings():
    """[android.release]: the Containerfile of the toolchain and the script that builds inside it."""
    return {
        "containerfile": project.require("android.release.containerfile"),
        "script": project.require("android.release.script"),
        "image": project.get("android.release.image") or f"{application_id()}-build",
        "nuget_volume": project.get("android.release.nuget_volume") or f"{application_id()}-nuget",
    }


def signing_files():
    """The signing files of [android.signing] by the name the container sees them under, plus the alias."""
    files = {
        "keystore": expand(project.env("ANDROID_KEYSTORE", project.require("android.signing.keystore"))),
        "store-password": expand(project.require("android.signing.store_password_file")),
        "key-password": expand(project.require("android.signing.key_password_file")),
    }

    for path in files.values():
        if not os.path.isfile(path):
            fail(f"signing file {path} does not exist")

    return {"files": files, "alias": project.require("android.signing.alias")}


def signer(apk):
    """The owner line of the APK's signing certificate, as keytool prints it; empty when it cannot tell."""
    completed = subprocess.run(["keytool", "-printcert", "-jarfile", str(apk)], capture_output=True, text=True,
                               errors="replace", env={**os.environ, "LC_ALL": "C", "JAVA_TOOL_OPTIONS": ""})

    return next((line.split(":", 1)[1].strip() for line in completed.stdout.splitlines()
                 if line.startswith("Owner:")), "")


def sdk_path():
    """The Android SDK the build uses."""
    return expand(project.get("android.sdk") or (project.get("dotnet.build_properties") or {}).get("AndroidSdkDirectory")
                  or os.environ.get("ANDROID_HOME") or "~/Android/Sdk")


def aapt2_path():
    """aapt2 of the newest build-tools in the SDK the build uses."""
    found = list(Path(sdk_path()).glob("build-tools/*/aapt2"))

    if not found:
        fail(f"no build-tools/*/aapt2 in {sdk_path()} - needed to read the APK's versionCode")

    return str(max(found, key=lambda path: [int(number) for number in re.findall(r"\d+", path.parent.name)]))


def published_name(badging):
    """`{application id}_{versionCode}.apk` from `aapt2 dump badging`, F-Droid's own naming; None if unreadable.

    fdroidserver remembers the "added" date by file name, and a fixed name overwrites the previous version.
    """
    match = re.search(r"^package: name='([\w.]+)' versionCode='(\d+)'", badging, re.MULTILINE)

    return f"{match.group(1)}_{match.group(2)}.apk" if match else None


def publish_targets(names=()):
    """The [android.publish.*] tables, all of them or the named ones, as (name, table) pairs."""
    targets = project.get("android.publish") or {}

    if not targets:
        fail("no publish target - add an [android.publish.NAME] table to project.toml")

    unknown = [name for name in names if name not in targets]

    if unknown:
        fail(f"no publish target {', '.join(unknown)}; known: {', '.join(targets)}")

    return [(name, targets[name]) for name in (names or targets)]


def publish(apk, names=(), dry_run=False):
    """Send a signed release APK to the publish targets: all of them, or the named ones."""
    apk = Path(apk)

    if not apk.is_file():
        fail(f"{apk} does not exist - build the release APK first")

    # A phone installs an update only over the same signature: one debug-signed APK out there and the
    # release that follows cannot replace it without uninstalling the app and its data.
    owner = signer(apk)

    if not owner or "CN=Android Debug" in owner:
        fail(f"{apk.name} is {'debug-signed' if owner else 'not signed'} - publish a release build")

    for name, target in publish_targets(names):
        kind = target.get("type")

        if kind == "fdroid":
            publish_to_fdroid(apk, name, target, owner, dry_run)
        elif kind == "play":
            fail(f"target {name}: Google Play uploads are not built yet")
        else:
            fail(f"target {name}: type must be \"fdroid\" or \"play\", not {kind!r}")


def publish_to_fdroid(apk, name, target, owner, dry_run):
    repository = target.get("repository")

    if not repository or ":" not in repository:
        fail(f"target {name}: repository = \"host:path\" is missing")

    host, _, directory = repository.partition(":")
    badging = subprocess.run([aapt2_path(), "dump", "badging", str(apk)], capture_output=True, text=True,
                             errors="replace")
    file_name = published_name(badging.stdout)

    if not file_name:
        fail(f"cannot read the versionCode of {apk.name}: {badging.stderr.strip() or 'no package line'}")

    if dry_run:
        print(f"{name}: would copy {apk.name} ({owner}) to {host}:{directory}/incoming/{file_name} "
              f"and run {directory}/publish.sh there")

        return

    for command in (["scp", "-q", str(apk), f"{host}:{directory}/incoming/{file_name}"],
                    ["ssh", host, f"{directory}/publish.sh"]):
        if subprocess.run(command).returncode != 0:
            fail(f"target {name}: {' '.join(command)} failed")

    print(f"{name}: published {file_name} to {repository}")


def emulator_sdk_path():
    """The SDK that holds the emulator and its AVD images; it need not be the one the app is built with."""
    configured = project.get("android.emulator.sdk")

    return expand(configured) if configured else sdk_path()


def emulator_apk():
    """The .apk `emulator.py install` takes: the newest Debug one, or for CMake that of `cpp.py android build --emulator`."""
    if not project.get("cpp"):
        return newest_apk("Debug")

    folder = Path(project.root) / project.get("cpp.build_dir", "build") / "android-emulator"
    found = list(folder.glob("*_build_apk/*.apk"))

    return max(found, key=lambda path: path.stat().st_mtime) if found else None


def newest_apk(configuration, signed=True):
    """The most recently built .apk of this configuration, or None."""
    output = app_project().parent / "bin" / configuration
    found = [path for path in output.rglob("*.apk") if not signed or path.name.endswith("-Signed.apk")]
    found = found or list(output.rglob("*.apk"))

    return max(found, key=lambda path: path.stat().st_mtime) if found else None
