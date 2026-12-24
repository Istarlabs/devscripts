#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks for the scripts that travel with a skill: python3 skills.test.py"""

import sys
from pathlib import Path

sys.dont_write_bytecode = True  # install.py copies whatever lies beside a SKILL.md
sys.path.insert(0, str(Path(__file__).resolve().parent / "skills" / "android-app"))

from check_xaml_keys import problems  # noqa: E402

COLORS = '<Color x:Key="Accent">#FF8A80</Color><Color x:Key="Card">#2A2A2A</Color>'
PAGE = '<Label TextColor="{StaticResource Accent}" Style="{StaticResource Own}" /><Style x:Key="Own" />'

assert problems({"Resources/Styles/Colors.xaml": COLORS, "Views/A.xaml": PAGE, "Views/B.xaml": PAGE}) == []
assert problems({"Resources/Styles/Colors.xaml": COLORS, "Views/A.xaml": '<Label Color="{StaticResource Page}" />'}) \
    == ["Views/A.xaml: Page is not defined"]
assert problems({"Resources/Styles/Colors.xaml": COLORS, "Resources/Styles/Styles.xaml": '<Style x:Key="Card" />'}) \
    == ["Styles: Card is defined more than once"]

print("all checks pass")
