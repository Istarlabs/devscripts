#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks for cmakedeps.py: python3 cmakedeps.test.py"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import cmakedeps

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    modules = root / "modules"
    modules.mkdir()
    (modules / "FindPkgConfig.cmake").touch()

    found = cmakedeps.required("""
find_package(ECM ${KF_MIN_VERSION} REQUIRED NO_MODULE)
find_package(Qt6 6.8 REQUIRED COMPONENTS Core Widgets OPTIONAL_COMPONENTS Pdf)
find_package(KF6 ${KF_MIN_VERSION} REQUIRED COMPONENTS
    I18n   # translations
)
find_package(tomlplusplus 3 REQUIRED)
# find_package(Commented REQUIRED)
find_package(Optional QUIET)
find_package(PkgConfig REQUIRED)
pkg_check_modules(UDEV REQUIRED IMPORTED_TARGET libudev>=250 gtk+-3.0 >= 3.2)
pkg_check_modules(MAYBE libmaybe)
""", modules)
    assert found == {"extra-cmake-modules", "cmake(Qt6Core)", "cmake(Qt6Widgets)", "cmake(KF6I18n)",
                     "cmake(tomlplusplus)", "pkgconfig(libudev)", "pkgconfig(gtk+-3.0)"}, found

    # Submodules count, build output and hidden directories do not.
    for folder, name in (("external/lib", "Sub"), ("build/_deps", "Built"), (".devscripts", "Hidden")):
        (root / folder).mkdir(parents=True)
        (root / folder / "CMakeLists.txt").write_text(f"find_package({name} REQUIRED)\n", encoding="utf-8")

    assert cmakedeps.project_requirements(str(root)) == {"cmake(Sub)"}

print("cmakedeps: all checks passed")
