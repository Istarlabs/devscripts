#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds {StaticResource Key} in a MAUI project's XAML that nothing defines.

The build does not report one: the app crashes when it opens the page. A key given to a style and a colour alike is
reported too, because the later one silently wins.

    python3 check_xaml_keys.py <project folder>       exit code 1 when something is wrong
"""
import re
import sys
from collections import Counter
from pathlib import Path


def problems(texts):
    """`texts` maps a path in the project to its XAML; answers one line per problem."""
    keys = {name: re.findall(r'x:Key="(\w+)"', text) for name, text in texts.items()}
    defined = {key for found in keys.values() for key in found}
    missing = {f"{name}: {key} is not defined" for name, text in texts.items()
               for key in re.findall(r"\{StaticResource (?:Key=)?(\w+)\}", text) if key not in defined}

    # Only the app-wide dictionaries share one scope; two pages may each have a key of the same name.
    shared = Counter(key for name, found in keys.items() if "Styles" in Path(name).parts for key in found)
    twice = {f"Styles: {key} is defined more than once" for key, count in shared.items() if count > 1}

    return sorted(missing | twice)


def main():
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_dir():
        sys.exit(__doc__)

    root = Path(sys.argv[1])
    texts = {path.relative_to(root).as_posix(): path.read_text(encoding="utf-8-sig") for path in root.rglob("*.xaml")
             if not {"bin", "obj"} & set(path.relative_to(root).parts)}
    found = problems(texts)
    print("\n".join(found) or f"{len(texts)} XAML files, every key defined")
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
