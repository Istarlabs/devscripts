#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Which projects are behind this checkout, since when, and the update for one of them or all.

Not per-project: called by its path.

    python3 ~/dev/tools/devscripts/sync.py                        every project: current, or behind since when
    python3 ~/dev/tools/devscripts/sync.py status NAME [NAME]     file by file; a folder name or a path (`.`)
    python3 ~/dev/tools/devscripts/sync.py update NAME [NAME]     write what is behind into the working tree
    python3 ~/dev/tools/devscripts/sync.py update --all
    python3 ~/dev/tools/devscripts/sync.py update --all --push    and commit and push it, straight to the main branch

What counts is what `install.py` would write: the shims, the skills, the hooks in settings.json, the imports of a
CLAUDE.md that has some already, and the .devscripts submodule. A project gets what it takes part in and no more:
one with our hooks everything, one with only shared skills the skills, any other the scripts. No project gets its
first CLAUDE.md here (`install.py --claude` does that), and a file the project's .gitignore names is left out.

"Since" is the day the version a project has was replaced here; for something missing, the day it was shared or the
project joined. A text from before the history of this checkout counts from its first day. "edited here" is a text no
version ever had: a generated file is replaced by an update, a reference is kept, as install.py does it.

An update leaves a project alone when a file it would write has uncommitted changes. --push also wants the main
branch, level with origin and nothing staged, and this checkout clean and level with its own origin. It commits
only what it wrote.

`~/.config/devscripts/sync.toml` (`SYNC_CONFIG` points elsewhere), every key optional:

    roots = ["~/dev/projects"]        # searched for Scripts/project.toml; default ~/dev
    skip = ["retired-project"]        # folder names --all and the overview leave out

`status` exits with 1 when something is behind, `update` when a project was skipped or failed.
"""
import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

SHARED = Path(__file__).resolve().parent
CONFIG = Path(os.environ.get("SYNC_CONFIG", "~/.config/devscripts/sync.toml")).expanduser()
SUBMODULE = ".devscripts"

# What install.py reads or writes in a project, besides Scripts/.
CLAUDE_FILES = (".claude/skills", ".claude/skill-extras", ".claude/settings.json", ".claude/skill-map",
                ".claude/CLAUDE.md", "CLAUDE.md", "CMakeLists.txt")
RECORD = ".claude/skills/.installed.json"

# What a project runs from its submodule: a change to a skill or the README does not make the pin old.
RUN_FROM_SUBMODULE = ("shared", "hooks", "script_args.py")

NOT_SEARCHED = {"node_modules", "bin", "obj", "target", "build"}

MESSAGE = """chore(devscripts): take over the current shared files

Written by devscripts' sync.py, no change of this project's own."""


@dataclass
class Drift:
    path: str
    note: str
    since: str | None = None


@dataclass
class State:
    root: Path
    writes: dict = field(default_factory=dict)      # path -> (content, executable)
    drifts: list = field(default_factory=list)
    kept: list = field(default_factory=list)
    error: str | None = None

    @property
    def since(self):
        return min((drift.since for drift in self.drifts if drift.since), default=None)


def git(root, *arguments):
    return subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, text=True, errors="replace").stdout


def find_projects(roots, skip=()):
    """Folders with a Scripts/project.toml. A repository without one is not searched further, nor is a project."""
    found = {}

    for root in roots:
        for folder, names, _ in os.walk(Path(root).expanduser()):
            path = Path(folder)

            if (path / "Scripts" / "project.toml").is_file():
                names.clear()

                if path.resolve() != SHARED and path.name not in skip:
                    found[path.resolve()] = None
            elif (path / ".git").exists():
                names.clear()
            else:
                names[:] = [name for name in names if name not in NOT_SEARCHED and not name.startswith(".")]

    return sorted(found)


def pick(names, projects):
    """The projects named on the command line, by path or by folder name."""
    picked = []

    for name in names:
        path = Path(name).expanduser().resolve()
        matches = [path] if (path / "Scripts" / "project.toml").is_file() else [one for one in projects if one.name == name]

        if len(matches) != 1:
            sys.exit(f"refused: {name} is " + (f"ambiguous: {', '.join(map(str, matches))}" if matches
                                               else "no project with a Scripts/project.toml"))

        picked += matches

    return picked


def installer_option(root):
    """What the project takes from install.py: all Claude Code reads, the skills, or the scripts alone."""
    if any("devscripts" in command for command in hook_commands(read(root / ".claude" / "settings.json"))):
        return ["--claude"]

    skills = (path.parent.name for path in root.glob(".claude/skills/*/SKILL.md"))

    return ["--skills"] if any((SHARED / "skills" / name).is_dir() for name in skills) else []


def read(path):
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""


def hook_commands(settings):
    """The command of every PreToolUse hook in the text of a settings.json."""
    groups = json.loads(settings or "{}").get("hooks", {}).get("PreToolUse", [])

    return [hook.get("command", "") for group in groups for hook in group.get("hooks", [])]


def snapshot(root):
    return {path.relative_to(root).as_posix(): (path.read_bytes(), os.access(path, os.X_OK))
            for path in root.rglob("*") if path.is_file()}


def inspect(root):
    """Run install.py on a copy and compare, so that the overview and the update cannot disagree."""
    state = State(root)

    with tempfile.TemporaryDirectory(prefix="devscripts-sync-") as folder:
        copy = Path(folder) / root.name
        (copy / "Scripts").mkdir(parents=True)

        for path in (root / "Scripts").iterdir():
            if path.is_file() and path.suffix in (".py", ".toml"):
                shutil.copy2(path, copy / "Scripts")

        for name in CLAUDE_FILES:
            if (root / name).is_dir():
                shutil.copytree(root / name, copy / name)
            elif (root / name).is_file():
                (copy / name).parent.mkdir(exist_ok=True)
                shutil.copy2(root / name, copy / name)

        try:
            before = snapshot(copy)
            installer = subprocess.run([sys.executable, str(SHARED / "install.py"), str(copy), *installer_option(root)],
                                       capture_output=True, text=True)
            after = snapshot(copy)
        except ValueError as error:
            state.error = f".claude/settings.json is not valid JSON: {error}"
            return state

    if installer.returncode:
        state.error = installer.stderr.strip().splitlines()[-1]
        return state

    changed = {name: new for name, new in after.items() if new != before.get(name)}

    if ".claude/CLAUDE.md" not in before:
        changed.pop(".claude/CLAUDE.md", None)

    ignored = git(root, "check-ignore", "--no-index", *changed).splitlines() if changed else []
    state.writes = {name: new for name, new in changed.items() if name not in ignored}
    state.drifts = [describe(root, name, new[0].decode("utf-8", "replace")) for name, new in sorted(state.writes.items())
                    if name != RECORD or len(state.writes) == 1]
    state.kept = [line.split()[1] for line in installer.stdout.splitlines()
                  if line.startswith("kept") and "changed in the project" in line]

    return add_submodule(state)


def add_submodule(state):
    entry = git(state.root, "ls-files", "-s", "--", SUBMODULE).split()

    if not entry or entry[0] != "160000":
        return state

    if not git(SHARED, "cat-file", "-t", entry[1]):
        state.drifts.append(Drift(SUBMODULE, "pinned to a commit this checkout does not know"))
        return state

    days = git(SHARED, "log", "--first-parent", "--format=%cs", f"{entry[1]}..origin/HEAD", "--", *RUN_FROM_SUBMODULE).split()

    if days:
        state.drifts.append(Drift(SUBMODULE, f"{len(days)} change(s) behind", days[-1]))

    return state


def describe(root, name, new):
    """Why a file differs from what install.py would write, and since which day."""
    parts = Path(name).parts
    text = read(root / name)

    if text == new and name != RECORD:
        return Drift(name, "not executable")

    if parts[0] == "Scripts":
        if not (root / name).is_file():
            return missing(root, name, f"shared/*/{parts[-1]}")

        text = "".join(line for line in text.splitlines(True) if not line.startswith("# SPDX-")).replace("python3\n\n", "python3\n", 1)

        # Nobody edits a shim, so one that no version matches is from before the history.
        return dated(root, name, installer_constants("SHIM"), lambda shim: text == filled(shim, parts[-1]), generated=True)

    if parts[:2] == (".claude", "skills") and name != RECORD:
        source = "/".join(parts[1:])

        if not (root / name).is_file():
            return missing(root, name, source)

        if parts[-1] != "SKILL.md":
            return dated(root, name, versions(source), lambda old: text == old)

        return dated(root, name, versions(source), lambda old: text.rstrip("\n") == old.rstrip("\n")
                     or text.startswith(old.rstrip("\n") + "\n\n---\n\n"))

    if parts[-1] == "settings.json":
        return describe_hooks(root, name, hook_commands(text), hook_commands(new))

    if parts[-1] == "CLAUDE.md":
        blocks = [block for block in re.findall(r"^@\S*/(claude/[\w-]+\.md)$", new, re.M) if block not in text]

        return missing(root, name, *blocks, note=f"missing import(s): {', '.join(Path(block).stem for block in blocks)}")

    return Drift(name, "out of step" if text else "missing")


def describe_hooks(root, name, old, new):
    added = [match[1] for command in new if command not in old and (match := re.search(r"/hooks/([\w-]+\.sh)", command))]

    if any(f"/hooks/{hook}" in command for hook in added for command in old):
        return dated(root, name, installer_constants("HOOK_COMMAND"),
                     lambda command: any(filled(command, hook) in old for hook in added), generated=True)

    return missing(root, name, *(f"hooks/{hook}" for hook in added),
                   note=f"missing hook(s): {', '.join(Path(hook).stem for hook in added)}")


def filled(template, name):
    """What install.py makes of a template; str.format would trip over an older one with other fields."""
    return template.replace("{name}", name).replace("{{", "{").replace("}}", "}")


def missing(root, name, *sources, note="missing"):
    shared = min(filter(None, map(first_day, sources)), default=None)
    joined = (git(root, "log", "--format=%cs", "--", "Scripts/project.toml").split() or [""])[-1]

    return Drift(name, note, max(shared, joined) if shared else None)


def dated(root, name, history, matches, generated=False):
    """The day the version that matches was replaced. Matching the newest one, only the project's own half is new."""
    replaced = None

    for day, text in history:
        if text is None:
            continue

        if matches(text):
            return Drift(name, "outdated" if replaced else "not taken over yet", replaced)

        replaced = day

    changing = git(root, "status", "--porcelain", "--", name)
    written = "" if changing else git(root, "log", "-1", "--format=%cs", "--", name).strip()

    if generated or (written and replaced and written < replaced):
        return Drift(name, "outdated, older than the history here", replaced)

    return Drift(name, "edited here")


@lru_cache(maxsize=None)
def versions(source):
    """Every state of a file of this checkout as (day, text), newest first; a merged change counts from its merge."""
    lines = git(SHARED, "log", "--first-parent", "--format=%H %cs", "--", source).splitlines()

    return [(day, git(SHARED, "show", f"{commit}:{source}")) for commit, day in map(str.split, lines)]


@lru_cache(maxsize=None)
def installer_constants(name):
    """The versions of one string constant of install.py, None where it did not exist."""
    def value(text):
        try:
            return next((ast.literal_eval(node.value) for node in ast.parse(text).body
                         if isinstance(node, ast.Assign) and node.targets[0].id == name), None)
        except (SyntaxError, ValueError, AttributeError):
            return None

    return [(day, value(text)) for day, text in versions("install.py")]


@lru_cache(maxsize=None)
def first_day(pathspec):
    return (git(SHARED, "log", "--first-parent", "--format=%cs", "--", pathspec).split() or [None])[-1]


def age(since):
    days = (date.today() - date.fromisoformat(since)).days

    return "today" if days < 1 else f"{days} day{'s' if days > 1 else ''}"


def summary(state):
    """The short names of what is behind: skills by name, scripts counted."""
    scripts = sum(drift.path.startswith("Scripts/") for drift in state.drifts)
    names = {SUBMODULE: "submodule", ".claude/settings.json": "hooks"}
    parts = [f"{scripts} script{'s' if scripts > 1 else ''}"] if scripts else []
    parts += [names.get(drift.path) or (Path(drift.path).parts[2] if drift.path.startswith(".claude/skills/") else Path(drift.path).name)
              for drift in state.drifts if not drift.path.startswith("Scripts/")]

    return ", ".join(dict.fromkeys(parts))


def print_overview(states):
    behind = sorted((state for state in states if state.drifts and not state.error), key=lambda state: state.since or "9999")
    width = max((len(state.root.name) for state in behind), default=0)

    for state in behind:
        print(f"  {state.since or '-':10}  {age(state.since) if state.since else '-':>8}  {state.root.name:{width}}  {summary(state)}")

    current = [state.root.name for state in states if not state.drifts and not state.error]
    print(f"\n{len(behind)} behind, {len(current)} current" + (f": {', '.join(current)}" if current else ""))

    for state in states:
        if state.kept:
            print(f"{state.root.name}: edited here and kept: {', '.join(state.kept)}")


def print_details(state):
    print(f"{state.root}: " + (f"behind since {state.since} ({age(state.since)})" if state.since
                               else "behind" if state.drifts else "current"))

    for drift in state.drifts:
        print(f"  {drift.since or '-':10}  {drift.path}  {drift.note}")

    for path in state.kept:
        print(f"  {'-':10}  {path}  edited here, an update keeps it")


def checkout_problem():
    """Print which state the projects are compared with; returns why that is not what others would get, or None."""
    subprocess.run(["git", "-C", str(SHARED), "fetch", "--quiet", "origin"], capture_output=True)
    ahead, behind = (git(SHARED, "rev-list", "--left-right", "--count", "HEAD...origin/HEAD").split() or ["?", "?"])
    notes = [note for note, applies in ((f"{behind} commit(s) behind origin", behind != "0"),
                                        (f"{ahead} commit(s) not on origin's main branch", ahead != "0"),
                                        ("uncommitted changes", git(SHARED, "status", "--porcelain").strip())) if applies]
    print(f"devscripts {git(SHARED, 'log', '-1', '--format=%h of %cs').strip()}" + (f" - {', '.join(notes)}" if notes else "") + "\n")

    return ", ".join(notes) or None


def not_pushable(root):
    """Why a commit straight to the main branch would take more along than this update, or None."""
    if not (root / ".git").exists():
        return "not a git repository"

    git(root, "fetch", "--quiet", "origin")
    branch = git(root, "branch", "--show-current").strip()
    main = git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").strip().removeprefix("origin/")

    if branch != main and (main or branch not in ("master", "main")):
        return f"on {branch or 'no branch'}, not on the main branch"

    if git(root, "rev-list", "--left-right", "--count", f"origin/{branch}...HEAD").split() != ["0", "0"]:
        return "not level with origin"

    if git(root, "diff", "--cached", "--name-only"):
        return "something is staged already"

    return None


def update(state, push):
    """Write what is behind, and with `push` commit and push it. Returns (done, what happened)."""
    root = state.root

    if state.error:
        return False, state.error

    if not state.drifts:
        return True, "current"

    raise_submodule = any(drift.path == SUBMODULE for drift in state.drifts)
    paths = [*state.writes, *([SUBMODULE] if raise_submodule else [])]
    dirty = git(root, "status", "--porcelain", "--", *paths).splitlines()

    if dirty:
        return False, f"skipped, uncommitted changes in {', '.join(line[3:] for line in dirty)}"

    problem = not_pushable(root) if push else None

    if problem:
        return False, f"skipped, {problem}"

    for name, (content, executable) in state.writes.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

        if executable:
            target.chmod(target.stat().st_mode | 0o111)

    steps = [["devscripts"]] if raise_submodule else []

    if push:
        steps += [["commit", "--allow-master", "-m", MESSAGE, "--path", *paths], ["push", "--allow-master"]]

    for step in steps:
        result = subprocess.run([sys.executable, str(root / "Scripts" / "repo.py"), *step], cwd=root, capture_output=True, text=True,
                                env={**os.environ, "DEVSCRIPTS": str(SHARED)})

        if result.returncode:
            return False, f"files written, but `repo.py {step[0]}` failed: {(result.stderr or result.stdout).strip()[-300:]}"

    replaced = [drift.path for drift in state.drifts if drift.note == "edited here"]
    note = f"; replaced a text edited here: {', '.join(replaced)}" if replaced else ""

    return True, (f"pushed {git(root, 'log', '-1', '--format=%h').strip()}" if push else "updated") + f", {summary(state)}{note}"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command")
    status = commands.add_parser("status", help="Which projects are behind, and since when")
    status.add_argument("projects", nargs="*", metavar="NAME", help="Folder names or paths; without any, the overview")
    updating = commands.add_parser("update", help="Write what is behind")
    updating.add_argument("projects", nargs="*", metavar="NAME", help="Folder names or paths")
    updating.add_argument("--all", action="store_true", help="Every project the overview shows")
    updating.add_argument("--push", action="store_true", help="Commit and push it, straight to the main branch")
    arguments = parser.parse_args()

    names = getattr(arguments, "projects", [])

    if arguments.command == "update" and bool(names) == arguments.all:
        updating.error("name the projects, or say --all")

    config = tomllib.loads(read(CONFIG))
    roots = config.get("roots", ["~/dev"])
    projects = pick(names, find_projects(roots)) if names else find_projects(roots, config.get("skip", []))
    problem = checkout_problem()

    if arguments.command == "update" and arguments.push and problem:
        sys.exit(f"refused: --push would spread a state of this checkout nobody else has ({problem})")

    with ThreadPoolExecutor(8) as pool:
        states = list(pool.map(inspect, projects))

        if arguments.command == "update":
            results = list(pool.map(lambda state: update(state, arguments.push), states))

            for state, (done, text) in zip(states, results):
                print(f"  {'ok' if done else 'NO':3} {state.root.name}: {text}")

            return 0 if all(done for done, _ in results) else 1

    if names:
        for state in states:
            if not state.error:
                print_details(state)
    else:
        print_overview(states)

    for state in states:
        if state.error:
            print(f"{state.root.name}: could not be checked: {state.error}")

    return 1 if any(state.drifts or state.error for state in states) else 0


if __name__ == "__main__":
    sys.exit(main())
