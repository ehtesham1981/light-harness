# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""AC-6 / BR-7 / EX-14 (issue #22): `metrics` shows each task's level and, per level, the tasks, open questions,
lead time, human and agent time and review rounds; telemetry from before this change still loads, its tasks shown
as `standard`.

`kpis()`/`render()` run in-process on deterministic data (trails and events in the shape of
tests/metrics_scenarios.py). The per-level oracle is computed here from the per-task figures kpis() already gave
before this change (lead time, time split, review rounds), grouped by the level the test assigns. The
`levels=None` comparison runs the base-commit telemetry.py (tests/base_22/) in a child process. One lab test
runs `metrics --json` on a toy task.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "plugins" / "light-harness" / "scripts"
BASE = HERE / "base_22"
for p in (str(SCRIPTS), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

import telemetry  # noqa: E402
import metrics_scenarios as MS  # noqa: E402
import verdict_lab as VL  # noqa: E402

T0 = MS.T0
NOW = MS.NOW
BY_LEVEL_KEYS = ["tasks", "questions", "median_lead_time_s", "median_human_s", "median_agent_s", "review_rounds"]


def task_trail(slug: str, t: float, verdicts: list, lead: int) -> list:
    """task-start at t, plan approved, then the verdicts (the last at t + lead)."""
    tr = [(int(t), f"harness: task-start {slug}"), (int(t + 300), "harness: plan-approved by A [plan:abc]")]
    step = lead // len(verdicts)
    for i, v in enumerate(verdicts):
        at = t + lead if i == len(verdicts) - 1 else t + step * (i + 1)
        tr.append((int(at), f"harness: verdict {v} by reviewer"))
    return tr


def data_set(levels):
    """Four done tasks: alpha (1 round, turn data, 52m), beta (2 rounds, turn data, 3h 13m), gamma (3 rounds, no
    turn data, 5h), delta (1 round, turn data, 20m)."""
    trails = {
        "alpha": task_trail("alpha", T0, ["pass"], 52 * 60),
        "beta": task_trail("beta", T0 + 86400, ["fail", "pass"], 3 * 3600 + 13 * 60),
        "gamma": task_trail("gamma", T0 + 2 * 86400, ["fail", "fail", "pass"], 5 * 3600),
        "delta": task_trail("delta", T0 + 3 * 86400, ["pass"], 20 * 60),
    }
    events = (MS.family_events("alpha", "time-split", T0) + MS.family_events("beta", "time-split", T0 + 86400)
              + MS.family_events("delta", "time-split", T0 + 3 * 86400))
    events.sort(key=lambda e: e["_t"])
    return telemetry.kpis(trails, set(), events, now=NOW + 10 * 86400, issue_rounds={}, levels=levels)


def oracle(data: dict, level_of: dict, questions_of: dict) -> dict:
    """by_level computed from the per-task figures, grouped by level, in the order small, standard, critical."""
    def med(xs):
        return statistics.median(xs) if xs else None

    out = {}
    for level in ("small", "standard", "critical"):
        slugs = [s for s in data["tasks"] if level_of.get(s, "standard") == level]
        if not slugs:
            continue
        ts = [data["tasks"][s] for s in slugs]
        qs = [questions_of[s] for s in slugs if questions_of.get(s) is not None]
        splits = [t["time_split"] for t in ts if t["time_split"]]
        out[level] = {
            "tasks": len(slugs),
            "questions": sum(qs) / len(qs) if qs else None,
            "median_lead_time_s": med([t["lead_time_s"] for t in ts if t["lead_time_s"] is not None]),
            "median_human_s": med([x["human_s"] for x in splits]),
            "median_agent_s": med([x["agent_s"] for x in splits]),
            "review_rounds": sum(t["review_rounds"] for t in ts) / len(ts),
        }
    return out


def test_ac6_ex14_by_level_one_small_two_without_level():
    """AC-6 EX-14 BR-7: three tasks, one small (4 questions) and two with no Level line (missing from `levels`):
    each task gains level and questions (missing -> standard, questions None) after its existing keys, and
    summary.by_level is small 1 / standard 2 with mean questions, median lead time, median human and agent time
    and mean review rounds; no critical entry."""
    levels = {"alpha": {"level": "small", "questions": 4}}
    trails = {s: task_trail(s, T0 + i * 86400, v, lead) for i, (s, v, lead) in enumerate(
        [("alpha", ["pass"], 52 * 60), ("beta", ["fail", "pass"], 3 * 3600 + 13 * 60),
         ("gamma", ["fail", "fail", "pass"], 5 * 3600)])}
    events = MS.family_events("alpha", "time-split", T0) + MS.family_events("beta", "time-split", T0 + 86400)
    events.sort(key=lambda e: e["_t"])
    data = telemetry.kpis(trails, set(), events, now=NOW + 10 * 86400, issue_rounds={}, levels=levels)
    base_keys = list(telemetry.kpis(trails, set(), events, now=NOW + 10 * 86400, issue_rounds={})["tasks"]["alpha"])

    got = {s: (t.get("level"), t.get("questions", "<missing>")) for s, t in data["tasks"].items()}
    assert got == {"alpha": ("small", 4), "beta": ("standard", None), "gamma": ("standard", None)}
    for s, t in data["tasks"].items():
        assert list(t)[:len(base_keys)] == base_keys, f"{s}: the existing keys moved"
        assert list(t)[len(base_keys):] == ["level", "questions"], list(t)[len(base_keys):]

    by = data["summary"]["by_level"]
    assert list(by) == ["small", "standard"]
    assert by == oracle(data, {"alpha": "small"}, {"alpha": 4})
    assert by["small"]["median_lead_time_s"] == 52 * 60
    assert by["standard"]["median_lead_time_s"] == (3 * 3600 + 13 * 60 + 5 * 3600) / 2
    assert (by["small"]["review_rounds"], by["standard"]["review_rounds"]) == (1, 2.5)
    assert by["standard"]["median_human_s"] == data["tasks"]["beta"]["time_split"]["human_s"] is not None
    assert all(list(v) == BY_LEVEL_KEYS for v in by.values()), by


def test_ac6_by_level_all_levels_ordered():
    """AC-6 BR-7: with every task's level given (small 4; standard 13 and 14; critical 2), by_level is ordered
    small, standard, critical, standard's mean questions is 13.5, and every figure matches the per-task oracle."""
    levels = {"alpha": {"level": "small", "questions": 4}, "beta": {"level": "standard", "questions": 13},
              "gamma": {"level": "standard", "questions": 14}, "delta": {"level": "critical", "questions": 2}}
    data = data_set(levels)
    by = data["summary"]["by_level"]
    assert list(by) == ["small", "standard", "critical"]
    assert by["standard"]["questions"] == 13.5 and by["critical"]["questions"] == 2
    assert by == oracle(data, {s: v["level"] for s, v in levels.items()},
                        {s: v["questions"] for s, v in levels.items()})
    assert {s: (t["level"], t["questions"]) for s, t in data["tasks"].items()} == \
        {s: (v["level"], v["questions"]) for s, v in levels.items()}


def by_level_rows(text: str) -> tuple[list, list]:
    lines = text.split("\n")
    i = next((k for k, l in enumerate(lines) if l.startswith("By level")), None)
    assert i is not None, "render has no `By level` table:\n" + text
    rows = []
    for l in lines[i + 1:]:
        if not l.strip():
            break
        rows.append(re.split(r"\s{2,}", l.strip()))
    return re.split(r"\s{2,}", lines[i].strip()), rows


def test_ac6_render_level_rows_column_and_table():
    """AC-6 EX-14 BR-7: render() gives the task table a last `Level` column, a `By level` table after it (Tasks,
    Questions, Lead time, Human, Agent, Reviews; `-` where there is no figure), and the task view `Level` and
    `Open questions` rows right after `Lead time`."""
    levels = {"alpha": {"level": "small", "questions": 4}, "beta": {"level": "standard", "questions": 13},
              "gamma": {"level": "standard", "questions": 14}}
    data = data_set(levels)
    text = telemetry.render(data)
    lines = text.split("\n")
    head_i = next(k for k, l in enumerate(lines) if l.startswith("Task ") and "Lead time" in l)
    assert lines[head_i].split()[-1] == "Level", lines[head_i]
    rows = {l.split()[0]: l for l in lines[head_i + 1:head_i + 5]}
    assert {s: rows[s].split()[-1] for s in ("alpha", "beta", "gamma", "delta")} == \
        {"alpha": "small", "beta": "standard", "gamma": "standard", "delta": "standard"}

    header, table = by_level_rows(text)
    assert header == ["By level", "Tasks", "Questions", "Lead time", "Human", "Agent", "Reviews"], header
    assert lines.index(next(l for l in lines if l.startswith("By level"))) > head_i
    by = data["summary"]["by_level"]
    want = []
    for level, v in by.items():
        want.append([level, str(v["tasks"]), v["questions"], telemetry.dur(v["median_lead_time_s"]),
                     telemetry.dur(v["median_human_s"]), telemetry.dur(v["median_agent_s"]), v["review_rounds"]])
    assert [r[0] for r in table] == ["small", "standard"], table
    for got, w in zip(table, want):
        assert len(got) == 7, got
        assert got[0:2] == w[0:2] and got[3:6] == w[3:6], (got, w)
        assert float(got[2]) == pytest.approx(w[2]) and float(got[6]) == pytest.approx(w[6]), (got, w)
    assert table[0][3] == "52m"
    assert float(table[1][2]) == 13.5

    view = telemetry.render(data, "alpha").split("\n")
    k = next(i for i, l in enumerate(view) if l.startswith("  Lead time"))
    assert re.fullmatch(r"  Level\s+small", view[k + 1]), view[k + 1]
    assert re.fullmatch(r"  Open questions\s+4", view[k + 2]), view[k + 2]
    view = telemetry.render(data, "delta").split("\n")
    k = next(i for i, l in enumerate(view) if l.startswith("  Lead time"))
    assert re.fullmatch(r"  Level\s+standard", view[k + 1]) and re.fullmatch(r"  Open questions\s+-", view[k + 2]), \
        view[k:k + 3]


BASE_CHILD = r"""
import json, sys
from pathlib import Path
base, tests, out = Path(sys.argv[1]).resolve(), sys.argv[2], sys.argv[3]
sys.path.insert(0, str(base))
import telemetry
if Path(telemetry.__file__).resolve().parent != base:
    sys.exit(f"telemetry was loaded from {telemetry.__file__}, not {base}")
sys.path.append(tests)
import metrics_scenarios as MS
telemetry._iso = MS.fixed_iso
picked = [s for i, s in enumerate(MS.scenarios()) if i % 7 == 0]
res = {s["name"]: MS.run(telemetry, s) for s in picked}
res = {k: {"all": json.dumps(v, sort_keys=True, default=str),
           "tasks": {t: json.dumps(x, sort_keys=True, default=str) for t, x in v["kpis"]["tasks"].items()}}
       for k, v in res.items()}
with open(out, "w", encoding="utf-8") as f:
    json.dump(res, f)
"""


def test_ac6_old_telemetry_loads_as_standard(tmp_path, monkeypatch):
    """AC-6 BR-7 (R-8): on every 7th metrics scenario (55 of 385: pre-change telemetry shapes, old and malformed
    events), kpis(levels=None) and render() equal the base-commit telemetry.py's output exactly; with levels={}
    (no task has a Level line) every task shows level standard and questions None and every other figure is
    unchanged."""
    out = tmp_path / "base-metrics.json"
    env = {k: v for k, v in os.environ.items() if k.upper() != "PYTHONPATH"}
    env["PYTHONIOENCODING"] = "utf-8"
    r = subprocess.run([sys.executable, "-c", BASE_CHILD, str(BASE), str(HERE), str(out)], env=env,
                       capture_output=True, timeout=300)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    base = json.loads(out.read_text(encoding="utf-8"))
    monkeypatch.setattr(telemetry, "_iso", MS.fixed_iso)
    picked = [s for i, s in enumerate(MS.scenarios()) if i % 7 == 0]
    assert len(picked) == len(base) == 55

    bad = []
    for sc in picked:
        now = json.dumps(MS.run(telemetry, sc), sort_keys=True, default=str)
        if now != base[sc["name"]]["all"]:
            bad.append(f"{sc['name']}: levels=None differs from base")
        data = telemetry.kpis(sc["trails"], sc["finished"], sc["events"], now=sc["now"],
                              issue_rounds=sc["issue_rounds"], levels={})
        for slug, t in data["tasks"].items():
            if (t.get("level"), t.get("questions", "<missing>")) != ("standard", None):
                bad.append(f"{sc['name']}: {slug} level/questions {t.get('level')!r}/{t.get('questions', '<missing>')!r}")
            rest = {k: v for k, v in t.items() if k not in ("level", "questions")}
            if json.dumps(rest, sort_keys=True, default=str) != base[sc["name"]]["tasks"][slug]:
                bad.append(f"{sc['name']}: {slug}'s other figures changed")
        if data["tasks"] and list(data["summary"].get("by_level", {})) != ["standard"]:
            bad.append(f"{sc['name']}: by_level {data['summary'].get('by_level')!r}")
    print(f"AC-6: {len(bad)} differences over {len(picked)} scenarios")
    assert not bad, "\n".join(bad[:8])


# --- lab: `metrics --json` reads the level and the §6 count from the contract ----------------------------
def test_ac6_metrics_cli_reads_level_from_contract(tmp_path_factory):
    """AC-6 BR-7 BR-1 (A12): `metrics <task> --json` on a small toy task shows level small and its §6 question
    count (the template placeholder doesn't count: 0); after the Level line is taken out and two questions are
    added, it shows standard and 2."""
    base = tmp_path_factory.getbasetemp()
    lab = VL.build_template(tmp_path_factory.mktemp("lh22met") / "lab", base, base / "lh22.gitconfig", level="small")
    m = lab.metrics()
    assert (m.get("level"), m.get("questions", "<missing>")) == ("small", 0), m
    text = lab.text()
    text = re.sub(r"^\**Level:\**.*\n", "", text, count=1, flags=re.M)
    head, rest = text.split("## 6. Open Questions", 1)
    tail = rest.split("\n## 7.", 1)[1]
    text = (head + "## 6. Open Questions\n\n- Q1: Round half up? — yes (default accepted)\n- Q2: Show cents?\n"
            "  - a sub-point\n\n## 7." + tail)
    lab.contract.write_text(text, encoding="utf-8")
    m = lab.metrics()
    assert (m.get("level"), m.get("questions", "<missing>")) == ("standard", 2), m
