# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Check the items selected by routine pytest discovery without running them."""
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
CHECK = r"""
import inspect
import re
import sys

import pytest


class CheckRoutineCollection:
    def pytest_collection_finish(self, session):
        leaked = []
        for item in session.items:
            path = item.path.relative_to(session.config.rootpath)
            doc = inspect.getdoc(getattr(item, "obj", None)) or ""
            if (path.parts[0] == "sweeps" or item.get_closest_marker("sweep")
                    or re.match(r"(?:[A-Z]+-\d+\s+)*BR-\d+\s+\[sweep\]", doc, re.I)):
                leaked.append(item.nodeid)
        if leaked:
            raise pytest.UsageError("full sweeps in routine collection:\n" + "\n".join(leaked))


sys.exit(pytest.main(["--collect-only", "-q", *sys.argv[1:]], plugins=[CheckRoutineCollection()]))
"""


@pytest.mark.parametrize("paths", [(), ("tests",)], ids=["bare", "regression"])
def test_routine_collection_excludes_full_sweeps(paths):
    result = subprocess.run([sys.executable, "-c", CHECK, *paths], cwd=ROOT,
                            capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert result.returncode == 0, result.stderr or result.stdout
