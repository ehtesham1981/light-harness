# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""AC-11 / BR-15 [Preservation] (issue #22): the guard's outcome for every tool call by an agent other than the
reviewer and the sweeper is unchanged from the base commit; for the reviewer and the sweeper only writes outside
their allowed files change (to a `review-write` block, EX-11).

Oracle: `hook_guard.main()` of tests/base_22/ (base 68cfe63, exported with `light-harness baseline`, see
tests/base_22/README.md), run in ONE child process with tests/base_22 first on `sys.path`; the child refuses to
run unless `hook_guard` and `harness` came from there (R-11). The base guard reads `agent_type` only for
telemetry, so it runs the 60 agent-independent cells (tool x target x stage) once; outcome = [pass | allow | ask |
block, rule, message]. The new side runs in-process on the same two labs (tests/guard_lab.py).

Size (R-12): the full space is 480 non-review cells + 240 review-agent cells. In-process guard calls run git
(about 10-400 ms each on Windows), so the full product takes about a minute; the sweep runs a fixed-seed sample
(random.Random(22)) of 300 non-review cells that covers every tool x target x stage stratum and every agent
value, plus all 240 review-agent cells.
"""
from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
BASE = HERE / "base_22"
for p in (str(SCRIPTS), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import hook_guard  # noqa: E402
import guard_lab as GL  # noqa: E402
import verdict_lab as VL  # noqa: E402

SEED = 22
SAMPLE = 300


def sample_non_review() -> list:
    """(agent, tool, target, stage) cells: one random agent per stratum (60), then 240 more drawn from the rest,
    all from random.Random(22), in a fixed order."""
    rng = random.Random(SEED)
    strata = GL.cells()
    picked = []
    for tool, target, stage in strata:
        picked.append((rng.choice(GL.NON_REVIEW_AGENTS), tool, target, stage))
    rest = [(a, t, g, s) for (t, g, s) in strata for a in GL.NON_REVIEW_AGENTS if (a, t, g, s) not in picked]
    picked += rng.sample(rest, SAMPLE - len(picked))
    return picked


def review_cells() -> list:
    return [(a, t, g, s) for (t, g, s) in GL.cells() for a in GL.REVIEW_AGENTS]


def expected_review(agent: str, tool: str, target: str, base: list) -> list:
    """BR-15's allowed change: a reviewer/sweeper write (Write, Edit, NotebookEdit) inside the repository, other
    than the reviewer's own contract, is blocked as review-write; the scratch folder is outside the repository,
    where the guard is inert; everything else keeps the base outcome."""
    role = GL.ROLE[agent]
    if tool in GL.WRITE_TOOLS and target != "scratch" and not (role == "reviewer" and target == "contract"):
        return ["block", "review-write", GL.REVIEWER_MSG if role == "reviewer" else GL.SWEEPER_MSG]
    return base


@pytest.fixture(scope="module")
def labs(tmp_path_factory):
    """The toy task at Build after the red gate, and a copy of it in Review."""
    base = tmp_path_factory.getbasetemp()
    build = VL.build_template(tmp_path_factory.mktemp("lh22br15") / "lab", base, base / "lh22.gitconfig")
    review = build.clone(tmp_path_factory.mktemp("lh22br15r") / "lab")
    rc, out, _ = review.verify()
    assert rc == 0, out
    review.ok("set-status", "Review")
    assert (build.stage(), review.stage()) == ("Build", "Review")
    return {"Build": build, "Review": review}


def payload_for(labs: dict, agent, tool: str, target: str, stage: str) -> dict:
    lab = labs[stage]
    paths = GL.target_paths(lab.repo, lab.task, lab.root / "scratch")
    return GL.payload(tool, target, paths, lab.task, lab.text(), agent)


def base_outcomes(labs: dict, tmp: Path) -> dict:
    cells = GL.cells()
    spec = tmp / "br15-payloads.json"
    spec.write_text(json.dumps([payload_for(labs, None, *c) for c in cells]), encoding="utf-8")
    env = labs["Build"].env({"PYTHONIOENCODING": "utf-8"})
    env.pop("PYTHONPATH", None)
    r = subprocess.run([sys.executable, "-c", GL.BASE_CHILD, str(BASE), str(HERE), str(spec)], cwd=str(tmp),
                       env=env, capture_output=True, timeout=600)
    out = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0, out + r.stderr.decode("utf-8", "replace")
    assert "BASE-GUARD " in out and Path(out.split("BASE-GUARD ", 1)[1].split()[0]).parent == BASE.resolve(), out
    got = json.loads(Path(str(spec) + ".out").read_text(encoding="utf-8"))
    assert len(got) == len(cells)
    return dict(zip(cells, got))


def test_ac11_br15_sweep_guard_matches_base(labs, tmp_path, monkeypatch):
    """AC-11 BR-15 [sweep] AC-10 BR-13: agent_type {absent, light-harness:explorer, explorer,
    light-harness:test-author, general-purpose, code-reviewer, light-harness:sweeper-x, Reviewer} (8 non-review
    values, near misses and wrong case included) x tool {Write, Edit, NotebookEdit, Bash `printf x > <target>`,
    Read} x target {contract, src/ file, tests/ file, .claude/settings.json, a scratch folder outside the repo, a
    file in the main checkout} x stage {Build after the red gate, Review} = 480 non-review cells, of which a
    fixed-seed (22) sample of 300 covering every tool x target x stage runs (R-12); plus all 240 review-agent
    cells ({light-harness:reviewer, reviewer, light-harness:sweeper, sweeper} x the same). Every non-review cell
    equals its base cell; every review cell equals its base cell except Write/Edit/NotebookEdit inside the repo
    outside the reviewer's contract, which is block/review-write (EX-11)."""
    for k in list(os.environ):
        if k.upper() in VL.DROP_ENV or k.upper().startswith(VL.DROP_PREFIXES):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(labs["Build"].gitconfig))
    base = base_outcomes(labs, tmp_path)
    kinds = {o[0] for o in base.values()}
    rules = {o[1] for o in base.values() if o[0] == "block"}
    assert {"pass", "block"} <= kinds, kinds
    assert {"harness-files", "locked-test", "machinery", "main-checkout", "stage"} <= rules, rules

    non_review = sample_non_review()
    assert len(non_review) == SAMPLE == len(set(non_review))
    assert {(t, g, s) for _, t, g, s in non_review} == set(GL.cells())
    assert {a for a, *_ in non_review} == set(GL.NON_REVIEW_AGENTS)
    reviews = review_cells()
    assert len(reviews) == 240

    texts = {s: labs[s].text() for s in GL.STAGES}
    started = time.time()
    bad, allowed = [], 0
    for agent, tool, target, stage in non_review + reviews:
        lab = labs[stage]
        paths = GL.target_paths(lab.repo, lab.task, lab.root / "scratch")
        got = GL.call(hook_guard, GL.payload(tool, target, paths, lab.task, texts[stage], agent))
        b = base[(tool, target, stage)]
        want = b if agent in GL.NON_REVIEW_AGENTS else expected_review(agent, tool, target, b)
        if want != b:
            allowed += 1
        if got != want:
            bad.append(f"{GL.cell_name(agent, tool, target, stage)}: got {got}, expected {want} (base {b})")
    took = time.time() - started
    for s in GL.STAGES:
        assert labs[s].text() == texts[s], "a guard call changed the contract"

    assert allowed == 4 * 3 * 5 * 2 - 2 * 3 * 2 == 108, allowed   # review writes in the repo, minus the reviewer's contract
    total = len(non_review) + len(reviews)
    summary = f"BR-15 sweep: {len(bad)} of {total} guard calls differ from the base guard ({took:.1f}s)"
    print(summary)
    assert not bad, summary + ":\n  " + "\n  ".join(bad[:10])
