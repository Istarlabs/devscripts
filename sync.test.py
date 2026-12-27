#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks that sync.py dates what is behind, writes only that, and pushes nothing else along.

It works on a clone of this checkout and a throwaway project, each with an origin of its own.

    python3 sync.test.py
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta

HERE = pathlib.Path(__file__).resolve().parent
FAILURES = []


def check(name, actual, expected):
    if actual == expected:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}\n       expected {expected!r}\n       got      {actual!r}")
        FAILURES.append(name)


def day(ago):
    return (date.today() - timedelta(days=ago)).isoformat()


def main():
    with tempfile.TemporaryDirectory() as folder:
        base = pathlib.Path(folder)
        checkout, project = base / "devscripts", base / "projects" / "demo"
        environment = {**os.environ, "SYNC_CONFIG": str(base / "sync.toml"), "DEVSCRIPTS": str(checkout),
                       "GIT_CONFIG_GLOBAL": str(base / "gitconfig"), "HOME": str(base)}
        (base / "gitconfig").write_text("[user]\nname = Test\nemail = test@example.invalid\n[init]\ndefaultBranch = master\n"
                                        "[safe]\ndirectory = *\n[advice]\ndetachedHead = false\n")
        (base / "sync.toml").write_text(f'roots = ["{base / "projects"}"]\nskip = ["retired"]\n')

        def git(root, *arguments, ago=0):
            dated = {**environment, "GIT_COMMITTER_DATE": f"{day(ago)}T12:00:00", "GIT_AUTHOR_DATE": f"{day(ago)}T12:00:00"}
            result = subprocess.run(["git", "-C", str(root), *arguments], capture_output=True, text=True, env=dated)
            assert result.returncode == 0, (arguments, result.stderr)

            return result.stdout.strip()

        def commit(root, message, ago=0):
            git(root, "add", "--all")
            git(root, "commit", "--quiet", "-m", message, ago=ago)
            git(root, "push", "--quiet", "origin", "HEAD")

        def sync(*arguments):
            result = subprocess.run([sys.executable, str(checkout / "sync.py"), *arguments], capture_output=True, text=True, env=environment)

            return result.returncode, result.stdout + result.stderr

        def change_skill(text, ago):
            with open(checkout / "skills" / "ux" / "SKILL.md", "a", encoding="utf-8") as handle:
                handle.write(text)

            commit(checkout, f"docs: {text.strip()}", ago)

        git(base, "clone", "--quiet", "--bare", "--shared", str(HERE), "devscripts.git")
        git(base, "clone", "--quiet", "--shared", "devscripts.git", "devscripts")

        for name in ("sync.py", "install.py"):
            shutil.copy2(HERE / name, checkout / name)

        (checkout / "marker").write_text("so that there is always something to commit\n")
        commit(checkout, "test: the state being tested", ago=30)

        git(base, "init", "--quiet", "--bare", "demo.git")
        (project / "Scripts").mkdir(parents=True)
        (project / "Scripts" / "project.toml").write_text('name = "demo"\n')
        (project / ".gitignore").write_text("Scripts/graph.py\n")
        (project / "README.md").write_text("demo\n")
        subprocess.run([sys.executable, str(checkout / "install.py"), str(project), "--claude"], check=True, capture_output=True, env=environment)
        (project / ".claude" / "CLAUDE.md").unlink()
        (project / "Scripts" / "graph.py").unlink()
        git(project, "init", "--quiet")
        git(project, "remote", "add", "origin", str(base / "demo.git"))
        commit(project, "chore: start", ago=30)
        shutil.copytree(project, project.with_name("retired"))
        (project.with_name("retired") / "Scripts" / "find.py").unlink()

        skill = project / ".claude" / "skills" / "ux" / "SKILL.md"

        print("status:")
        code, text = sync()
        check("a project just installed is current; no CLAUDE.md, no ignored file, no skipped project is asked for",
              (code, "0 behind, 1 current: demo" in text), (0, True))

        change_skill("first change\n", ago=5)
        change_skill("second change\n", ago=2)
        code, text = sync()
        check("behind since the first change it lacks, not the last", (code, f"{day(5)}    5 days  demo  ux\n" in text), (1, True))

        skill.write_text(skill.read_text() + "typed here\n")
        check("a text no version had is named", "edited here" in sync("status", "demo")[1], True)
        git(project, "checkout", "--", ".")

        git(project, "update-index", "--add", "--cacheinfo", f"160000,{git(checkout, 'rev-parse', 'HEAD~2')},.devscripts")
        check("a skill does not make the submodule old", ".devscripts" in sync("status", "demo")[1], False)
        (checkout / "hooks" / "new.sh").write_text("true\n")
        commit(checkout, "feat: a hook", ago=1)
        check("what runs from it does", f"{day(1)}  .devscripts  1 change(s) behind" in sync("status", "demo")[1], True)
        git(project, "rm", "--quiet", "--cached", ".devscripts")

        print("update:")
        check("without a name or --all it is refused", sync("update")[0], 2)
        code, text = sync("update", str(project))
        check("it writes the shared text", (code, skill.read_text()), (0, (checkout / "skills" / "ux" / "SKILL.md").read_text()))
        check("and commits nothing", git(project, "log", "--format=%s"), "chore: start")
        check("after it the project is current", sync()[0], 0)

        change_skill("third change\n", ago=0)
        before = skill.read_text()
        code, text = sync("update", "demo")
        check("a file with uncommitted changes is left alone", (code, "uncommitted changes in" in text, skill.read_text()), (1, True, before))
        commit(project, "chore: by hand")

        print("--push:")
        (project / "README.md").write_text("not finished\n")
        git(project, "checkout", "--quiet", "-b", "feature")
        code, text = sync("update", "--all", "--push")
        check("not from another branch", (code, "not on the main branch" in text, skill.read_text()), (1, True, before))
        git(project, "checkout", "--quiet", "master")

        (checkout / "marker").write_text("a draft\n")
        code, text = sync("update", "--all", "--push")
        check("not from a checkout with a draft", (code, "refused" in text, skill.read_text()), (1, True, before))
        git(checkout, "checkout", "--", "marker")

        code, text = sync("update", "--all", "--push")
        check("it goes through", (code, "ok  demo: pushed" in text), (0, True))
        check("the commit holds the skill alone", git(project, "show", "--format=", "--name-only", "HEAD"), ".claude/skills/ux/SKILL.md")
        check("it is on origin", git(base / "demo.git", "rev-parse", "master"), git(project, "rev-parse", "HEAD"))
        check("the unfinished file is still there, uncommitted", git(project, "status", "--porcelain"), "M README.md")

    print(f"\n{len(FAILURES)} failed" if FAILURES else "\nall passed")

    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
