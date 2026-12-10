# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Full generated cases for run reuse."""
from __future__ import annotations

import pytest

from test_run_reuse import (
    CHILD,
    GITCONFIG_BASE,
    itertools,
    json,
    machine_env,
    machine_paths,
    PART_NAMES,
    Path,
    SAME_PARTS,
    snaps,
    subprocess,
    sys,
    T,
)


@pytest.mark.sweep
def test_br11_reuse_key_sweep(snaps, tmp_path, tmp_path_factory):
    """AC-7 BR-11 [sweep]: full cross product of temp root {the default test root, a path with spaces, a
    non-ASCII path} x lightharness.slots {unset, 1, 2, 4, "abc"} x os.cpu_count() {1, 8, 24} x slot wait
    {0 s, 2 s faked} = 90 combinations, in one fixed toy task. One child per harness loops over all of
    them (both with the same environment): the base child (the base harness.py/telemetry.py from
    tests/base_harness/ first on sys.path, in a plugin-shaped copy) computes reuse_key/parts; the new child
    writes the combination's git config, then does the same while holding a slot and a run temp folder
    (the base harness never reads lightharness.slots, so only the new child rewrites that file). Oracle: for every combination the new
    harness's parts tree, tests, probes, config, approval, base, python, env equal the base harness's
    (version is the only part allowed to differ); the new part names are exactly the base's nine; and the
    new key is the same across all 90 combinations."""
    toy = T.clone(snaps["green"], tmp_path / "lab", tmp_path_factory.getbasetemp())
    machine = tmp_path / "machine"
    menv = machine_env(machine)
    roots = [machine_paths(machine)["temp_root"], tmp_path / "temp root with spaces", tmp_path / "tëmp-röot-测试"]
    for r in roots:
        r.mkdir(parents=True, exist_ok=True)
    slot_values = [None, 1, 2, 4, "abc"]
    combos = [{"temp_root": str(r), "cpus": cpus, "wait": wait,
               "gitconfig": GITCONFIG_BASE + (f"[lightharness]\n\tslots = {s}\n" if s is not None else "")}
              for r, s, cpus, wait in itertools.product(roots, slot_values, (1, 8, 24), (0, 2))]
    assert len(combos) == 90
    cpath = T.write_json(tmp_path / "combos.json", combos)
    env = toy.env()
    env.update(menv)
    # the base harness hashes its own plugin folder (PLUGIN_ROOT/scripts), so it runs from a plugin copy
    # whose harness.py and telemetry.py are the committed base files
    base_scripts = T.make_plugin(tmp_path / "base-plugin", "base") / "scripts"
    # the two children run one after the other, with the same environment: the new child replaces the
    # global git config file for each combination, and on Windows a git reading that file while it is being
    # replaced fails, which emptied the base child's `base` part (RV-34). The base child runs first, so the
    # file it reads is the one the environment starts with.
    res = {}
    for flavour, scripts in (("base", base_scripts), ("new", T.PLUGIN_SRC / "scripts")):
        p = subprocess.Popen(
            [sys.executable, "-c", CHILD, str(scripts), str(toy.task), str(cpath), str(tmp_path / f"{flavour}.json"),
             flavour], cwd=str(toy.task), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT)
        out, _ = p.communicate(timeout=600)
        assert p.returncode == 0, f"{flavour} child failed:\n{out.decode('utf-8', 'replace')[-3000:]}"
        res[flavour] = json.loads((tmp_path / f"{flavour}.json").read_text(encoding="utf-8"))
    base, new = res["base"], res["new"]
    assert len(base) == len(new) == 90
    diffs = []
    for c, b, n in zip(combos, base, new):
        label = f"root {Path(c['temp_root']).name!r}, slots {c['gitconfig'].split('slots = ')[-1].strip() if 'slots' in c['gitconfig'] else 'unset'}, cpus {c['cpus']}, wait {c['wait']}"
        if list(n["parts"]) != list(b["parts"]) or sorted(n["parts"]) != sorted(PART_NAMES):
            diffs.append(f"{label}: part names {list(n['parts'])} != {list(b['parts'])}")
            continue
        changed = [p for p in SAME_PARTS if n["parts"][p] != b["parts"][p]]
        if changed:
            diffs.append(f"{label}: parts differ from the base harness: {changed}")
    keys = {n["key"] for n in new}
    if len(keys) != 1:
        diffs.append(f"the new key takes {len(keys)} values across the 90 combinations")
    print(f"BR-11 sweep: {len(diffs)} of {len(combos)} combinations differ from the base harness")
    assert not diffs, f"{len(diffs)} differ; first ones:\n  " + "\n  ".join(diffs[:8])
