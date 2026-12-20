# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks for logs.py's crash extraction: python3 shared/repo/logs.test.py"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "lib")]
spec = importlib.util.spec_from_file_location("logs", HERE / "logs.py")
logs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(logs)

LOG = """\
12-20 14:00:00.000   500   500 E AndroidRuntime: FATAL EXCEPTION: main
12-20 14:00:00.000   500   500 E AndroidRuntime: Process: org.old.crash, PID: 500
12-20 15:00:23.100   700   700 I Other: unrelated before
12-20 15:00:23.184   900   900 E AndroidRuntime: FATAL EXCEPTION: main
12-20 15:00:23.184   900   900 E AndroidRuntime: Process: net.example.app, PID: 900
12-20 15:00:23.184   700   700 W Other: interleaved
12-20 15:00:23.184   900   900 E AndroidRuntime: \tat Some.Frame
12-20 15:00:23.190  1900  1900 I Other: pid that only starts with 900
""".splitlines()

crash = logs.last_crash(LOG, "net.example.app")
assert [line.split(": ", 1)[1] for line in crash] == [
    "FATAL EXCEPTION: main", "Process: net.example.app, PID: 900", "\tat Some.Frame"], crash
assert logs.last_crash(LOG, "net.example.other") == []
print("logs.test.py: ok")
