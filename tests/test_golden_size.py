# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""AC-4 / BR-5 / EX-7 (issue #22): on a `small` task, `verify` fails when a test file the task added or changed is
larger than 200 KB (204,800 bytes), naming the file and its size; standard tasks and files outside the test
globs are not checked. Also AC-1's `Level:` line in `status` and in `approve`'s summary.

The lab tests drive a COPY of plugins/light-harness on the toy task of tests/verdict_lab.py, built with §1's Level
set before the plan is approved.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
for p in (str(SCRIPTS), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import harness as H  # noqa: E402
import verdict_lab as VL  # noqa: E402

LIMIT = 200 * 1024
MB_165 = 1_730_151          # 1.65 MB, base 1024
KB_340 = 340 * 1024


def golden_msg(path: str, size: str, n: int) -> str:
    return (f"Golden size: {path} is {size} ({n:,} bytes); a small task allows test files up to 200 KB. Generate the "
            "expected results from a small fixture set or from `light-harness baseline` instead.")


def big(path: Path, n: int) -> None:
    """A text file of exactly n bytes, in 100-byte lines (no pattern the anti-gaming scan reacts to)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    line = b"0123456789" * 9 + b"012345678\n"
    assert len(line) == 100
    data = line * (n // 100) + b"9" * (n % 100)
    path.write_bytes(data)
    assert path.stat().st_size == n


# --- unit ------------------------------------------------------------------------------------------------
def test_ac4_oversized_test_files_boundary(tmp_path):
    """AC-4 BR-5: 204,800 bytes is not flagged, 204,801 is; missing files and directories are skipped; hits come
    back as (path, bytes) in the order given."""
    for name, n in (("a.json", LIMIT), ("b.json", LIMIT + 1), ("c/d.json", MB_165), ("e.json", 10)):
        big(tmp_path / name, n)
    (tmp_path / "dir").mkdir()
    files = ["e.json", "c/d.json", "gone.json", "a.json", "dir", "b.json"]
    assert H.oversized_test_files(files, tmp_path) == [("c/d.json", MB_165), ("b.json", LIMIT + 1)]
    assert H.oversized_test_files(["a.json"], tmp_path) == []
    assert H.GOLDEN_LIMIT == LIMIT


# --- lab -------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def gitconfig(tmp_path_factory) -> Path:
    return tmp_path_factory.getbasetemp() / "lh22.gitconfig"


@pytest.fixture(scope="module")
def small_template(tmp_path_factory, gitconfig) -> VL.Lab:
    return VL.build_template(tmp_path_factory.mktemp("lh22small") / "lab", tmp_path_factory.getbasetemp(), gitconfig,
                             level="small")


@pytest.fixture(scope="module")
def standard_template(tmp_path_factory, gitconfig) -> VL.Lab:
    return VL.build_template(tmp_path_factory.mktemp("lh22std") / "lab", tmp_path_factory.getbasetemp(), gitconfig)


def clone(template: VL.Lab, dest: Path) -> VL.Lab:
    lab = template.clone(dest)
    lab.counter.write_text("", encoding="utf-8")
    assert lab.stage() == "Build"
    return lab


def report_lines(out: str) -> list:
    return [l.rstrip() for l in out.splitlines()]


def test_ac4_ex7_small_task_big_golden_fails(small_template, tmp_path):
    """AC-4 EX-7 BR-5: on a small task, adding tests/golden/out.json of 1.65 MB makes `verify` fail with the
    Golden size line naming the file, `1.65 MB`, its byte count and the 200 KB limit; the same verify passes once
    the file is cut to 200 KB exactly."""
    lab = clone(small_template, tmp_path / "lab")
    rc, out, _ = lab.verify()
    assert rc == 0, out
    big(lab.task / "tests" / "golden" / "out.json", MB_165)
    rc, out, _ = lab.verify()
    assert rc == 1, out
    assert f"- ✗ {golden_msg('tests/golden/out.json', '1.65 MB', MB_165)}" in report_lines(out), out
    assert "Golden size:" in lab.block("verify")
    big(lab.task / "tests" / "golden" / "out.json", LIMIT)
    rc, out, _ = lab.verify()
    assert rc == 0 and "Golden size" not in out, out


def test_ac4_committed_kb_file_and_two_files(small_template, tmp_path):
    """AC-4 BR-5: a committed 340 KB test file is named as `340 KB` too, and two oversized files give one line
    each."""
    lab = clone(small_template, tmp_path / "lab")
    big(lab.task / "tests" / "data.txt", KB_340)
    big(lab.task / "tests" / "golden" / "b.json", LIMIT + 1)
    lab.git("add", "-A")
    lab.git("commit", "-qm", "test data")
    rc, out, _ = lab.verify()
    assert rc == 1, out
    lines = report_lines(out)
    assert f"- ✗ {golden_msg('tests/data.txt', '340 KB', KB_340)}" in lines, out
    hits = [l for l in lines if l.startswith("- ✗ Golden size: ")]
    assert len(hits) == 2 and any("tests/golden/b.json" in l and "(204,801 bytes)" in l for l in hits), hits


def test_ac4_standard_task_and_non_test_files_not_checked(small_template, standard_template, tmp_path):
    """AC-4 BR-5: the same 1.65 MB test file on a standard task (no Level line) gives no Golden size fail, and on a
    small task a 1.65 MB file outside the test globs (src/, in scope) isn't flagged; the small task's 1.65 MB test
    file is (control)."""
    std = clone(standard_template, tmp_path / "std")
    big(std.task / "tests" / "golden" / "out.json", MB_165)
    rc, out, _ = std.verify()
    assert rc == 0 and "Golden size" not in out, out

    sm = clone(small_template, tmp_path / "small")
    big(sm.task / "src" / "big.json", MB_165)
    rc, out, _ = sm.verify()
    assert rc == 0 and "Golden size" not in out, out
    big(sm.task / "tests" / "golden" / "out.json", MB_165)
    rc, out, _ = sm.verify()
    assert rc == 1 and f"- ✗ {golden_msg('tests/golden/out.json', '1.65 MB', MB_165)}" in report_lines(out), out


# --- AC-1: the Level line in status and approve -------------------------------------------------------------
def line_after(out: str, prefix: str) -> str:
    lines = out.splitlines()
    i = next(k for k, l in enumerate(lines) if l.startswith(prefix))
    return lines[i + 1] if i + 1 < len(lines) else ""


def test_ac1_status_and_approve_show_level(small_template, standard_template, tmp_path):
    """AC-1 BR-1: `status` prints `Level:     <level>` right after `Status:` (small for the small task, standard for
    the task without a Level line), and the approval summary printed `Level: <level>`."""
    sm = clone(small_template, tmp_path / "small")
    assert line_after(sm.status_out(), "Status:") == "Level:     small"
    std = clone(standard_template, tmp_path / "std")
    assert line_after(std.status_out(), "Status:") == "Level:     standard"
    assert re.search(r"\bLevel: small\b", small_template.approve_out), small_template.approve_out
    assert re.search(r"\bLevel: standard\b", standard_template.approve_out), standard_template.approve_out
