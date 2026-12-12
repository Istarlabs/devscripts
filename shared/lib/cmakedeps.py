# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Which libraries a CMake project requires that this machine lacks, for `cpp.py deps`.

No table of package names: Fedora's -devel packages say themselves what they are for, as the RPM capabilities
cmake(NAME) and pkgconfig(NAME), and dnf installs by capability.

Read from the CMake files rather than from a failed configure, which stops at the first missing library. The
price: a find_package(... REQUIRED) inside an if() counts although the branch may not be taken, and a library
installed past rpm (~/.local, vcpkg) counts as missing. So this informs and offers; it never blocks a build.
"""
import os
import re
import shutil
import subprocess
from pathlib import Path

import kdelibs

COMMENT = re.compile(r"#.*")
PKG_CHECK = re.compile(r"pkg_check_modules\s*\(\s*\w+([^)]*)\)", re.IGNORECASE)
PKG_VERSION = re.compile(r"\s*[<>=]+\s*[\w.]+")
PKG_KEYWORDS = {"REQUIRED", "QUIET", "NO_CMAKE_PATH", "NO_CMAKE_ENVIRONMENT_PATH", "IMPORTED_TARGET", "GLOBAL"}

# The one package that does not announce its cmake() name.
EXCEPTIONS = {"cmake(ECM)": "extra-cmake-modules"}

CMAKE_MODULES = Path("/usr/share/cmake/Modules")


def required(cmake_text, cmake_modules=CMAKE_MODULES):
    """The RPM capabilities a CMake file's REQUIRED packages stand for.

    A name CMake has a find module of its own for (Threads, Git, PkgConfig) is left out: no package announces it.
    """
    text = COMMENT.sub("", cmake_text)
    calls = [match[0].split("OPTIONAL_COMPONENTS")[0].rstrip(")") + ")"
             for match in kdelibs.FIND_PACKAGE.finditer(text) if "REQUIRED" in match[2].split()]
    found = {f"cmake({name})" for name in kdelibs.used_packages("\n".join(calls))
             if not (cmake_modules / f"Find{name}.cmake").is_file()}

    for arguments in PKG_CHECK.findall(text):
        words = PKG_VERSION.sub("", arguments).split()

        if "REQUIRED" in words:
            found.update(f"pkgconfig({word})" for word in words if word not in PKG_KEYWORDS and "$" not in word)

    return {EXCEPTIONS.get(capability, capability) for capability in found}


def project_requirements(root, build_dir="build"):
    """The capabilities of every CMake file in the project, its submodules included, build output left out."""
    found = set()

    for current, folders, files in os.walk(root):
        folders[:] = [name for name in folders if not name.startswith(".")
                      and os.path.join(current, name) != os.path.join(root, build_dir)]

        for name in files:
            if name == "CMakeLists.txt" or name.endswith(".cmake"):
                found |= required((Path(current) / name).read_text(encoding="utf-8", errors="replace"))

    return found


def missing(capabilities):
    """Those of the capabilities no installed package provides, sorted."""
    return [capability for capability in sorted(capabilities)
            if subprocess.run(["rpm", "-q", "--whatprovides", capability], capture_output=True).returncode != 0]


def install_command(capabilities):
    return ["sudo", "dnf", "install", *capabilities]


def hint(root, build_dir="build"):
    """What to say after a failed configure: the missing libraries and how to get them, or nothing."""
    if not shutil.which("rpm"):
        return ""

    absent = missing(project_requirements(root, build_dir))

    return f"\nnot installed: {', '.join(absent)}\n  python3 Scripts/cpp.py deps --install\n" if absent else ""
