# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""The verify reuse key ignores the per-run TEMP, the slot and `{concurrency}` (issues #16, #30): AC-7
(BR-11, EX-10) and the BR-11 [sweep].

The BR-11 oracle is the base-commit harness itself (tests/base_harness/, commit 89b0318), run live in a
child process with that folder first on sys.path: the reuse parts depend on the machine (interpreter path,
environment, tree hashes), so a golden file written once wouldn't hold on another machine."""
from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import lh_toy as T  # noqa: E402
from lh_machine import GITCONFIG_BASE, TEMP_ROOT_ENV, machine_env, machine_paths  # noqa: E402

PART_NAMES = ["tree", "tests", "probes", "config", "version", "approval", "base", "python", "env"]
SAME_PARTS = [p for p in PART_NAMES if p != "version"]
LOAD_FIELDS = ("slots", "running", "load_avg", "wait_s")


@pytest.fixture(scope="module")
def snaps(tmp_path_factory):
    return T.chain(tmp_path_factory.getbasetemp(), "new")


def test_ac7_ex10_reuse_under_other_temp_root_and_slot_count(snaps, tmp_path, tmp_path_factory):
    """AC-7 EX-10 BR-11 AC-8 BR-12: a passing verify (its suite ran in a run folder under temp root A, slot
    setting unset) is reused by the next verify of the unchanged tree run under temp root B with
    lightharness.slots=1: `cached, key ...`, the suite doesn't run. The run's suite record carries the load
    fields (slots, running, wait_s); the reused (hit) record carries none of them."""
    toy = T.clone(snaps["green"], tmp_path / "lab", tmp_path_factory.getbasetemp())
    temps = tmp_path / "temps.txt"
    toy.ctl(f"import os\nif TEST == 't':\n    open({str(temps)!r}, 'a').write((os.environ.get('TEMP') or '') + '\\n')\n")
    rc, out = toy.h("verify")
    assert rc == 0 and "cached" not in out, out
    seen = temps.read_text().split()
    assert len(seen) == 1 and T.under(seen[0], T.temp_root_of(toy.machine)), seen
    T.set_slots(toy.machine, 1)
    root_b = tmp_path / "root B"
    root_b.mkdir()
    rc, out = toy.h("verify", extra={TEMP_ROOT_ENV: str(root_b)})
    assert rc == 0, out
    assert "cached, key " in out, out
    assert len(temps.read_text().split()) == 1, "the suite ran again"
    recs = toy.suite_records()
    run, hit = recs[-2], recs[-1]
    assert run.get("cache") == "miss" and hit.get("cache") == "hit", recs[-2:]
    assert isinstance(run.get("slots"), int) and run["slots"] >= 1, run
    assert isinstance(run.get("running"), int) and run["running"] >= 1, run
    assert isinstance(run.get("wait_s"), (int, float)) and run["wait_s"] >= 0, run
    assert not any(k in hit for k in LOAD_FIELDS), hit


# --- BR-11 sweep ------------------------------------------------------------------------------------
CHILD = r'''
import json, os, sys, time
scripts, task, combos_path, out_path, flavour = sys.argv[1:6]
sys.path.insert(0, scripts)
import harness as H


def put(path, text):
    """Replace the file in one step (the other child's git may be reading it)."""
    tmp = path + ".%d.tmp" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    for _ in range(500):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.01)
    os.replace(tmp, path)


combos = json.load(open(combos_path, encoding="utf-8"))
real_cpu = os.cpu_count
H.set_root(task)
cfg = H.load_config()
rg = H.redgate_state()[2]
appr = H.latest("harness: plan-approved")
a = appr[1] if appr else ""
res = []
for c in combos:
    os.environ["LIGHT_HARNESS_TEMP_ROOT"] = c["temp_root"]
    if flavour == "new":  # the base harness never reads lightharness.slots
        put(os.environ["GIT_CONFIG_GLOBAL"], c["gitconfig"])
    os.cpu_count = (lambda n=c["cpus"]: n)
    H.set_root(task)
    if flavour == "new":
        H.SLOT_POLL = 0.05
        with H.run_slot("verify"):
            if c["wait"]:
                H.RUN_LOAD["wait_s"] = float(c["wait"])  # a faked wait for a slot
            with H.run_temp():
                key = H.reuse_key(cfg, H.probes(), rg, a)
    else:
        key = H.reuse_key(cfg, H.probes(), rg, a)
    res.append({"key": key, "parts": H.LAST_REUSE_PARTS[key]})
os.cpu_count = real_cpu
with open(out_path, "w", encoding="utf-8") as f:
    json.dump(res, f)
'''
