# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks for repo.py's merge of translation records: python3 shared/repo/repo.test.py"""
import importlib.util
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
print("repo.test.py: ok")
