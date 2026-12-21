#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks the pure parts of rpm.py: versions, %files, the spec. Run after touching them:

    python3 ~/dev/tools/devscripts/shared/build/rpm.test.py
"""

import datetime
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKOUT = os.path.dirname(os.path.dirname(HERE))

# Importing the module looks up its project; this checkout carries its own Scripts/project.toml.
os.environ.setdefault("DEVSCRIPTS_PROJECT", CHECKOUT)
sys.path[:0] = [CHECKOUT, *(entry.path for entry in os.scandir(os.path.dirname(HERE)) if entry.is_dir())]

spec = importlib.util.spec_from_file_location("rpm", os.path.join(HERE, "rpm.py"))
rpm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rpm)

assert rpm.read_version('[package]\nname = "x"\nversion = "0.1.0"\n', "Cargo.toml") == "0.1.0"
assert rpm.read_version('[workspace.package]\nversion = "2.0.0"\n', "Cargo.toml") == "2.0.0"
assert rpm.read_version('[package]\nversion.workspace = true\n', "Cargo.toml") is None
assert rpm.read_version("project(gputaskman-qt VERSION 0.3.1 LANGUAGES CXX)", "CMakeLists.txt") == "0.3.1"
assert rpm.read_version("project(x LANGUAGES CXX)", "CMakeLists.txt") is None
assert rpm.read_version("<PropertyGroup><Version>1.4.0</Version></PropertyGroup>", "App.csproj") == "1.4.0"

# Without Nerdbank.GitVersioning there is no GetBuildVersion target: no version, not an error text taken for one.
if shutil.which("dotnet"):
    with tempfile.TemporaryDirectory() as scratch:
        plain = Path(scratch) / "Plain.csproj"
        plain.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                         '</PropertyGroup></Project>')
        assert rpm.nbgv_version(plain) is None

# The git height of a CMake VERSION x.y: commits since the version line last changed, 0 on that commit.
with tempfile.TemporaryDirectory() as scratch:
    folder = Path(scratch)
    cmake = folder / "CMakeLists.txt"

    def commit(message):
        subprocess.run(["git", "-C", scratch, "add", "-A"], check=True)
        subprocess.run(["git", "-C", scratch, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message],
                       check=True)

    assert rpm.with_height("0.1", cmake) == "0.1.0", "no repository at all is height 0"
    subprocess.run(["git", "init", "-q", scratch], check=True)
    cmake.write_text("cmake_minimum_required(VERSION 3.20)\nproject(x VERSION 0.1 LANGUAGES CXX)\n")
    commit("start")
    assert rpm.with_height("0.1", cmake) == "0.1.0"
    cmake.write_text(cmake.read_text().replace("3.20", "3.25"))  # cmake_minimum_required's VERSION is not ours
    commit("minimum")
    (folder / "a.cpp").write_text("x")
    commit("a")
    cmake.write_text(cmake.read_text() + "add_subdirectory(src)\n")  # another line of the file is no new version
    commit("b")
    assert rpm.with_height("0.1", cmake) == "0.1.3"
    cmake.write_text(cmake.read_text().replace("VERSION 0.1", "VERSION 0.2"))
    commit("bump")
    assert rpm.with_height("0.2", cmake) == "0.2.0"
    assert rpm.with_height("0.2.5", cmake) == "0.2.5", "three numbers are left alone"
    assert rpm.with_height("1.0", folder / "Cargo.toml") == "1.0"

    # Cargo insists on three numbers: x.y.0 is its x.y, counted from the commit that last changed the version line.
    cargo = folder / "Cargo.toml"
    cargo.write_text('[workspace.package]\nversion = "0.1.0"\nedition = "2024"\n\n[workspace.dependencies]\n'
                     'libc = { version = "0.2" }\n')
    commit("cargo")
    assert rpm.with_height("0.1.0", cargo) == "0.1.0"
    cargo.write_text(cargo.read_text().replace('version = "0.2"', 'version = "0.3"'))  # a dependency's version
    commit("dependency")
    (folder / "b.rs").write_text("x")
    commit("c")
    assert rpm.with_height("0.1.0", cargo) == "0.1.2"
    assert rpm.with_height("0.1.4", cargo) == "0.1.4", "a third number of its own is left alone"
    cargo.write_text(cargo.read_text().replace('version = "0.1.0"', 'version = "0.2.0"'))
    commit("bump")
    assert rpm.with_height("0.2.0", cargo) == "0.2.0"

# The changelog: feat/fix on the first-parent line since a commit, a merged PR as its title, the last 20 without one.
with tempfile.TemporaryDirectory() as scratch:
    def git(*arguments):
        return subprocess.run(["git", "-C", scratch, "-c", "user.name=t", "-c", "user.email=t@t", *arguments],
                              check=True, capture_output=True, text=True).stdout.strip()

    def commit(message):
        git("commit", "-q", "--allow-empty", "-m", message)
        return git("rev-parse", "HEAD")

    assert rpm.changes_since(scratch, None) == [], "no repository is no changes"
    git("init", "-q", "-b", "master")
    published = commit("feat: before the last publish")
    commit("docs: left out")
    commit("fix(ui)!: a fix with a scope, breaking")
    git("switch", "-q", "-c", "feat/1-x")
    commit("feat(x): inside the branch")
    git("switch", "-q", "master")
    git("merge", "-q", "--no-ff", "feat/1-x", "-m", "Merge pull request #2 from owner/feat/1-x\n\nfeat(x): the PR title")
    commit("fix: 100% sure")

    assert rpm.changes_since(scratch, published) == [
        "fix: 100% sure", "feat(x): the PR title", "fix(ui)!: a fix with a scope, breaking"]
    every = rpm.changes_since(scratch, None)
    assert every[-1] == "feat: before the last publish", every
    assert rpm.changes_since(scratch, "0" * 40) == every, "an unknown commit falls back to the last ones"

    entry = rpm.changelog_text("1.2.3", "202612211530", "Holder", datetime.date(2026, 12, 21), ["fix: 100% sure"])
    assert entry == "* Mon Dec 21 2026 Holder - 1.2.3-202612211530\n- fix: 100%% sure", entry
    assert rpm.changelog_text("1", "1", "H", datetime.date(2026, 12, 21), []).endswith("\n- No new features or fixes.")

assert rpm.release_stamp(datetime.datetime(2026, 11, 14, 9, 5)) == "202611140905"

with tempfile.TemporaryDirectory() as scratch:
    stage = Path(scratch)
    (stage / "usr/bin").mkdir(parents=True)
    (stage / "usr/bin/app").write_text("x")
    (stage / "usr/lib/app/sub").mkdir(parents=True)
    (stage / "usr/lib/app/sub/file").write_text("x")
    (stage / "usr/share/applications").mkdir(parents=True)
    (stage / "usr/share/applications/app.desktop").write_text("x")
    (stage / "usr/bin/app-link").symlink_to("/usr/lib/app/sub/file")
    paths, directories = rpm.package_paths(stage, "app")
    # The package's own folder is owned as a whole; /usr/bin and /usr/share/applications (which merely starts
    # with the name) are not claimed.
    assert directories == ["/usr/lib/app"], directories
    assert paths == ["/usr/bin/app", "/usr/bin/app-link", "/usr/share/applications/app.desktop"], paths

    text = rpm.spec_text({"name": "app", "version": "1.0", "release": "202611140905", "summary": "An app",
                          "license": "MIT", "requires": ["dotnet-runtime-10.0"]},
                         stage, ["/usr/bin/a 100%"], ["/usr/lib/app"])
    lines = text.splitlines()
    assert "Requires: dotnet-runtime-10.0" in lines
    assert '"/usr/bin/a 100%%"' in lines  # quoted, and % escaped for the spec
    assert not any(line.startswith(("URL:", "BuildArch:", "AutoReqProv:")) for line in lines)
    bundled = rpm.spec_text({"name": "app", "version": "1.0", "release": "1", "summary": "s", "license": "MIT",
                             "auto_requires": False}, stage, [], [])
    assert "AutoReqProv: no" in bundled.splitlines()
    assert lines[lines.index("%description") + 1] == "An app"

    scripted = rpm.spec_text({"name": "app", "version": "1.0", "release": "1", "summary": "s", "license": "MIT",
                              "recommends": ["extra"], "post": "udevadm trigger || :\n",
                              "preun": "if [ $1 -eq 0 ]; then x; fi"},
                             stage, ["/usr/bin/app"], [])
    lines = scripted.splitlines()
    assert "Recommends: extra" in lines
    assert lines[lines.index("%post") + 1] == "udevadm trigger || :"
    assert lines[lines.index("%preun") + 1] == "if [ $1 -eq 0 ]; then x; fi"
    assert "%postun" not in lines
    assert lines.index("%post") < lines.index("%files")
    assert "%changelog" not in lines

    logged = rpm.spec_text({"name": "app", "version": "1.0", "release": "1", "summary": "s", "license": "MIT",
                            "changelog": "* Mon Dec 21 2026 H - 1.0-1\n- feat: x"}, stage, ["/usr/bin/app"], [])
    lines = logged.splitlines()
    assert lines[lines.index("%changelog") + 1:] == ["* Mon Dec 21 2026 H - 1.0-1", "- feat: x"], lines

# The fingerprint: the same tree and spec give the same one, whatever the release and the staging folder;
# a byte, a mode, a link target or a line of the spec changes it.
meta = {"name": "app", "version": "1.0", "release": "202611140905", "summary": "s", "license": "MIT"}
with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
    stages = [Path(first), Path(second)]
    for stage in stages:
        (stage / "usr/bin").mkdir(parents=True)
        (stage / "usr/bin/app").write_bytes(b"\x7fELF binary")
        (stage / "usr/bin/app-link").symlink_to("app")

    def mark(stage, **changes):
        return rpm.fingerprint(stage, {**meta, **changes}, ["/usr/bin/app", "/usr/bin/app-link"], [])

    base = mark(stages[0])
    assert base == mark(stages[1]), "the staging folder's name must not count"
    assert base == mark(stages[0], release="209901010000"), "the release must not count"
    assert base == mark(stages[0], changelog="* Mon Dec 21 2026 H - 1.0-1\n- docs: x"), "nor the changelog"
    assert base != mark(stages[0], version="1.1")
    assert base != mark(stages[0], post="echo x")

    (stages[1] / "usr/bin/app").write_bytes(b"\x7fELF binarY")
    assert mark(stages[1]) != base
    (stages[1] / "usr/bin/app").write_bytes(b"\x7fELF binary")
    assert mark(stages[1]) == base
    (stages[0] / "usr/bin/app").chmod(0o644)
    (stages[1] / "usr/bin/app").chmod(0o755)
    assert mark(stages[1]) != mark(stages[0])
    (stages[1] / "usr/bin/app").chmod(0o644)
    base = mark(stages[0])
    assert mark(stages[1]) == base
    (stages[1] / "usr/bin/app-link").unlink()
    (stages[1] / "usr/bin/app-link").symlink_to("other")
    assert mark(stages[1]) != base

# One package: [rpm] itself. Several: one per [rpm.packages.NAME], the shared keys of [rpm] underneath.
assert rpm.package_configs({"name": "a", "license": "MIT"}) == [{"name": "a", "license": "MIT"}]
assert rpm.package_configs({}) == []
several = rpm.package_configs({"license": "GPL", "version_file": "CMakeLists.txt",
                               "packages": {"app": {"summary": "the app"},
                                            "app-plugin": {"summary": "the plugin", "license": "MIT"}}})
assert several == [
    {"license": "GPL", "version_file": "CMakeLists.txt", "summary": "the app", "name": "app"},
    {"license": "MIT", "version_file": "CMakeLists.txt", "summary": "the plugin", "name": "app-plugin"},
], several

print("ok")
