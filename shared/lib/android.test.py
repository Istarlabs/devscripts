#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks for android.py: python3 android.test.py"""

import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("android", Path(__file__).with_name("android.py"))
android = importlib.util.module_from_spec(spec)
spec.loader.exec_module(android)

BADGING = "package: name='org.some.app' versionCode='10100002' versionName='1.1.2-beta' compileSdkVersion='36'\n"

assert android.published_name(BADGING + "minSdkVersion:'26'\n") == "org.some.app_10100002.apk"
assert android.published_name("") is None
assert android.published_name("package: name='org.some.app' versionCode='' versionName=''\n") is None

print("ok")
