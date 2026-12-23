#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Pascal Klose
# SPDX-License-Identifier: GPL-3.0-or-later

"""Checks what a deploy of a compose target does around its migrator, without a server. Run after touching it:

    python3 ~/dev/tools/devscripts/shared/build/deploy.test.py
"""

import importlib.util
import os
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
CHECKOUT = os.path.dirname(os.path.dirname(HERE))

with tempfile.TemporaryDirectory() as scratch:
    # The settings are read when the module is imported, so the project has to exist before.
    config = Path(scratch) / "Scripts" / "project.toml"
    config.parent.mkdir()
    config.write_text('name = "Sample"\n[deploy]\nregistry = "registry.test"\nssh_host = "host"\nunit = "sample"\n'
                      'compose = "lab/sample-dev"\nservice = "app"\nmigrator = "migrator"\n')
    os.environ["DEVSCRIPTS_PROJECT"] = scratch
    sys.path[:0] = [CHECKOUT, *(entry.path for entry in os.scandir(os.path.dirname(HERE)) if entry.is_dir())]

    spec = importlib.util.spec_from_file_location("deploy", os.path.join(HERE, "deploy.py"))
    deploy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(deploy)

calls = []
deploy.run = lambda command, **_: None
deploy.compose = lambda *arguments: calls.append(arguments)
deploy.wait_for_healthy = lambda: True
deploy.container_state = lambda: {"Config": {"Labels": {"org.opencontainers.image.version": "tag"}}}

migrate = ("up", "-d", "--no-recreate", "migrator")
recreate = ("up", "-d", "--no-deps", "--force-recreate", "app")

# The schema first, then the service that needs it.
deploy.out = lambda command: "0"
deploy.restart("tag")
assert calls == [migrate, recreate], calls

# A migrator that fails leaves the running service alone.
calls.clear()
deploy.out = lambda command: "3"

try:
    deploy.restart("tag")
except SystemExit as stopped:
    assert stopped.code == 1
else:
    raise AssertionError("a failed migrator did not stop the deploy")

assert calls == [migrate], calls

# A stack without the setting deploys as before.
calls.clear()
deploy.MIGRATOR = None
deploy.restart("tag")
assert calls == [recreate], calls

print("ok")
