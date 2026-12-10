# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for redgate issue56."""
from __future__ import annotations

import pytest

from test_redgate_issue56 import (
    H,
)


@pytest.mark.sweep
def test_matches_only_adds_matches():
    """#56: the `**/` change only adds matches: a sampled sweep of paths and globs against plain fnmatch
    (the old rule) never loses one."""
    import fnmatch
    import random
    rng = random.Random(56)
    parts = ["a", "b", "tests", "x.py", "t.test.mjs", "**", "*", "*.py", "t?.py"]
    for _ in range(3000):
        path = "/".join(rng.choice(["a", "b", "tests", "x.py", "t.test.mjs", "t1.py"]) for _ in range(rng.randint(1, 4)))
        glob = "/".join(rng.choice(parts) for _ in range(rng.randint(1, 4)))
        name = path.rsplit("/", 1)[-1]
        old = fnmatch.fnmatch(path, glob) or ("/" not in glob and fnmatch.fnmatch(name, glob))
        if old:
            assert H.matches(path, [glob]), (path, glob)
