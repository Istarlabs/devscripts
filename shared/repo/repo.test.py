# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks for repo.py's merge of translation records and its gh lines: python3 shared/repo/repo.test.py"""
import contextlib
import importlib.util
import io
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "lib")]
spec = importlib.util.spec_from_file_location("repo", HERE / "repo.py")
repo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(repo)

# Two branches each add keys to the same area: both survive, and a key one side dropped stays dropped.
base = {"Patient": {"A": "1", "Gone": "x"}, "Shared": {"S": "1"}}
ours = {"Patient": {"A": "1", "Ours": "2"}, "Shared": {"S": "1"}}
theirs = {"Patient": {"A": "1", "Gone": "x", "Theirs": "3"}, "Shared": {"S": "1"}, "New": {"N": "4"}}

merged = repo.merge_by_key(base, ours, theirs)
assert merged == {"Patient": {"A": "1", "Theirs": "3", "Ours": "2"}, "Shared": {"S": "1"}, "New": {"N": "4"}}, merged
assert repo.count_leaves(merged) - repo.count_leaves(theirs) == 0, merged

# Flat files, as PatientResources.json is at its top level, still merge the way they did.
assert repo.merge_by_key({"A": 1}, {"A": 1, "B": 2}, {"A": 1, "C": 3}) == {"A": 1, "C": 3, "B": 2}

# What reaches gh, without gh: the options of each command, and a body only when one was given.
sent = []
answer = subprocess.CompletedProcess([], 0, "", "")
repo.forge = lambda: None
repo.execute = lambda command, text=None, capture=True: sent.append((command[1:], text)) or answer


def gh_lines(*arguments):
    sent.clear()
    sys.argv = ["repo.py", *arguments]

    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
        try:
            repo.main()
        except SystemExit as stop:
            return stop.code, errors.getvalue()

    return list(sent)


PICTURE = f"{HERE / 'repo.py'}#Issue #2, before"
assert gh_lines("comment", "1", "-m", "x", "--attach", PICTURE) == [
    (["issue", "comment", "1", "--attach", PICTURE, "--body-file", "-"], "x")]
assert gh_lines("comment", "1", "--attach", PICTURE) == [(["issue", "comment", "1", "--attach", PICTURE], None)]
assert gh_lines("comment", "1")[0] == 1
assert gh_lines("comment", "1", "--attach", "no-such.png")[0] == 1 and not sent
assert gh_lines("issue-edit", "1", "--parent", "none", "--blocked-by", "2", "3") == [
    (["issue", "edit", "1", "--remove-parent", "--add-blocked-by", "2,3"], None)]
assert gh_lines("close", "1", "--duplicate-of", "2") == [(["issue", "close", "1", "--duplicate-of", "2"], None)]
assert gh_lines("pr-edit", "1", "--ready") == [(["pr", "ready", "1"], None)]

# The issue exists although a picture failed: its address is shown, or the next try makes a second one.
answer = subprocess.CompletedProcess([], 1, "https://example.org/issues/7\n", "upload failed\n")
assert gh_lines("issue-create", "--title", "t", "-m", "x") == (1, "https://example.org/issues/7\nupload failed\n")

assert repo.related_issues(None) == "" == repo.related_issues({"nodes": []})
print("repo.test.py: ok")
