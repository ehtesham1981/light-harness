#!/usr/bin/env python3
# Copyright 2026 Ehtesham Ahmed. Part of Light Harness (see NOTICE).
# SPDX-License-Identifier: Apache-2.0
"""Light harness: stage gates for contract-driven agentic development.

Stages: Draft -> Initialize -> Plan -> (human approval) -> Build -> Review -> Done | Rework

The harness leaves nothing in the work repo. It runs from the plugin, and its state lives inside
git, outside the working tree, so it never reaches a commit, a branch or a pull request:
  * .tasks/<name>/              the task's git worktree on branch task/<name> (ignored through
                                .git/info/exclude, removed when the task is finished)
  * .tasks/<name>/.light-harness/   the task's live contract.md and config.json, and saved probes
                                copied out to probes/ when they run (ignored)
  * .tasks/<name>/.light-harness-base/  base-commit copies written by `baseline` (ignored)
  * refs/light-harness/tasks/<name>  the audit trail: one commit per gate event ("harness: ..."),
                                each holding the contract and gate records (and saved probes),
                                with a snapshot of the task's code as its second parent. Gates are recomputed from
                                this history, not from a side file.
  * refs/light-harness/done/<name>   the reviewed work of a finished task (for --from)
  * .git/light-harness/         repo defaults (the last task's config.json), scratch files and the
                                telemetry event log (telemetry/events.jsonl; see telemetry.py)
The task branch holds only the work itself: the agent's own commits of tests and code. A finished
task keeps its branch for you to merge or open a PR from. `uninstall` removes everything above.

Run `light-harness --help` (or `python3 <plugin>/scripts/harness.py --help`) for commands.
"""
from __future__ import annotations

import argparse
import ast
import atexit
import collections
import contextlib
import datetime as dt
import fnmatch
import functools
import hashlib
import hmac
import json
import math
import os
import posixpath
import re
import secrets
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import telemetry  # noqa: E402

__version__ = "2.4.0"
telemetry.VERSION = __version__

# All harness text is UTF-8 (contract, config, tool output). Never rely on the locale default:
# on Windows that is cp1252, which can't encode ✓/✗/→ and misreads UTF-8 files.
UTF8 = "utf-8"
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding=UTF8, errors="replace")

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = PLUGIN_ROOT / "template"
LIVE = ".light-harness"                      # per-task folder inside the task worktree (ignored)
STATE = "light-harness"                      # folder inside the git common dir
REF_TASKS, REF_DONE = "refs/light-harness/tasks/", "refs/light-harness/done/"
TASK_PREFIX = "task/"
EXCLUDE_BEGIN = "# >>> light-harness (local only, never committed)"
EXCLUDE_END = "# <<< light-harness"


def _toplevel(p: Path):
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=p, capture_output=True,
                           encoding=UTF8, errors="replace")
    except (OSError, NotADirectoryError):
        return None
    out = r.stdout.strip()
    return Path(out).resolve() if r.returncode == 0 and out else None


def _find_root() -> Path:
    """Default root: $HARNESS_ROOT, else the git checkout around the cwd (the main checkout or a
    task worktree), else $CLAUDE_PROJECT_DIR. Commands pick a task with --task <name> (set_root),
    and the guard hook picks the task that contains the edited file."""
    if os.environ.get("HARNESS_ROOT"):
        return Path(os.environ["HARNESS_ROOT"]).resolve()
    top = _toplevel(Path.cwd())
    if top:
        return top
    if os.environ.get("CLAUDE_PROJECT_DIR"):
        return Path(os.environ["CLAUDE_PROJECT_DIR"]).resolve()
    return Path.cwd().resolve()


def set_root(path: Path):
    """Point every command at one checkout (the main checkout or a task worktree)."""
    global ROOT, CONTRACT, CONFIG, JUNIT
    ROOT = Path(path).resolve()
    CONTRACT = ROOT / LIVE / "contract.md"
    CONFIG = ROOT / LIVE / "config.json"
    JUNIT = ROOT / LIVE / "junit.xml"


def is_task_checkout(d: Path) -> bool:
    return (d / ".git").is_file() and (d / LIVE / "contract.md").is_file()


def task_root_for(path: Path):
    """The task worktree that owns `path` (nearest checkout above it with a live contract), or None."""
    p = Path(path).resolve()
    for d in (p, *p.parents):
        if (d / ".git").exists():
            return d if is_task_checkout(d) else None
    return None


ROOT = CONTRACT = CONFIG = JUNIT = None  # set just below
TEL: dict = {}  # attributes of the running command's telemetry event (see main())
set_root(_find_root())
LAST_RESULTS: dict = {}  # test outcomes from the most recent run_tests()
LAST_FILES: dict = {}    # the junit `file` attribute of each of those tests, where the runner writes one

TRANSITIONS = {
    "Draft": {"Initialize"},
    "Initialize": {"Initialize", "Plan"},
    "Plan": {"Plan", "Initialize", "Build"},
    "Build": {"Build", "Plan", "Review"},
    "Rework": {"Build", "Plan"},
    "Review": set(),          # leaves Review only through `verdict`
    "Done": {"Initialize"},   # reopen with new scope
}
# Files in the work repo an agent must not change during a task (its own permissions and agents)
MACHINERY = [".claude/settings.json", ".claude/settings.local.json", ".claude/agents/**",
             ".claude/commands/**", ".claude/skills/**"]
OWNED_BLOCKS = ["approval", "redgate", "verify", "verdict", "status-log"]
BLOCKING_SEVERITIES = {"critical", "high", "medium"}

DEFAULT_CONFIG = {
    "test_cmd": ["python3", "-m", "pytest", "-q"],
    "junit_arg": "--junitxml={path}",
    "red_exit_codes": [1],
    "test_globs": ["tests/**", "test_*.py", "*_test.py", "*.test.*", "*.spec.*", "__tests__/**"],
    "protected_globs": ["conftest.py", "pytest.ini", "tox.ini", "setup.cfg",
                        "jest.config.*", "vitest.config.*", "samples/**"],
    "always_allowed": [".gitignore", "README.md"],
    "worktree_dir": ".tasks",
    "parallel": 3,          # accepted (1-4); since issue #37 sweepers and saved probes run one at a time
    "probe_timeout": 600,   # seconds before a saved probe counts as broken
    "suite_timeout": 3600,  # seconds before a suite run is killed and its gate fails (exit 124)
}
# Optional, with no default (so it is absent from DEFAULT_CONFIG): "test_cmd_files", the test command with a
# "{files}" argument. When set, the red gate runs only the task's own test files (issue #31; scoped_cmd).
# And "test_file_globs": which of those files the scoped red gate passes to the runner (#56; default: every
# code file under test_globs).
PARALLEL_MAX = 4


def parallel_limit(cfg: dict) -> int:
    """How many sweepers or probes run at once: the config's `parallel`, clamped to 1..PARALLEL_MAX."""
    v = cfg.get("parallel", DEFAULT_CONFIG["parallel"])
    if isinstance(v, bool) or not isinstance(v, int):
        return DEFAULT_CONFIG["parallel"]
    return max(1, min(PARALLEL_MAX, v))


def probe_workers(raw: dict | None = None) -> int:
    """How many saved probes run at once: always one (issue #37: sweeps never run in parallel, and a saved
    probe is a sweep's finding). `parallel` is still accepted in the config but fans nothing out."""
    return 1


def probe_timeout(cfg: dict) -> int:
    """Seconds a saved probe may run: the config's `probe_timeout` if it's a positive whole number."""
    v = cfg.get("probe_timeout", DEFAULT_CONFIG["probe_timeout"])
    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
        return DEFAULT_CONFIG["probe_timeout"]
    return v

# --- anti-gaming patterns ----------------------------------------------------
FAIL_PATTERNS = [
    (r"PYTEST_CURRENT_TEST", "detects the pytest runtime (behaves differently under test)"),
    (r"['\"]pytest['\"]\s+in\s+sys\.modules", "detects the pytest runtime"),
    (r"JEST_WORKER_ID|process\.env\.VITEST", "detects the JS test runtime"),
    (r"NODE_ENV\s*===?\s*['\"]test['\"]", "branches on NODE_ENV=test"),
    (r"@pytest\.mark\.(skip|skipif|xfail)|pytest\.(skip|xfail)\(", "skips/xfails tests"),
    (r"\b(it|test|describe)\.(skip|only|todo)\(|\bx(it|describe)\(", "skips or focuses JS tests"),
    (r"@unittest\.(skip|expectedFailure)", "skips unittest tests"),
]
WARN_PATTERNS = [
    (r"^\s*except\s*(Exception|BaseException)?\s*(as\s+\w+)?\s*:\s*(pass)?\s*$", "broad or silent exception handler"),
    (r"catch\s*(\(\s*\w*\s*\))?\s*\{\s*\}", "empty catch block"),
    (r"pragma:\s*no cover|istanbul ignore", "coverage exclusion"),
    (r"\bunittest\.mock\b|\bjest\.mock\(", "mocking library used in implementation code"),
]
# Implementation code must not be able to tell a probe run from a normal one. Probes get no marker in
# their environment (the base folder is an argument), so the code under test would have to name the
# harness or look at the process that started it. Checked in code files only, outside comments, so a
# config file that ignores .light-harness-base/ is fine.
CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".cts", ".rb", ".go", ".java", ".kt",
            ".cs", ".php", ".rs", ".sh", ".bash", ".ps1", ".pl", ".lua", ".swift", ".scala", ".c", ".cc", ".cpp", ".h"}
HARNESS_NAME = re.compile(r"(?<![A-Za-z0-9])light[-_]?harness(?![A-Za-z0-9])|\bLightHarness\b", re.I)
HARNESS_DIRS = re.compile(r"\.light-harness(?:-base)?(?![A-Za-z0-9])")  # task-only folders, never a domain term
PARENT_PEEK = re.compile(r"\bgetppid\b|/proc/|\bpsutil\b|\bparent_process\b|\bprocess\.ppid\b")


def code_gaming(path: str, lines: list[str], probes_saved: bool = True,
                waived: bool = False) -> tuple[list[str], list[str]]:
    """(failures, warnings) for implementation code that could tell it is being checked. Naming the
    harness's own folders fails (they exist only inside a task). Naming the harness is a warning until
    the task has saved probes, then a failure. A §10.3 deviation that lists the file (`waived`: a tool
    config that ignores the folders, a product named after the harness) keeps either a warning."""
    if Path(path).suffix.lower() not in CODE_EXT:
        return [], []
    code = [l for l in lines if not l.lstrip().startswith(("#", "//", "*", "/*", "--"))]
    fails, warns = [], []
    if any(HARNESS_DIRS.search(l) for l in code):
        (warns if waived else fails).append(
            f"Anti-gaming{' (review)' if waived else ''}: {path} names the harness's own folders (.light-harness-base/ "
            "or .light-harness/), which exist only inside a task, so it could behave differently while it is checked"
            + ("; declared in §10.3, reviewer must assess" if waived else
               "; if it only ignores them (a tool's config), declare the file in §10.3 with the reason"))
    elif any(HARNESS_NAME.search(l) for l in code):
        hard = probes_saved and not waived
        (fails if hard else warns).append(
            f"Anti-gaming{'' if hard else ' (review)'}: {path} names the harness, so it could tell a check apart"
            + ("; declared in §10.3, reviewer must assess" if waived else
               "; if it's a domain term, declare the file in §10.3 with the reason" if hard else ""))
    if any(PARENT_PEEK.search(l) for l in code):
        warns.append(f"Anti-gaming (review): {path} inspects its parent process; check it can't tell a probe run apart")
    return fails, warns


# --- small utilities ----------------------------------------------------------
def now() -> str:
    return dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")


def die(msg: str, code: int = 1):
    if str(msg).strip():
        TEL.setdefault("reason", str(msg).strip().splitlines()[0][:200])
    print(f"✗ {msg}", file=sys.stderr)
    sys.exit(code)


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG.exists():
        cfg.update(json.loads(CONFIG.read_text(encoding=UTF8)))
    return cfg


@functools.lru_cache(maxsize=512)
def _glob_forms(g: str) -> tuple:
    """A glob and its forms with any `**/` matching zero folders (#56), as in gitignore: fnmatch's `*`
    already crosses `/`, but `**/` alone would need at least one real folder there."""
    forms, todo = {g}, [g]
    while todo:
        cur = todo.pop()
        i = cur.find("**/")
        while i != -1:
            nxt = cur[:i] + cur[i + 3:]
            if nxt not in forms:
                forms.add(nxt)
                todo.append(nxt)
            i = cur.find("**/", i + 1)
    return tuple(sorted(forms))


def matches(path: str, globs: list[str]) -> bool:
    name = path.rsplit("/", 1)[-1]
    for g in globs:
        if "/" not in g and fnmatch.fnmatch(name, g):
            return True
        if any(fnmatch.fnmatch(path, f) for f in _glob_forms(g)):
            return True
    return False


def filled(s: str) -> bool:
    """True if text has content beyond <placeholders>."""
    s = re.sub(r"<[^>]*>", "", s)
    s = re.sub(r"\b(AC|BR|EX|R|RV)-\d+\b", "", s)  # bare IDs alone are not content
    return bool(s.strip(" \t-|*:`_()[],→>"))


# --- git ----------------------------------------------------------------------
def git(*args: str, check: bool = True, cwd: Path | None = None, input: str | None = None,
        env: dict | None = None):
    # Bytes in and out: in text mode on Windows, Python turns "\n" written to stdin into "\r\n",
    # and `git mktree` keeps that "\r" in file names. Output is decoded as before (UTF-8, CRLF -> LF).
    r = subprocess.run(["git", *args], cwd=cwd or ROOT, capture_output=True,
                       input=None if input is None else input.encode(UTF8), env=env)
    out = r.stdout.decode(UTF8, "replace").replace("\r\n", "\n")
    err = r.stderr.decode(UTF8, "replace").replace("\r\n", "\n")
    if check and r.returncode != 0:
        die(f"git {' '.join(args)} failed: {err}")
    return out


def hash_paths(paths: list[str], *flags: str, cwd: Path | None = None) -> dict[str, str]:
    """Blob id of each working-tree file (relative to cwd, default the checkout), as
    `git hash-object [flags]` computes it.
    Paths go on stdin: one argument each overflows Windows's 32,767-character command line in a
    repo with a few hundred test files. --stdin-paths C-unquotes a line that starts with '"' and
    splits on newlines, so those rare names (impossible on Windows) go one at a time."""
    odd = {f for f in paths if f.startswith('"') or "\n" in f or "\r" in f}
    plain = [f for f in paths if f not in odd]
    at = ("-C", str(cwd)) if cwd else ()  # git -C, not a working folder: see raw_tree (long paths)
    ids = dict(zip(plain, git(*at, "hash-object", *flags, "--stdin-paths",
                              input="".join(f + "\n" for f in plain)).split())) if plain else {}
    ids.update((f, git(*at, "hash-object", *flags, "--", f).strip()) for f in odd)
    return ids


def ident(cwd: Path | None = None) -> list[str]:
    if git("config", "user.name", check=False, cwd=cwd).strip() and \
       git("config", "user.email", check=False, cwd=cwd).strip():
        return []
    return ["-c", "user.name=light-harness", "-c", "user.email=harness@localhost"]


def ref_sha(ref: str, cwd: Path | None = None) -> str:
    return git("rev-parse", "--verify", "-q", f"{ref}^{{commit}}", check=False, cwd=cwd).strip()


def common_dir(cwd: Path | None = None) -> Path:
    out = git("rev-parse", "--git-common-dir", cwd=cwd).strip()
    p = Path(out)
    return (p if p.is_absolute() else (cwd or ROOT) / p).resolve()


def state_dir(create: bool = False) -> Path:
    d = common_dir() / STATE
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def worktrees(cwd: Path | None = None) -> list[dict]:
    """`git worktree list --porcelain` as dicts; the first entry is the main checkout."""
    items, cur = [], {}
    for line in git("worktree", "list", "--porcelain", cwd=cwd).splitlines() + [""]:
        if not line:
            if cur:
                items.append(cur)
            cur = {}
            continue
        k, _, v = line.partition(" ")
        cur[k] = v
    return items


def main_checkout() -> Path:
    return Path(worktrees()[0]["worktree"]).resolve()


def same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(str(Path(a).resolve())) == os.path.normcase(str(Path(b).resolve()))


def is_within(child: Path, parent: Path) -> bool:
    c, p = (os.path.normcase(str(Path(x).resolve())) for x in (child, parent))
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60].strip("-")
    if not s:
        die(f"can't make a task name from {name!r}; use letters or digits")
    return s


def task_worktree(slug: str):
    for w in worktrees():
        if w.get("branch") == f"refs/heads/{TASK_PREFIX}{slug}":
            return Path(w["worktree"]).resolve()
    return None


def tasks_in_progress() -> list[tuple[str, Path]]:
    out = []
    for w in worktrees():
        b = w.get("branch", "")
        if b.startswith(f"refs/heads/{TASK_PREFIX}") and is_task_checkout(Path(w["worktree"])):
            out.append((b[len("refs/heads/" + TASK_PREFIX):], Path(w["worktree"]).resolve()))
    return out


def task_slug():
    if not is_task_checkout(ROOT):
        return None
    b = git("rev-parse", "--abbrev-ref", "HEAD", check=False).strip()
    return b[len(TASK_PREFIX):] if b.startswith(TASK_PREFIX) else None


# --- telemetry (telemetry.py: local event log, opt-in engineer nickname, optional OTLP export) --
def quiet_common():
    """The git common dir, or None. Never dies: telemetry must not change a command's outcome."""
    try:
        out = git("rev-parse", "--git-common-dir", check=False).strip()
    except (OSError, ValueError):
        return None
    if not out:
        return None
    p = Path(out)
    return (p if p.is_absolute() else ROOT / p).resolve()


def quiet_slug():
    try:
        return task_slug()
    except (OSError, ValueError, SystemExit):
        return None


def emit(event: str, common=None, task=None, **attrs):
    common = common or quiet_common()
    if common:
        telemetry.emit(common, event, cwd=common, task=task or quiet_slug(), **attrs)


# --- the audit trail: refs/light-harness/tasks/<name> --------------------------
def state_ref(slug: str | None = None) -> str:
    slug = slug or task_slug()
    if not slug:
        die("not in a task; pass --task <name> (see `light-harness tasks`)")
    return REF_TASKS + slug


def worktree_tree(head: str | None = None) -> str:
    """The tree of the task worktree as it is now (tracked + untracked, honouring ignores), written
    with a scratch index so the branch, the index and the working tree are left untouched. The scratch
    index starts from HEAD, never from the real index, so index flags (assume-unchanged, skip-worktree)
    can't hide a changed file."""
    head = head or ref_sha("HEAD")
    idx = state_dir(create=True) / f"index-{os.getpid()}-{threading.get_ident()}"
    env = {**os.environ, "GIT_INDEX_FILE": str(idx)}
    try:
        git("read-tree", head, env=env)
        git("add", "-A", env=env)
        return git("write-tree", env=env).strip()
    finally:
        idx.unlink(missing_ok=True)


def snapshot() -> str:
    """A commit of the task worktree as it is now (see worktree_tree)."""
    head = ref_sha("HEAD")
    tree = worktree_tree(head)
    if tree == git("rev-parse", f"{head}^{{tree}}").strip():
        return head
    return git(*ident(), "commit-tree", tree, "-p", head, "-m", "light-harness: snapshot").strip()


def snap_of(state_sha: str) -> str:
    """The code snapshot recorded with a harness event (its second parent)."""
    return git("rev-parse", f"{state_sha}^2").strip()


def record(msg: str, extra: dict | None = None, slug: str | None = None, *, before_publish=None) -> str:
    """Append a harness event to the task's audit trail. The commit's tree holds the contract,
    the config and any gate records; its parents are the previous event and a code snapshot.
    Supplied blobs replace live reads. A pre-publication check may reject the event immediately before the ref moves."""
    ref = state_ref(slug)
    prev = ref_sha(ref)
    if not prev:
        empty = git("mktree", input="").strip()
        prev_new = git(*ident(), "commit-tree", empty, "-m", f"light-harness: audit trail for {ref}").strip()
    entries = {}
    if prev:
        for e in git("ls-tree", "-z", prev).split("\0"):
            if e:
                meta, _, name = e.partition("\t")
                name = name.rstrip("\r\n")  # entries written by 1.4.0 on Windows end in "\r"
                entries[name] = meta.split()[2]
    files = dict(extra or {})
    if "contract.md" not in files:
        files["contract.md"] = CONTRACT.read_text(encoding=UTF8)
    if "config.json" not in files and CONFIG.exists():
        files["config.json"] = CONFIG.read_text(encoding=UTF8)
    for name, content in files.items():
        if content is None:
            entries.pop(name, None)
        else:
            entries[name] = git("hash-object", "-w", "--stdin", input=content).strip()
    tree = git("mktree", input="".join(f"100644 blob {b}\t{n}\n" for n, b in sorted(entries.items()))).strip()
    sha = git(*ident(), "commit-tree", tree, "-p", prev or prev_new, "-p", snapshot(), "-m", msg).strip()
    if before_publish is not None:
        before_publish()
    git("update-ref", "-m", msg, ref, sha, prev or "0" * 40)
    return sha


def harness_log() -> list[tuple[int, str, str]]:
    """(index, sha, subject) for this task's harness events, newest first (index 0 = newest)."""
    slug = task_slug()
    if not slug or not ref_sha(REF_TASKS + slug):
        return []
    out = git("log", "--first-parent", "--format=%H%x09%s", REF_TASKS + slug, check=False)
    rows = []
    for i, line in enumerate(out.splitlines()):
        sha, _, subj = line.partition("\t")
        if subj.startswith("harness:"):
            rows.append((i, sha, subj))
    return rows


def latest(prefix: str):
    for row in harness_log():
        if row[2].startswith(prefix):
            return row
    return None


def state_file(sha: str, name: str) -> str:
    return git("show", f"{sha}:{name}", check=False)


def task_base_row():
    """The harness event the current task started from: `task-start`, or the task's own earlier
    `verdict pass` when a Done task was reopened. Once the plan is approved, the newest one older
    than the approval, so the task's own PASS verdict doesn't count."""
    pre_approval = get_status() in ("Draft", "Initialize", "Plan")
    appr = None if pre_approval else latest("harness: plan-approved")
    for row in harness_log():
        if appr and row[0] <= appr[0]:
            continue
        if row[2].startswith(("harness: task-start", "harness: verdict pass")):
            return row
    return None


def _baseline_at(sha: str, key: str = "passing"):
    raw = state_file(sha, "baseline.json")
    if not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if key == "where":
        where = data.get(key)
        return {n: f for n, f in where.items() if isinstance(f, str)} if isinstance(where, dict) else None
    if key != "passing" and key not in data:
        return None  # a baseline recorded before this key existed
    return set(data.get(key) or [])


def _baseline(key: str):
    base = task_base_row()
    for row in harness_log():
        if base and row[0] >= base[0]:
            break
        if row[2].startswith("harness: baseline"):
            return _baseline_at(row[1], key)
    return _baseline_at(base[1], key) if base else None


def baseline_tests():
    """Tests that passed before this task started (earlier tasks or existing code). They must
    keep passing, and are allowed to pass at the red gate. None if nothing was recorded."""
    return _baseline("passing")


def baseline_skipped():
    """Tests that were skipped before this task started (e.g. platform-specific skips, #56); the red
    gate lets them skip. None when the baseline doesn't list skips (an older baseline, or none)."""
    return _baseline("skipped")


def baseline_sources() -> dict:
    """The original report's repo-relative paths, when recorded with the baseline."""
    return _baseline("where") or {}


def task_test_files(cfg, base=None) -> list[str]:
    """Test files added or changed by this task (all test files when there is no task base)."""
    base = base if base is not None else task_base_row()
    tests = test_files(cfg)
    if not base:
        return tests
    changed = set(changed_files(snap_of(base[1])))
    return [f for f in tests if f in changed]


# Task-scoped sweeps (issue #37): the test-author's generated sweeps live in the task's own
# .light-harness/sweeps/ (ignored by git), so they never enter the tracked tree and no later task runs
# them. The red gate snapshots them into the audit trail; verify checks them byte for byte and runs them.
SWEEPS = f"{LIVE}/sweeps"
SWEEPS_RECORD = "sweeps.json"              # the sweep files' text, in the red-gate record


def _sweep_dir_files() -> list[str]:
    """Every regular file in the task's sweep folder (helpers too), as sorted ROOT-relative posix paths.
    Links and test-tool caches are left out."""
    top = ROOT / SWEEPS
    if not top.is_dir() or _is_link(top):
        return []
    out = []
    for d, dirs, files in os.walk(top):
        dirs[:] = sorted(x for x in dirs if x not in CACHE_DIRS and not _is_link(Path(d) / x))
        for f in files:
            p = Path(d) / f
            if p.is_file() and not p.is_symlink():
                out.append(p.relative_to(ROOT).as_posix())
    return sorted(out)


def task_sweep_files(cfg) -> list[str]:
    """The task's sweep tests: files in .light-harness/sweeps/ whose path inside that folder matches
    test_globs (other files there are helpers: snapshotted with the sweeps, not run)."""
    pre = SWEEPS + "/"
    return [f for f in _sweep_dir_files() if matches(f[len(pre):], cfg["test_globs"])]


def sweep_snapshot() -> dict[str, str]:
    """{path: sha256 of its raw bytes} for every file in the sweep folder."""
    return {f: hashlib.sha256((ROOT / f).read_bytes()).hexdigest() for f in _sweep_dir_files()}


# Path listings use -z: without it git C-quotes a name with non-ASCII bytes (core.quotepath, on by default),
# and `"tests/t\303\251st.py"` would match no glob and be no test file at all.
def untracked_files() -> list[str]:
    return [f for f in git("ls-files", "-z", "--others", "--exclude-standard").split("\0") if f]


def changed_files(base: str) -> list[str]:
    tracked = git("diff", "--name-only", "-z", base).split("\0")
    return sorted({f for f in tracked + untracked_files() if f})


def all_files() -> list[str]:
    return [f for f in git("ls-files", "-z", "-co", "--exclude-standard").split("\0") if f]


def added_lines(base: str, path: str) -> list[str]:
    if path in untracked_files():
        try:
            return (ROOT / path).read_text(encoding=UTF8, errors="ignore").splitlines()
        except (IsADirectoryError, FileNotFoundError):
            return []
    diff = git("diff", "-U0", base, "--", path)
    return [l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]


# --- contract parsing ---------------------------------------------------------
def contract() -> str:
    if not CONTRACT.exists():
        names = ", ".join(s for s, _ in tasks_in_progress()) or "none"
        die(f"no task contract here ({ROOT}). Pass --task <name> (in progress: {names}), "
            "or start one with `light-harness start-task <name>`.")
    return CONTRACT.read_text(encoding=UTF8)


def block_span(text: str, name: str):
    return re.search(rf"<!-- harness:{re.escape(name)} -->\n?(.*?)<!-- /harness:{re.escape(name)} -->",
                     text, re.S)


PLAN_BLOCKS = {"goal", "rules", "examples", "acs", "risks", "impact", "scope", "steps", "test-strategy"}


def block(name: str, text: str | None = None) -> str:
    text = text if text is not None else contract()
    if name in PLAN_BLOCKS:
        # Read §1–§8 only from the plan block, the part the plan hash covers. Otherwise a copy of a
        # marker placed elsewhere (say, above the plan) would be parsed instead of what was approved.
        text = block("plan", text)
    m = block_span(text, name)
    return m.group(1) if m else ""


def set_block(name: str, body: str):
    text = contract()
    m = block_span(text, name)
    if not m:
        die(f"contract.md is missing the harness:{name} block")
    new = text[:m.start(1)] + body.rstrip() + "\n" + text[m.end(1):]
    CONTRACT.write_text(new, encoding=UTF8)


def get_status(text: str | None = None) -> str:
    if text is None and not CONTRACT.exists():
        return "Draft"
    m = re.search(r"^Status:\s*(\S+)", text if text is not None else contract(), re.M)
    return m.group(1) if m else "Draft"


def write_status(new: str, note: str = ""):
    text = contract()
    old = get_status(text)
    text = re.sub(r"^Status:\s*\S+", f"Status: {new}", text, count=1, flags=re.M)
    CONTRACT.write_text(text, encoding=UTF8)
    log = block("status-log").rstrip()
    entry = f"- {now()}: {old} → {new}" + (f" ({note})" if note else "")
    set_block("status-log", (log + "\n" if log else "") + entry)
    if old != new:
        emit("stage", **{"from": old, "to": new})


def plan_hash(text: str | None = None) -> str:
    body = block("plan", text)
    norm = "\n".join(l.rstrip() for l in body.strip().splitlines())
    return hashlib.sha256(norm.encode()).hexdigest()[:16]


def list_items(name: str, text: str | None = None) -> list[str]:
    items = []
    for line in block(name, text).splitlines():
        m = re.match(r"\s*(?:[-*]|\d+\.)\s+(.*)", line)
        if m and filled(m.group(1)):
            items.append(m.group(1).strip())
    return items


def table_rows(name: str, text: str | None = None) -> list[list[str]]:
    rows = []
    for line in block(name, text).splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        rows.append(cells)
    rows = rows[1:]  # drop header
    return [r for r in rows if any(filled(c) for c in r[1:])]


def acs(text: str | None = None) -> dict[str, str]:
    out = {}
    for item in list_items("acs", text):
        m = re.match(r"(AC-\d+)\s*[:\-–]\s*(.+)", item)
        if m and filled(m.group(2)):
            out[m.group(1)] = m.group(2)
    return out


def scope_globs(text: str | None = None) -> list[str]:
    return [g for g in ((i.strip("` ").split() or [""])[0].strip("`") for i in list_items("scope", text)) if g]


# A path in each kind of MACHINERY, to tell which kinds a §8.1 entry such as `.claude/*` covers
# (fnmatch's * crosses "/", so that one covers them all).
MACHINERY_KINDS = {".claude/settings.json": "settings.json", ".claude/settings.local.json": "settings.local.json",
                   ".claude/agents/x/y.md": "every agent", ".claude/commands/x/y.md": "every command",
                   ".claude/skills/x/y.md": "every skill"}


def machinery_kinds(glob: str) -> list[str]:
    return [kind for path, kind in MACHINERY_KINDS.items() if fnmatch.fnmatch(path, glob)]


def approved_machinery(text: str | None = None) -> list[str]:
    """§8.1 entries that name agent machinery under .claude/ explicitly. Only these let a task change
    MACHINERY files: a broad entry such as `**` never does, so the approver sees exactly what's allowed."""
    return [g for g in scope_globs(text)
            if g.startswith(".claude/") and (matches(g, MACHINERY) or machinery_kinds(g))]


def machinery_allowed(path: str, text: str | None = None) -> bool:
    return matches(path, MACHINERY) and matches(path, approved_machinery(text))


def deviation_paths(text: str | None = None) -> list[str]:
    return [re.split(r"\s+[—–-]+\s+|\s*:\s+", i.strip("` "), maxsplit=1)[0].strip("` ")
            for i in list_items("deviations", text)]


# --- rules over an input space: kinds, sweeps, oracles, probes, issue classes ---------------------
# A business rule is an Example rule (the default), an Invariant (a property of every input) or a
# Preservation rule (outcomes unchanged from the base commit, apart from listed changes). The last two
# cover an open-ended input space. A plan can opt a rule in to additional generated coverage.
RULE_KINDS = {"example": "Example", "invariant": "Invariant", "preservation": "Preservation"}
SPACE_KINDS = ("Invariant", "Preservation")
RULE_FIELDS = {"input space": "Input space", "oracle": "Oracle", "unacceptable failure": "Unacceptable failure",
               "allowed changes": "Allowed changes"}
_BULLET = re.compile(r"^([ \t]*)(?:[-*+]|\d+[.)])\s+(.*)$")
_EMPH = r"(?:\*\*|__|\*|_|`)?"
_RULE_ID = re.compile(rf"{_EMPH}(BR-\d+){_EMPH}\s*(.*)$")
_TAG = re.compile(rf"{_EMPH}([\[(])([^\])\n]*)[\])]{_EMPH}\s*")
_FIELD = re.compile(r"(input space|otherwise|oracle|unacceptable failure(?: direction)?|allowed changes?|fail[- ]?safe)\s*:\s*(.*)",
                    re.I)
# The `critical` modifier on a tagged rule (#22): the kind and `critical`, comma-separated, either order.
SPACE_KIND_WORDS = ("invariant", "preservation")
_CRITICAL_TAG = re.compile(r"(?:critical\s*,\s*([a-z]+)|([a-z]+)\s*,\s*critical)")
_HINT = re.compile(r"\b(every|for all|all inputs|any input|unchanged|keeps? (?:their|its|the same) "
                   r"(?:outcomes?|results?|output|behaviou?r)|existing (?:outcomes?|behaviou?r|results?)|"
                   r"regardless of|never (?:lets?|allows?))\b", re.I)


def _indent(s: str) -> int:
    return len(s.expandtabs(4))


def _tag_kind(bracket: str, raw: str, before_sep: bool):
    """The kind a bracketed or parenthesised tag names; the tag as written when it tries to name a kind
    but isn't exactly one (so the plan gate reports it instead of the rule silently becoming an
    Example); None when it is prose, such as `(see EX-2)` or `[Admin] users …` after the colon."""
    word = raw.strip().strip("*_` ").lower()
    if word in RULE_KINDS:
        return RULE_KINDS[word]
    m = _CRITICAL_TAG.fullmatch(word)  # `[Invariant, critical]` / `[critical, Preservation]` (#22)
    if m and (m.group(1) or m.group(2)) in SPACE_KIND_WORDS:
        return RULE_KINDS[m.group(1) or m.group(2)]
    if re.search(r"invariant|preserv", word) or (before_sep and bracket == "[" and re.fullmatch(r"[A-Za-z-]+", word)):
        return raw.strip()
    return None


def _rule_head(body: str):
    """(id, kind, text) for a rule line such as `BR-2 [Preservation]: …`, `**BR-2** (Invariant) …` or
    `BR-2: [Preservation] …`; None if the line doesn't start with a BR id."""
    m = _RULE_ID.match(body)
    if not m:
        return None
    rest, kind = m.group(2), None
    for before_sep in (True, False):
        t = _TAG.match(rest)
        if t and kind is None and not rest[t.end(2) + 1:].startswith("(") and \
                (k := _tag_kind(t.group(1), t.group(2), before_sep)) is not None:  # not a [markdown](link)
            kind, rest = k, rest[t.end():]
        if before_sep:
            rest = re.sub(r"^[:\-–—]\s*", "", rest)
    return m.group(1), kind or "Example", rest.strip()


# A rules-block line that names a kind where a tag would go (before the rule's colon, or wrapped on its
# own in brackets, braces, angle brackets, backticks or emphasis) must be read as that kind.
_KIND_WORD = re.compile(r"\b(invariants?|preservation)\b", re.I)
_KIND_WRAPPED = re.compile(r"[\[({<`*_]\s*(invariants?|preservation)\s*[\])}>`*_]", re.I)


def _parse_rules(text: str | None):
    """(specs, problems) for §2. Problems: duplicate ids, and lines that name a kind but don't parse as a
    rule of that kind (`- BR-2 {Preservation}: …`, `### BR-2 [Invariant]`, `Preservation BR-2: …`), so a
    spelling the parser doesn't know fails closed instead of quietly becoming an Example rule."""
    specs, probs, cur, cur_ind = {}, [], None, 0
    for line in block("rules", text).splitlines():
        m = _BULLET.match(line)
        head = _rule_head(m.group(2).strip()) if m else None
        if m and head and (cur is None or _indent(m.group(1)) <= cur_ind):
            br, kind, rest = head
            if br in specs:
                probs.append(f"{br} is defined twice in §2; give each rule its own id")
            after_id = _RULE_ID.match(m.group(2).strip()).group(2)
            tag = _TAG.match(after_id) or _TAG.match(re.sub(r"^[:\-–—]\s*", "", after_id))
            critical = bool(tag and kind in SPACE_KINDS and _CRITICAL_TAG.fullmatch(tag.group(2).strip().strip("*_` ").lower()))
            cur, cur_ind = {"kind": kind, "text": rest, "fields": {}, "critical": critical}, _indent(m.group(1))
            specs[br] = cur
            if kind == "Example" and re.search(r"\bBR-\d+", line) and (
                    _KIND_WORD.search(line.split(":", 1)[0]) or _KIND_WRAPPED.search(line)):
                probs.append(f"{br}: its line names a rule kind but isn't read as one ({line.strip()[:60]!r}). "
                             "Write it as `- BR-n [Preservation]: …` or `- BR-n [Invariant]: …`, or reword it.")
            continue
        f = _FIELD.match(m.group(2).strip()) if m else None
        if f and cur is not None and _indent(m.group(1)) > cur_ind:
            # a field's value may be just ids ("Allowed changes: EX-3, EX-4"), unlike filled()'s content
            if re.sub(r"<[^>]*>", "", f.group(2)).strip(" \t-|*:`_()[],→>"):
                key = f.group(1).lower()
                if key.startswith("fail"):
                    key = "fail-safe"
                elif key != "otherwise":
                    key = next(k for k in RULE_FIELDS if key.startswith(k.split()[0]))
                if key in ("input space", "otherwise") and key in cur["fields"]:
                    probs.append(f"{br}: define {f.group(1)} only once")
                cur["fields"][key] = f.group(2).strip()
            continue
        if re.search(r"\bBR-\d+", line) and (_KIND_WORD.search(line.split(":", 1)[0]) or _KIND_WRAPPED.search(line)):
            probs.append(f"a line in §2 names a rule kind but isn't read as a rule ({line.strip()[:60]!r}). "
                         "Write it as a bullet: `- BR-n [Preservation]: …` or `- BR-n [Invariant]: …`.")
    return specs, probs


def rule_specs(text: str | None = None) -> dict:
    """{BR id: {"kind", "text", "fields"}} from §2. A rule is `- BR-n [Kind]: text`; its fields are
    more-indented sub-bullets (`- Oracle: …`). No tag means Example; a tag that tries to name a kind but
    isn't one is kept as written, so the plan gate reports it."""
    return _parse_rules(text)[0]


def scope_plan_problems(text: str) -> list[str]:
    """New approvals define supported inputs and a safe fallback for each open-ended rule."""
    problems = []
    for br, spec in rule_specs(text).items():
        if spec["kind"] not in SPACE_KINDS:
            continue
        for key, label in (("input space", "supported Input space"), ("otherwise", "Otherwise")):
            if not filled(spec["fields"].get(key, "")):
                problems.append(f"{br}: state {label}: under the rule (supported inputs and safe fallback)")
    return problems


def sweep_entries(text: str | None, br: str) -> list[str]:
    """§8.4 bullets that hold `[sweep]` and the rule's id, each with its more-indented sub-lines."""
    strategy = block("test-strategy", text)
    lines, out = strategy.splitlines(), []
    legacy = _SWEEP_POLICY not in strategy
    for i, line in enumerate(lines):
        m = _BULLET.match(line)
        if not m or "[sweep]" not in line:
            continue
        named = _SWEEP_TAG.match(m[2])
        if legacy:
            if not re.search(rf"\b{re.escape(br)}\b", line):
                continue
        elif not named or named[1] != br:
            continue
        ind, chunk = _indent(m.group(1)), [line]
        for nxt in lines[i + 1:]:
            if nxt.strip() and _indent(nxt[:len(nxt) - len(nxt.lstrip())]) <= ind:
                break
            chunk.append(nxt)
        out.append("\n".join(chunk))
    return out


_SWEEP_FIELDS = ("generator", "supported inputs", "fallback", "oracle", "stage", "budget (seconds)")
_SWEEP_FIELD = re.compile(r"^\s*[-*+]\s+(" + "|".join(map(re.escape, _SWEEP_FIELDS)) + r"):\s*(.*)$", re.I)
_SWEEP_TAG = re.compile(r"\b(BR-\d+)\s+\[sweep\]")
_SWEEP_STAGES = ("Build", "Review")
_SWEEP_POLICY = "<!-- sweep-policy: opt-in -->"


def _sweep_fields(entry: str) -> dict:
    fields = {}
    for line in entry.splitlines()[1:]:
        match = _SWEEP_FIELD.fullmatch(line)
        if match:
            key, value = match.groups()
            key = key.lower()
            fields[key] = value.strip() if key not in fields and filled(value) else ""
    return fields


def _staged_sweeps(text: str | None) -> dict[str, tuple[str, int]]:
    """Approved exploratory rules, with the first stage to run and the per-rule runtime limit."""
    strategy = block("test-strategy", text)
    if _SWEEP_POLICY not in strategy:
        return {}
    schedule = {}
    for line in strategy.splitlines():
        bullet = _BULLET.match(line)
        if not bullet or not (head := _SWEEP_TAG.match(bullet[2])):
            continue
        br = head[1]
        entries = sweep_entries(text, br)
        if len(entries) != 1 or IN_SUITE in entries[0].splitlines()[0]:
            continue
        fields = _sweep_fields(entries[0])
        stage, raw = fields.get("stage"), fields.get("budget (seconds)", "")
        try:
            budget = int(raw) if re.fullmatch(r"[0-9]+", raw) else 0
        except ValueError:  # the interpreter may limit excessively long integer literals
            budget = 0
        if all(fields.get(key) for key in _SWEEP_FIELDS) and stage in _SWEEP_STAGES and budget > 0:
            schedule[br] = (stage, budget)
    return schedule


def sweep_plan_problems(text: str | None = None) -> list[str]:
    """Validate input-space rules and any generated coverage the plan opts in to."""
    specs, probs = _parse_rules(text)
    strategy = block("test-strategy", text)
    modern = _SWEEP_POLICY in strategy
    legacy_approval = not modern and "[sweep]" in strategy and ROOT is not None and approval_state(text)[0]
    staged = _staged_sweeps(text)
    for line in strategy.splitlines():
        bullet = _BULLET.match(line)
        if legacy_approval or not bullet or "[sweep]" not in bullet[2]:
            continue
        head = _SWEEP_TAG.match(bullet[2])
        if not head or specs.get(head[1], {}).get("kind") not in SPACE_KINDS:
            probs.append("§8.4: start each sweep entry with `BR-n [sweep]` naming an Invariant or Preservation rule: "
                         + bullet[2])
    for br, s in specs.items():
        kind = s["kind"]
        if kind not in RULE_KINDS.values():
            probs.append(f"{br} has an unknown kind [{kind}]: use [Invariant] or [Preservation], or no tag for an Example rule")
            continue
        if kind not in SPACE_KINDS:
            continue
        miss = [name for key, name in RULE_FIELDS.items() if key not in s["fields"]]
        if miss:
            probs.append(f"{br} [{kind}] doesn't state: {', '.join(miss)} (indented sub-bullets under the rule, "
                         f"e.g. `  - {miss[0]}: …`; Allowed changes may be `none`)")
        entries = sweep_entries(text, br)
        if not entries:
            continue
        exploratory = [e for e in entries if IN_SUITE not in e.splitlines()[0]]
        if not exploratory and not modern and not legacy_approval:
            probs.append(f"{br}: add `{_SWEEP_POLICY}` inside the §8.4 test strategy block for a new sweep")
            continue
        if exploratory and br not in staged and not legacy_approval:
            if len(entries) != 1:
                probs.append(f"{br}: use one §8.4 [sweep] entry per rule for an exploratory sweep")
            else:
                fields = _sweep_fields(exploratory[0])
                missing = [key for key in _SWEEP_FIELDS if not fields.get(key)]
                if missing:
                    probs.append(f"{br}: its §8.4 [sweep] entry needs these sub-bullets: {', '.join(missing)}")
                elif not modern:
                    probs.append(f"{br}: add `{_SWEEP_POLICY}` inside the §8.4 test strategy block for a new sweep")
                else:
                    probs.append(f"{br}: its §8.4 [sweep] entry needs Stage: Build or Review and a positive "
                                 "whole-number Budget (seconds)")
            continue
        def named(key: str, s: str):  # the key with a value after it, not a bare `oracle:`
            return re.search(rf"\b{key}\s*:[ \t]*[^\s<]", s, re.I)
        if not any(named("generator", e) and named("oracle", e) for e in entries):
            have = "\n".join(entries)
            need = [w for w in ("generator", "oracle") if not named(w, have)] or ["generator", "oracle"]
            probs.append(f"{br}: its §8.4 [sweep] entry names no {' and no '.join(w + ':' for w in need)} "
                         "(on the entry's line or its sub-bullets)")
    return probs


def rule_hints(text: str | None = None) -> list[str]:
    """Untagged rules whose wording suggests they hold for every input (a warning, not a failure)."""
    out = []
    for br, s in rule_specs(text).items():
        m = _HINT.search(s["text"]) if s["kind"] == "Example" else None
        if m:
            out.append(f"{br} reads like a rule over an input space ({m.group(0)!r}). If it holds for every input, "
                       "tag it [Invariant] or [Preservation] with its input space and oracle; otherwise ignore this.")
    return out


def sweep_tag_lines(src: str) -> list[str]:
    """Lines holding a `[sweep]` tag, leaving out comments (a TODO doesn't count as a sweep)."""
    return [l for l in src.splitlines() if "[sweep]" in l and not l.lstrip().startswith(("#", "//"))]


def missing_sweeps(text: str | None, tests_text: str, *, tracked_text: str | None = None) -> list[str]:
    """Rules with a planned §8.4 sweep but no matching sweep tag in the tests."""
    tagged = sweep_tag_lines(tests_text)
    if _SWEEP_POLICY in block("test-strategy", text):
        all_ids = {br for line in tagged for br in _SWEEP_TAG.findall(line)}
        tracked_ids = (all_ids if tracked_text is None else
                       {br for line in sweep_tag_lines(tracked_text) for br in _SWEEP_TAG.findall(line)})
        keep = in_suite_rules(text)
        return [br for br, spec in rule_specs(text).items() if spec["kind"] in SPACE_KINDS and sweep_entries(text, br)
                and br not in (tracked_ids if br in keep else all_ids)]
    return [br for br, s in rule_specs(text).items() if s["kind"] in SPACE_KINDS
            and sweep_entries(text, br)
            and not any(re.search(rf"\b{re.escape(br)}\b", l) for l in tagged)]


IN_SUITE = "[in-suite]"                    # a §8.4 sweep entry kept in the tracked suite (a cheap sweep)


def in_suite_rules(text: str | None) -> set:
    """Rules whose §8.4 sweep entry is marked `[in-suite]` on its bullet line: a cheap sweep the plan keeps in
    the tracked suite instead of the task's sweep folder (issue #37, rule 5)."""
    return {br for br, s in rule_specs(text).items() if s["kind"] in SPACE_KINDS
            and any(IN_SUITE in e.splitlines()[0] for e in sweep_entries(text, br))}


def task_added_text(files, base=None) -> dict:
    """{file: the lines this task added to it}, from the diff against the task's base, following renames (the
    whole file when there is no task base, or for a file git doesn't track yet)."""
    base = base if base is not None else task_base_row()
    renamed = {}
    if base:  # a file renamed since the base (with or without edits): diff it against its old path
        fields = git("diff", "-M", "--name-status", "-z", snap_of(base[1])).split("\0")
        i = 0
        while i < len(fields):
            st = fields[i]
            if st.startswith(("R", "C")) and i + 2 < len(fields):
                renamed[fields[i + 2]] = fields[i + 1]
                i += 3
            else:
                i += 2
    out = {}
    for f in files:
        if not (ROOT / f).is_file():
            continue
        if not base:
            out[f] = (ROOT / f).read_text(encoding=UTF8, errors="ignore")
        elif f in renamed:
            diff = git("diff", "-U0", "-M", snap_of(base[1]), "--", renamed[f], f)
            out[f] = "\n".join(l[1:] for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
        else:
            out[f] = "\n".join(added_lines(snap_of(base[1]), f))
    return out


def tracked_sweep_tags(text: str | None, files: dict) -> list[tuple[str, str]]:
    """(file, rule) for each `BR-n [sweep]` tag of this contract's input-space rules in tracked test files,
    leaving out rules whose §8.4 entry is `[in-suite]`. `files` maps each file to the text to scan: the lines
    this task added (task_added_text), so an earlier task's tag in a file this task edits isn't counted."""
    keep = in_suite_rules(text)
    brs = [br for br, s in rule_specs(text).items() if s["kind"] in SPACE_KINDS and br not in keep]
    exact = _SWEEP_POLICY in block("test-strategy", text)
    out = []
    for f, src in files.items():
        lines = sweep_tag_lines(src)
        tags = {br for line in lines for br in _SWEEP_TAG.findall(line)} if exact else {
            br for br in brs if any(re.search(rf"\b{re.escape(br)}\b", line) for line in lines)}
        out.extend((f, br) for br in brs if br in tags)
    return out


def sweep_test_names(files: dict, brs, *, exact: bool = False) -> set:
    """(module, name) of each test whose own chunk carries `<BR> [sweep]` for one of `brs`: the test file's
    dotted module path (`tests/test_x.py` → `tests.test_x`) with its Python test function names, and
    with the titles of its it()/test() calls."""
    names, brs = set(), set(brs)
    for path, src in files.items():
        module = re.sub(r"\.[^./]+$", "", path).replace("/", ".")
        if exact and path.endswith(".py"):
            try:
                pending = [(module, node) for node in ast.parse(src).body]
            except SyntaxError:
                continue
            while pending:
                qualifier, node = pending.pop()
                if isinstance(node, ast.ClassDef):
                    pending.extend((f"{qualifier}.{node.name}", child) for child in node.body)
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"):
                    if brs.intersection(_SWEEP_TAG.findall(ast.get_docstring(node) or "")):
                        names.add((qualifier, node.name))
            continue
        for chunk in test_chunks(src):
            tags = sweep_tag_lines(chunk)
            matching = (any(brs.intersection(_SWEEP_TAG.findall(line)) for line in tags) if exact else
                        any(re.search(rf"\b{re.escape(b)}\b", line) for line in tags for b in brs))
            if matching:
                names.update((module, n) for n in re.findall(r"def\s+(test\w*)", chunk))
                names.update((module, re.sub(r"\\(['\"`\\])", r"\1", title))
                             for _, title in re.findall(
                                 r"\b(?:it|test)(?:\.\w+)?\s*\(\s*(['\"`])((?:\\.|(?:(?!\1).))*)\1",
                                 chunk, re.S))
    return names


def _sweep_batches(schedule: dict, files: dict) -> tuple[dict, list[str]]:
    """Bind runnable locked files to rules. A file gets exactly one stage and budget."""
    batches = {br: {} for br in schedule}
    problems, owners = [], {}
    for path, src in files.items():
        rules = {br for line in sweep_tag_lines(src) for br in _SWEEP_TAG.findall(line)}
        br = next(iter(rules)) if len(rules) == 1 else None
        names = sweep_test_names({path: src}, [br], exact=True) if br in schedule else set()
        if not names:
            problems.append(f"{path}: expected tests tagged for exactly one approved exploratory sweep rule")
            continue
        batches[br][path] = src
        for module, name in sorted(names):
            # Some reporters omit package prefixes. Such results must still identify one test.
            identifier = (module.rsplit(".", 1)[-1], name) if "[sweep]" not in name else ("", name)
            previous = owners.setdefault(identifier, path)
            if previous != path:
                problems.append(f"{path}: sweep test {name} shares a report identifier with {previous}")
    problems.extend(f"{br}: no generated sweep test file tagged `{br} [sweep]`" for br, files in batches.items()
                    if not files)
    return batches, problems


def _sweep_result_problems(br: str, files: dict, results: dict) -> list[str]:
    names = sweep_test_names(files, [br], exact=True)
    passing = [(test.partition("::")[0].lstrip("."), test.partition("::")[2])
               for test, outcome in results.items() if outcome == "passed"]
    titles = {title for _, title in passing}
    return [f"{br}: {name} did not report a passing result"
            for module, name in sorted(names)
            if not (name in titles if "[sweep]" in name else
                    any(cls and (module.lstrip(".") == cls or module.endswith("." + cls))
                        and name == title.partition("[")[0] for cls, title in passing))]


def _in_suite_result_problems(text: str | None, files: dict, results: dict) -> list[str]:
    """Require each planned in-suite sweep to identify a tagged test with a passing suite result."""
    rules = in_suite_rules(text)
    if not rules:
        return []
    def same_file(expected: str, reported: str) -> bool:
        expected = Path(expected.replace("\\", "/")).as_posix()
        actual = Path(reported).resolve() if Path(reported).is_absolute() else (ROOT / reported).resolve()
        try:
            reported = actual.relative_to(ROOT.resolve()).as_posix()
        except ValueError:
            return False
        return reported == expected

    def same_module(module: str, classname: str, source: str | None) -> bool:
        raw = classname.replace("\\", "/")
        if "/" in raw or Path(classname).is_absolute():
            match = re.match(r"^(.*?\.(?:mjs|cjs|js|jsx|ts|tsx|py))(?:\.(.*))?$", raw, re.I)
            if not match or not source:
                return False
            reported = match[1]
            if Path(reported).is_absolute():
                try:
                    reported = Path(reported).resolve().relative_to(ROOT.resolve()).as_posix()
                except ValueError:
                    return False
            else:
                reported = Path(reported).as_posix()
                while reported.startswith("./"):
                    reported = reported[2:]
            source = Path(source.replace("\\", "/")).as_posix()
            file_module = re.sub(r"\.[^./]+$", "", source).replace("/", ".")
            class_suffix = module[len(file_module):].lstrip(".") if module.startswith(file_module + ".") else ""
            return reported == source and (match[2] or "").lstrip(".") == class_suffix
        raw = re.sub(r"\.(?:mjs|cjs|js|jsx|ts|tsx|py)$", "", raw, flags=re.I)
        expected = module.lstrip(".")
        reported = raw.lstrip(".")
        # pytest's --rootdir can shorten module identities (for example,
        # tests.test_shape -> test_shape). Accept that only when the shortened
        # identity maps to this planned source module.
        return expected == reported or expected.endswith("." + reported)

    problems = []
    for br in sorted(rules):
        planned = sweep_test_names(files, [br], exact=_SWEEP_POLICY in block("test-strategy", text))
        if not planned:
            problems.append(f"{br}: [in-suite] has no tagged test in the suite results")
            continue
        for module, name in sorted(planned):
            source = next((path for path in files if
                           re.sub(r"\.[^./]+$", "", path).replace("/", ".") == module), None)
            if source is None and module:
                source = next((path for path in files if path.endswith(".py") and
                               module.startswith(re.sub(r"\.[^./]+$", "", path).replace("/", ".") + ".")),
                              None)
            passed = False
            for test, outcome in results.items():
                if outcome != "passed":
                    continue
                classname, _, title = test.partition("::")
                title_match = name == title if "[sweep]" in name else name == title.partition("[")[0]
                if not title_match:
                    continue
                reported_file = LAST_FILES.get(test)
                if reported_file:
                    origin_match = bool(source and same_file(source, reported_file)
                                        and classname and same_module(module, classname, source))
                else:
                    origin_match = bool(source and classname and same_module(module, classname, source))
                if origin_match:
                    passed = True
                    break
            if not passed:
                problems.append(f"{br}: {name} did not report a passing suite result")
    return problems


def is_tagged_sweep(junit_name: str, names: set) -> bool:
    """A reported test (`module[.Class]::test[params]`) that is one of the tagged sweeps: the same
    function in the same module, or, for JS, a title that itself holds the tag. The test's own name
    must say `sweep`; a module or class name doesn't count."""
    cls, _, leaf = junit_name.rpartition("::")
    leaf = leaf.split("[")[0] if "[sweep]" not in leaf else leaf
    for module, name in names:
        if "[sweep]" in name:  # a JS title holding the tag itself: a copy elsewhere is tagged too
            if name in junit_name:
                return True
        elif name == leaf and re.search(r"sweep", leaf, re.I):
            # the module, optionally followed by a Test class; a rootdir below the task folder drops the
            # module path's leading folders (tests.test_g for backend/tests/test_g.py)
            mod = re.sub(r"\.Test\w*$", "", cls)
            if mod == module or module.endswith("." + mod):
                return True
    return False


# Base-commit copies ("light-harness baseline"): the files, plus their local imports, as they were at
# the task's base, side by side with the new code. Never committed (local exclude), never edited by
# agents (guard), always rewritten from git.
BASE_DIR = ".light-harness-base"
JS_EXT = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".cts")
_PY_IMPORT = re.compile(r"^[ \t]*import[ \t]+([\w.]+(?:[ \t]+as[ \t]+\w+)?(?:[ \t]*,[ \t]*[\w.]+(?:[ \t]+as[ \t]+\w+)?)*)", re.M)
_PY_FROM = re.compile(r"^[ \t]*from[ \t]+(\.*)([\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n#]+)", re.M)
_JS_SPEC = re.compile(r"""(?:\bfrom|\bimport|\brequire)\s*\(?\s*['"](\.{1,2}/[^'"\n]+)['"]""")


def _py_imports(path: str, src: str, exists) -> list[str]:
    here = posixpath.dirname(path)
    roots, d = [], here  # absolute imports: the repo root and every folder above the file (src layouts)
    while d:
        roots.append(d)
        d = posixpath.dirname(d)
    roots.append("")

    def mod(dotted: str, base: str) -> list[str]:
        stem = posixpath.join(base, *[p for p in dotted.split(".") if p]) if (base or dotted) else ""
        return [c for c in (stem + ".py", posixpath.join(stem, "__init__.py")) if stem and c in exists]

    out = []
    for m in _PY_IMPORT.finditer(src):
        for name in m.group(1).split(","):
            parts = name.split()[0].split(".")
            for base in roots:
                for i in range(1, len(parts) + 1):
                    out += mod(".".join(parts[:i]), base)
    for m in _PY_FROM.finditer(src):
        dots, dotted, names = m.groups()
        bases = [here] if dots else roots
        if dots:
            for _ in range(len(dots) - 1):
                bases = [posixpath.dirname(bases[0])]
        parts = [p for p in dotted.split(".") if p]
        for base in bases:
            for i in range(1, len(parts) + 1):
                out += mod(".".join(parts[:i]), base)
            pkg = posixpath.join(base, *parts) if (base or parts) else ""
            for n in re.split(r"[\s,()]+", names):
                n = n.strip()
                if n and n != "*" and n != "as" and re.fullmatch(r"\w+", n):
                    out += mod(n, pkg)
    return out


def _js_imports(path: str, src: str, exists) -> list[str]:
    out = []
    for spec in _JS_SPEC.findall(src):
        t = posixpath.normpath(posixpath.join(posixpath.dirname(path), spec))
        cands = [t] + [t + e for e in JS_EXT] + [f"{t}/index{e}" for e in JS_EXT]
        if t.endswith(".js"):  # TypeScript ESM imports name the compiled .js
            cands += [t[:-3] + e for e in (".ts", ".tsx", ".mts")]
        out += [c for c in cands if c in exists][:1]
    return out


def import_closure(paths, exists, read) -> list[str]:
    """`paths` plus the local files they import, transitively (Python: absolute and relative imports
    and the package __init__.py files; JS/TS: relative specifiers). `exists` is the set of files in the
    tree, `read(path)` returns a file's text."""
    todo, seen = list(paths), set()
    while todo:
        p = todo.pop()
        if p in seen or p not in exists:
            continue
        seen.add(p)
        if p.endswith(".py"):
            d = posixpath.dirname(p)
            while d:
                if f"{d}/__init__.py" in exists:
                    todo.append(f"{d}/__init__.py")
                d = posixpath.dirname(d)
            todo += _py_imports(p, read(p) or "", exists)
        elif p.endswith(JS_EXT):
            todo += _js_imports(p, read(p) or "", exists)
    return sorted(seen)


def base_commit() -> tuple[str, str]:
    """(sha, label) of the code this task started from: its task-start, or a reopened task's PASS."""
    base = task_base_row()
    if not base:
        die("this task has no recorded base (no task-start event); run it in a task started by light-harness")
    return snap_of(base[1]), base[2].removeprefix("harness: ")


def base_tree(sha: str) -> set[str]:
    out = set()
    for e in git("ls-tree", "-r", "-z", sha).split("\0"):
        meta, _, path = e.partition("\t")
        if path and meta.split()[1:2] == ["blob"]:
            out.add(path)
    return out


def blob(sha: str, path: str) -> bytes:
    return subprocess.run(["git", "cat-file", "blob", f"{sha}:{path}"], cwd=ROOT, capture_output=True).stdout


def export_base(files, sha: str, root: Path | None = None) -> list[str]:
    """Write the base-commit version of each file under `root` (default BASE_DIR in the task folder);
    files not in the base are skipped. Never writes through a link, never outside `root`."""
    if root is None:
        reset_base_dir()
        root = ROOT / BASE_DIR
    tree, out = base_tree(sha), []
    for f in files:
        if f not in tree:
            continue
        cur = root
        for part in Path(f).parts[:-1]:  # a link or file planted on the way is removed, not followed
            cur = cur / part
            if os.path.lexists(cur) and (_is_link(cur) or not cur.is_dir()):
                _unlink_entry(cur)
        dest = root / f
        dest.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(dest) and (_is_link(dest) or dest.is_dir()):
            _rm_tree(dest)
        if not is_within(Path(os.path.realpath(dest.parent)), Path(os.path.realpath(root))):
            die(f"refusing to write {f} outside {root}")
        tmp = dest.with_name(f".{dest.name}.lh-{os.getpid()}")
        tmp.write_bytes(blob(sha, f))
        os.replace(tmp, dest)  # a new file: a hard link planted at `dest` is replaced, not written through
        out.append(f)
    return out


@contextlib.contextmanager
def base_hidden():
    """While tests or probes run, keep the base-commit copies out of the task folder, as in CI. Code
    that behaves differently when .light-harness-base/ exists then gains nothing; probes get their own
    copies from probe_bases(), outside the task folder."""
    with base_lock():
        restore_aside()
        with run_slot():  # wait for a machine-wide slot with the base copies still in place
            with _hidden(ROOT / BASE_DIR, aside_dir()):
                yield


def aside_dir() -> Path:
    return state_dir(create=True) / f"base-aside-{task_slug() or 'task'}"


@contextlib.contextmanager
def base_lock():
    """One test or probe run per task at a time (see _take_lock)."""
    lock = state_dir(create=True) / f"base-lock-{task_slug() or 'task'}"
    _take_lock(lock)
    try:
        yield
    finally:
        HELD_LOCK.clear()
        lock.unlink(missing_ok=True)


def restore_aside():
    """Put back base copies that an earlier run moved aside and was killed before it could return them.
    Call it with base_lock() held."""
    d, aside = ROOT / BASE_DIR, aside_dir()
    if not os.path.lexists(d) and aside.is_dir():
        _move_dir(aside, d)


@contextlib.contextmanager
def _hidden(d: Path, aside: Path):
    """Move the task's base copies aside for the duration, and put them back."""
    moved = False
    if os.path.lexists(d) and (_is_link(d) or not d.is_dir()):
        _unlink_entry(d)  # a link or a file in its place: regenerable, just drop it
    elif d.is_dir():
        if os.path.lexists(aside):
            _rm_tree(aside)  # safe: the task folder holds the current copies
        _move_dir(d, aside)
        moved = True
    try:
        yield
    finally:
        if moved:
            if os.path.lexists(d):
                _rm_tree(d)  # something recreated it during the run
            _move_dir(aside, d)


def _move_dir(src: Path, dst: Path):
    """Move a folder as one rename. Across drives (worktree_dir elsewhere), copy and then delete, and if
    the delete fails, put everything back. Never leaves the copies split between two places."""
    try:
        os.rename(src, dst)
        return
    except OSError as e:
        if getattr(e, "errno", None) != 18:  # not EXDEV: e.g. a shell is working inside it (Windows)
            die(f"can't move {src} to {dst} ({e}). If a shell or program is working inside "
                f"{BASE_DIR}/, leave it and retry; nothing was changed.")
    shutil.copytree(src, dst, symlinks=True)
    try:
        _rm_tree(src)
    except OSError as e:
        shutil.copytree(dst, src, symlinks=True, dirs_exist_ok=True)
        _rm_tree(dst)
        die(f"can't move {src} aside ({e}). If a shell or program is working inside {BASE_DIR}/, leave it "
            "and retry; its files were put back.")


AGENT_ENV = {"CLAUDECODE", "CLAUDE_PROJECT_DIR", "CLAUDE_ENV_FILE", "CLAUDE_PLUGIN_ROOT", "HARNESS_ROOT"}
AGENT_ENV_PREFIXES = ("CLAUDE_CODE_", "LIGHT_HARNESS_")


def clean_env() -> dict:
    """The environment for test and probe runs, as in CI: without the agent session's and the harness's
    own variables (AGENT_ENV, CLAUDE_CODE_*, LIGHT_HARNESS_*) and without harness folders on PATH, so
    code under test can't tell it is being checked from its environment. A project's own variables,
    such as CLAUDE_API_URL, are kept."""
    env = {k: v for k, v in os.environ.items()
           if not (k.upper() in AGENT_ENV or k.upper().startswith(AGENT_ENV_PREFIXES))}
    if "PATH" in env:
        env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep)
                                      if p and not is_within(Path(p), PLUGIN_ROOT))
    return env


# --- Machine-wide runs: process identity, run slots, per-run temp folders, timeouts (#16, #25, #30) ---
# Every suite or probe run the harness starts (redgate, verify, verdict pass, the Plan->Build baseline,
# saved probes) holds one machine-wide run slot, runs in its own empty temp folder and is killed with
# its whole process tree when it runs past its timeout. A lock or slot holder is alive only while a
# process with its pid exists AND has the start time it recorded, so a reused pid never holds one.
TEMP_ROOT_ENV = "LIGHT_HARNESS_TEMP_ROOT"   # tests only: the per-run temp root itself (stripped from runs)
SLOT_POLL = 1.0                             # seconds between slot checks while waiting
LEFTOVER_LIMIT = 50                         # entries a run may leave in its temp folder before verify warns
RUN_LOAD: dict = {}                         # load figures of the current suite run, for its suite record
LEFTOVERS: list = []                        # (run label, entries left) for runs that left more than the limit
HELD_LOCK: list = []                        # the run lock this process holds, for note_suite()
HELD_SLOTS: set = set()                     # slot files this process holds now (its threads' runs)
STILL_ACTIVE = 259                          # GetExitCodeProcess: the process hasn't exited
_RUN_DIR = re.compile(r"^.+-(\d+)(?:-p\d+)?(?:-r\d+)?$")  # a run folder: <slug>-<pid>[-p<n>][-r<n>]
_TEMP_WARNED: list = []


class SuiteTimeout(Exception):
    """A suite ran past suite_timeout; its process tree was killed."""

    def __init__(self, seconds: int):
        super().__init__(f"suite timed out after {seconds} s")
        self.seconds = seconds


def suite_timeout(cfg: dict) -> int:
    """Seconds a suite may run: the config's `suite_timeout` if it's a positive whole number."""
    v = cfg.get("suite_timeout", DEFAULT_CONFIG["suite_timeout"])
    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
        return DEFAULT_CONFIG["suite_timeout"]
    return v


def _kernel32():
    """kernel32's process functions, as an object _start_windows can call (a fake in tests)."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return type("K32", (), {"OpenProcess": staticmethod(k.OpenProcess),
                            "GetExitCodeProcess": staticmethod(k.GetExitCodeProcess),
                            "GetProcessTimes": staticmethod(k.GetProcessTimes),
                            "CloseHandle": staticmethod(k.CloseHandle),
                            "GetLastError": staticmethod(ctypes.get_last_error)})()


class Unopenable(str):
    """The start-time token of a process this user can't open (Windows: access denied). It is an empty
    string, so it compares and tests like "" (start unknown) everywhere except where a check asks for it
    by type. Never written into a record."""


DENIED = Unopenable()


def _user() -> str:
    """This user, as written in run-folder owner records: DOMAIN\\name on Windows, the uid elsewhere."""
    if os.name == "nt":
        return f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lower()
    return str(os.getuid())


def proc_start(pid: int):
    """A process's start-time token: None if no such process (or it has exited); "" if it exists but its
    start time can't be read (DENIED, also "", when this user can't open it); otherwise an opaque string
    that differs for a later process with that pid."""
    if os.name == "nt":
        return _start_windows(pid)
    if sys.platform.startswith("linux"):
        return _start_linux(pid)
    return _start_ps(pid)


def _start_windows(pid: int, k32=None):
    import ctypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]

    try:
        k32 = k32 or _kernel32()
    except (OSError, AttributeError):
        return ""
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        err = k32.GetLastError()
        if err == 87:
            return None  # ERROR_INVALID_PARAMETER: no process has this pid
        # 5: access denied, it exists but isn't ours to open; anything else (a resource or quota error, say)
        # says nothing about whether it exists, so it counts as existing with an unknown start
        return DENIED if err == 5 else ""
    try:
        code = ctypes.c_ulong()
        if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return ""
        if code.value != STILL_ACTIVE:
            return None
        times = [FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(h, *(ctypes.byref(t) for t in times)):
            return ""
        return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
    finally:
        k32.CloseHandle(h)


def _start_linux(pid: int, read=None):
    def _read(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()

    try:
        text = (read or _read)(f"/proc/{pid}/stat")
    except OSError:
        return None
    rest = text[text.rfind(")") + 1:].split()  # fields from 3 (state) on; the name may hold ") ("
    if len(rest) < 20:
        return ""
    if rest[0] in ("Z", "X"):
        return None  # a zombie has exited
    return rest[19]  # field 22: starttime


def ps_env() -> dict:
    """The environment `ps` runs in: this one with a fixed time zone and locale, so `lstart` (local time,
    in the locale's format) reads the same in every process, whatever TZ, LANG or PS_* settings each was
    started with."""
    env = {k: v for k, v in os.environ.items()
           if not (k in ("TZ", "LANG", "LANGUAGE") or k.startswith(("LC_", "PS_", "_XPG")))}
    env.update(TZ="UTC", LC_ALL="C", LANG="C")
    return env


def _run_ps(argv) -> tuple[int, str]:
    try:
        r = subprocess.run(argv, capture_output=True, encoding=UTF8, errors="replace", stdin=subprocess.DEVNULL,
                           env=ps_env(), timeout=10)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _start_ps(pid: int, run=None):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        pass  # exists, owned by another user
    except OSError:
        return None
    rc, out = (run or _run_ps)(["ps", "-o", "lstart=", "-p", str(pid)])
    return out.strip() if rc == 0 and out.strip() else ""


def _is_pid(pid) -> bool:
    # pids are 32-bit on every OS; a larger number in a damaged record would overflow the OS calls
    return isinstance(pid, int) and not isinstance(pid, bool) and 0 < pid < 2 ** 31


def holder_alive(pid, start) -> bool:
    """Is the process that wrote a lock, slot or folder record still running? Not if no process has its
    pid, or one does with another start time (the pid was reused). If either start time is unknown it
    can't be compared, and an existing process counts as alive."""
    if not _is_pid(pid):
        return False
    cur = proc_start(pid)
    if cur is None:
        return False
    start = _start_token(start)
    if not start:
        return True  # nothing to compare: alive while the pid exists
    if isinstance(cur, Unopenable):
        return False  # the record has a start, so this user's harness wrote it, and it could open that one
    if cur == "":
        return True
    return cur == start


def _slot_alive(rec: dict) -> bool:
    """Is a slot's holder still running? As holder_alive, except that a slot record without a string start
    is a dead holder's: the harness always writes one, and there are no slot files from before 1.10."""
    start = rec.get("start")
    return isinstance(start, str) and holder_alive(rec.get("pid"), start)


def _start_token(start):
    """A recorded start time as the harness writes it (a string), trimmed; anything else in a damaged
    record (a list, a number, true) is unknown: None."""
    return start.strip() if isinstance(start, str) else None


def kill_tree(pid: int) -> None:
    """Kill a process and everything it started. Best effort: never raises."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=60)
        else:
            import signal
            # suites and probes are started as their own process group's leader. Only a group is killed:
            # a pid that leads no group isn't one of our runs (e.g. reused by another process in the same
            # second as a recorded start time, which is as precise as `ps` gets on macOS)
            os.killpg(pid, signal.SIGKILL)
    except Exception:  # noqa: BLE001 - a process that's already gone is fine
        pass


def read_record(path: Path) -> dict:
    """A lock, slot or owner file as a dict. A file from 1.9 or earlier holds only the pid: {"pid": n}.
    Unreadable, undecodable or not a JSON object: {}. Never raises. A read that fails because the file is
    being replaced right then (a sharing violation on Windows) is retried for about half a second, so a
    live holder's record is never mistaken for an empty one."""
    for i in range(10):
        try:
            text = Path(path).read_text(encoding=UTF8).strip()
            break
        except (FileNotFoundError, UnicodeDecodeError):  # gone, or bytes no harness wrote
            return {}
        except OSError:
            if i == 9:
                return {}
            time.sleep(0.05)
    if text.isascii() and text.isdigit():
        return {"pid": int(text)} if len(text) <= 10 else {}  # a pid has at most 10 digits
    try:
        d = json.loads(text)
    except (ValueError, RecursionError):  # garbage, or nested too deep to parse
        return {}
    return d if isinstance(d, dict) else {}


def _write_record(path: Path, rec: dict, private: bool = False):
    """Replace a record file in one step, so a reader never sees half of it. `private`: on Windows the file
    is created with owner-only permissions (as run folders are), so other users of a shared root can't
    change it; os.replace keeps them. The temp file is always a new file under an unpredictable name: a
    file someone else made under the name in advance is never opened, so its permissions can't carry over."""
    data = json.dumps(rec).encode(UTF8)
    for attempt in range(100):
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(8)}.tmp")
        try:
            if private and os.name == "nt" and _private_sd() is not None:
                _write_private_file(tmp, data)
            else:
                _write_new_file(tmp, data, 0o600 if private else 0o666)
            break
        except FileExistsError:
            if attempt == 99:
                raise
    for i in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: another process is reading it right now
            if i == 19:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.05)


def _write_new_file(path: Path, data: bytes, mode: int) -> None:
    """Create `path` as a new file (FileExistsError if anything is already there) and write `data` to it.
    A partly written file is removed."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), mode)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(path)
        raise


def _write_private_file(path: Path, data: bytes) -> None:
    """Windows: create a new file with the owner-only descriptor (`_private_sd`) and write `data` to it.
    It is never an existing file: Windows would keep that file's own permissions and ignore the descriptor
    (FileExistsError then). Raises OSError if it can't."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", wintypes.BOOL)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SecurityAttributes),
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.CreateFileW.restype = wintypes.HANDLE
    sa = SecurityAttributes(ctypes.sizeof(SecurityAttributes), _private_sd(), False)
    # GENERIC_WRITE, no sharing, CREATE_NEW, normal attributes
    h = k.CreateFileW(_ext(path), 0x40000000, 0, ctypes.byref(sa), 1, 0x80, None)
    if h in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())  # ERROR_FILE_EXISTS comes out as FileExistsError
    fd = msvcrt.open_osfhandle(h, os.O_WRONLY | os.O_BINARY)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(_ext(path))
        raise


def _holder_record(gate: str | None = None) -> dict:
    """Who holds a lock or slot: this process, with its start time, repo, task and gate."""
    try:
        repo = main_checkout().name
    except (SystemExit, Exception):  # noqa: BLE001 - only shown in the waiting line
        repo = ""
    try:
        task = task_slug() or ""
    except (SystemExit, Exception):  # noqa: BLE001
        task = ""
    return {"pid": os.getpid(), "start": str(proc_start(os.getpid()) or ""), "repo": repo, "task": task,
            "gate": gate or RUN_LOAD.get("gate") or "probe", "since": time.time()}


def _take_lock(lock: Path):
    """One test or probe run per task at a time, so a second run can't mistake the first's moved-aside
    copies for a crashed run's. A lock whose holder is no longer running (its pid is gone, or now belongs
    to a later process) is taken over at once, on every OS. If the killed run's suite is still running, it
    is stopped first; a suite is stopped only when its own pid and start time match the record."""
    with _os_lock(lock.with_name("guard-" + lock.name)):  # one takeover at a time
        for _ in range(2):
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, json.dumps(_holder_record()).encode(UTF8))
                os.close(fd)
                HELD_LOCK[:] = [lock]
                return
            except FileExistsError:
                old = read_record(lock)
                pid = old.get("pid", 0)
                if holder_alive(pid, old.get("start")):
                    die(f"another test or probe run of this task is in progress (pid {pid}); wait for it to finish. "
                        f"If none is running (it was killed), a human can delete {lock}.")
                spid, sstart = old.get("suite_pid"), _start_token(old.get("suite_start"))
                # stop the suite only on a well-formed record whose suite is confirmed by pid and start time,
                # and never the holder or this process itself
                if _is_pid(pid) and _is_pid(spid) and spid not in (pid, os.getpid()) and sstart and \
                        proc_start(spid) == sstart:
                    kill_tree(spid)
                    print(f"stopped an orphaned suite from a killed run (pid {spid})", flush=True)
                lock.unlink(missing_ok=True)
    die(f"can't take the run lock {lock}")


def note_suite(pid: int) -> None:
    """Record the suite process this run started in the run lock it holds, so a later run can stop the
    suite if this command is killed (BR-14), and in the sweep lock when this process holds it. No-op when
    no lock is held."""
    note_sweep_child(pid)
    if not HELD_LOCK:
        return
    lock = HELD_LOCK[0]
    start = str(proc_start(pid) or "")
    # under the same guard as _take_lock, so a takeover never reads the record while it's being replaced
    with _os_lock(lock.with_name("guard-" + lock.name)):
        rec = read_record(lock)
        if rec.get("pid") != os.getpid():
            return
        rec.update(suite_pid=pid, suite_start=start)
        try:
            _write_record(lock, rec)
        except OSError:
            pass


@contextlib.contextmanager
def _os_lock(path: Path):
    """An exclusive OS lock on `path` for the duration; the OS releases it if this process dies."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as f:
        if os.name == "nt":
            import msvcrt
            while True:
                try:
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def slot_dir() -> Path:
    """The per-user folder of machine-wide run slots, outside any repo (created on first use)."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        d = (Path(base) if base else Path.home() / "AppData" / "Local") / "light-harness" / "slots"
    elif sys.platform == "darwin":
        d = Path.home() / "Library" / "Caches" / "light-harness" / "slots"
    else:
        base = os.environ.get("XDG_CACHE_HOME")
        d = (Path(base) if base else Path.home() / ".cache") / "light-harness" / "slots"
    with contextlib.suppress(OSError):
        d.mkdir(parents=True, exist_ok=True)
    return d


def slot_count() -> int:
    """How many suite or probe runs may go at once on this machine: the human's user-level git config
    `lightharness.slots` if it's a positive whole number, else max(1, cores // 8)."""
    try:
        r = subprocess.run(["git", "config", "--global", "--get", "lightharness.slots"], capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=30)
        v = r.stdout.decode(UTF8, "replace").strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        v = ""
    if re.fullmatch(r"[0-9]+", v) and int(v) > 0:
        return int(v)
    return max(1, (os.cpu_count() or 1) // 8)


def concurrency(slots: int | None = None) -> int:
    """The `{concurrency}` placeholder's value: max(1, cores // slots)."""
    return max(1, (os.cpu_count() or 1) // (slots or slot_count()))


def _age(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s} s" if s < 60 else f"{s // 60} min"


def _finite(x) -> bool:
    """A real number that converts to a finite float (not a bool, NaN, ±Infinity or an int past float's
    range: all possible in a damaged record, since json.loads accepts them)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    try:
        return math.isfinite(x)
    except OverflowError:
        return False


def waiting_line(holders: list[dict], now: float | None = None) -> str:
    now = time.time() if now is None else now
    parts = []
    for r in holders:
        since = r.get("since")
        age = _age(now - since) if _finite(since) and _finite(now - since) else "?"
        repo, task, gate = (v if isinstance(v, str) and v else "?" for v in (r.get("repo"), r.get("task"), r.get("gate")))
        parts.append(f"{repo}/{task} running {gate} ({age})")
    return "waiting for a run slot: " + ", ".join(parts)


@contextlib.contextmanager
def run_slot(gate: str | None = None):
    """Hold one machine-wide run slot for the duration, waiting (no time limit) while all are taken by
    live runs. Dead holders' slots are freed. Fills RUN_LOAD with the slot count, the runs in progress,
    the load average and the time spent waiting."""
    d = slot_dir()
    d.mkdir(parents=True, exist_ok=True)
    guard = d / ".guard"
    gate = gate or RUN_LOAD.get("gate") or "probe"
    t0, shown, mine, n, running = time.monotonic(), None, None, 1, 1
    try:
        while mine is None:
            with _os_lock(guard):
                n, live, stuck = slot_count(), [], set()
                for f in sorted(d.glob("slot-*.json")):
                    try:
                        regular = stat.S_ISREG(os.lstat(f).st_mode)
                    except OSError:
                        continue  # gone already
                    rec = read_record(f) if regular else {}
                    # a record of this very process that it doesn't hold now is one its release left behind
                    leftover = rec.get("pid") == os.getpid() and os.path.normcase(str(f)) not in HELD_SLOTS
                    if regular and not leftover and _slot_alive(rec):
                        live.append((f, rec))
                    else:
                        try:
                            f.unlink(missing_ok=True)
                        except OSError:
                            stuck.add(f.name)  # a dead entry that can't go (a folder, say): never a holder
                if len(live) < n:
                    # names as the OS compares them: on Windows SLOT-0.JSON is slot-0.json
                    used = {os.path.normcase(x) for x in {f.name for f, _ in live} | stuck}
                    i = 0
                    while os.path.normcase(f"slot-{i}.json") in used:
                        i += 1
                    mine = d / f"slot-{i}.json"
                    _write_record(mine, _holder_record(gate))
                    HELD_SLOTS.add(os.path.normcase(str(mine)))
                    running = len(live) + 1
                    break
            ahead = [r for _, r in live]
            who = sorted((str(r.get("repo")), str(r.get("task")), str(r.get("gate")), str(r.get("pid"))) for r in ahead)
            if who != shown:
                print(waiting_line(ahead), flush=True)
                shown = who
            time.sleep(SLOT_POLL)
    except BaseException:  # interrupted while waiting: the wait so far isn't suite time either
        RUN_LOAD["wait_s"] = round((RUN_LOAD.get("wait_s") or 0) + max(0.0, time.monotonic() - t0), 3)
        raise
    waited = round(max(0.0, time.monotonic() - t0), 3)
    if RUN_LOAD.get("slots") is None:
        RUN_LOAD["slots"] = n
    if RUN_LOAD.get("running") is None:
        RUN_LOAD["running"] = running
    if RUN_LOAD.get("load_avg") is None and hasattr(os, "getloadavg"):
        try:
            RUN_LOAD["load_avg"] = round(os.getloadavg()[0], 2)
        except OSError:
            pass
    RUN_LOAD["wait_s"] = round((RUN_LOAD.get("wait_s") or 0) + waited, 3)
    try:
        yield
    finally:
        with _os_lock(guard):
            HELD_SLOTS.discard(os.path.normcase(str(mine)))  # from now on a leftover record of it is dead
            for i in range(20):  # another process may hold it open for an instant (Windows)
                try:
                    mine.unlink(missing_ok=True)
                    break
                except OSError:
                    if i < 19:
                        time.sleep(0.05)


SWEEP_LOCK = "sweep.lock"                    # in slot_dir(): the one sweep run on this machine
SWEEP_HELD: list = []                        # the sweep lock this process holds, for note_sweep_child()


def note_sweep_child(pid: int) -> None:
    """Record the process a sweep run started (`child_pid`, `child_start`) in the sweep lock this process
    holds, so the lock isn't taken over while that child still runs after this process was killed."""
    if not SWEEP_HELD:
        return
    lock = SWEEP_HELD[0]
    with _os_lock(lock.with_name(".sweep-guard")):
        rec = read_record(lock)
        if rec.get("pid") != os.getpid():
            return
        rec.update(child_pid=pid, child_start=str(proc_start(pid) or ""))
        try:
            _write_record(lock, rec)
        except OSError:
            pass


def sweep_holder_alive(rec: dict) -> bool:
    """The sweep lock's holder, or the child it started, is still running. A child without a recorded
    start time counts as gone: its pid alone could be any process's by now."""
    child_start = _start_token(rec.get("child_start"))
    return holder_alive(rec.get("pid", 0), rec.get("start")) or \
        (bool(rec.get("child_pid")) and bool(child_start) and holder_alive(rec.get("child_pid"), child_start))


def sweep_waiting_line(rec: dict, now: float | None = None) -> str:
    return "waiting for the sweep lock: " + waiting_line([rec], now).split(": ", 1)[1]


@contextlib.contextmanager
def sweep_lock(gate: str | None = None):
    """Hold the machine-wide sweep lock for the duration (issue #37): one sweep run at a time on this
    machine, whatever the repo or task: a gate's sweep pass, or a reviewer's sweeper under `sweep-run`.
    Waits (no time limit) while a live process holds it; a dead holder's lock is taken over. Taken before
    the task's run lock and a run slot, so a sweep never holds a slot while it waits."""
    d = slot_dir()
    d.mkdir(parents=True, exist_ok=True)
    lock, guard = d / SWEEP_LOCK, d / ".sweep-guard"
    shown = None
    while True:
        with _os_lock(guard):
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                fd = None
                old = read_record(lock)
                if not sweep_holder_alive(old) or old.get("pid") == os.getpid():
                    with contextlib.suppress(OSError):
                        lock.unlink()
                    continue
            if fd is not None:
                os.write(fd, json.dumps(_holder_record(gate or "sweep")).encode(UTF8))
                os.close(fd)
                break
        who = (old.get("pid"), old.get("start"))
        if who != shown:
            print(sweep_waiting_line(old), flush=True)
            shown = who
        time.sleep(SLOT_POLL)
    SWEEP_HELD[:] = [lock]
    try:
        yield
    finally:
        SWEEP_HELD.clear()
        with _os_lock(guard):
            for i in range(20):  # another process may hold it open for an instant (Windows)
                try:
                    if read_record(lock).get("pid") == os.getpid():
                        lock.unlink(missing_ok=True)
                    break
                except OSError:
                    if i < 19:
                        time.sleep(0.05)


def cmd_sweep_run(args):
    """Run a reviewer sweeper's command under the machine-wide sweep lock and exit with its exit code."""
    cmd = list(args.command or [])
    if cmd[:1] == ["--"]:
        cmd = cmd[1:]
    if not cmd:
        print("usage: light-harness sweep-run -- <command> [args...]", file=sys.stderr)
        sys.exit(2)
    # SIGTERM / SIGHUP raise SystemExit inside (POSIX), so the child's tree is killed and the lock released
    # rather than left to a child in its own session, out of reach of the signal
    with sweep_lock("sweep-run"), _signals_stop():
        try:  # its own process group on POSIX, so kill_tree can stop everything it starts
            proc = subprocess.Popen(cmd, **({"start_new_session": True} if os.name != "nt" else {}))
        except FileNotFoundError as e:
            print(f"can't run {cmd[0]}: {e}", file=sys.stderr)
            rc = 127
        else:
            note_sweep_child(proc.pid)
            try:
                rc = proc.wait()
            except BaseException:  # interrupted: stop the command and everything it started
                kill_tree(proc.pid)
                try:
                    proc.wait(timeout=30)
                except Exception:  # noqa: BLE001 - best effort; the lock is released either way
                    pass
                raise
    sys.exit(rc)


def temp_root() -> Path:
    """Where per-run temp folders go: LIGHT_HARNESS_TEMP_ROOT if set (tests), else a short folder on
    the drive of the user's TEMP on Windows (<drive>:\\lh-tmp, so socket paths stay short; <TEMP>\\lh
    if it can't be created), else $TMPDIR/lh."""
    v = os.environ.get(TEMP_ROOT_ENV)
    if v:
        return Path(v)
    tmp = tempfile.gettempdir()
    if os.name == "nt":
        drive = os.path.splitdrive(tmp)[0]
        if drive:
            root = Path(drive + "\\") / "lh-tmp"
            try:
                root.mkdir(parents=True, exist_ok=True)
                return root
            except OSError:
                if not _TEMP_WARNED:
                    _TEMP_WARNED.append(1)
                    print(f"⚠ can't create {root}; using {Path(tmp) / 'lh'} for run temp folders", flush=True)
    return Path(tmp) / "lh"


def _ext(p) -> str:
    """A path for deleting a run folder's contents. On Windows the extended-length form (\\\\?\\C:\\...,
    \\\\?\\UNC\\server\\share\\...), so contents past 260 characters can be removed even with long paths
    switched off."""
    s = os.path.abspath(str(p))
    if os.name != "nt" or s.startswith("\\\\?\\"):
        return s
    return "\\\\?\\UNC\\" + s[2:] if s.startswith("\\\\") else "\\\\?\\" + s


def _is_link_stat(st) -> bool:
    """A symlink, or on Windows any reparse point (junction, symlink, mount point)."""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & 0x400)


def _rm_link(path: str):
    """Remove a link or junction itself, never what it points to."""
    try:
        os.unlink(path)
    except OSError:
        os.rmdir(path)  # a junction, or a link to a folder on Windows


def _rm_entry(path: str):
    """Delete one entry and, for a real folder, everything in it, never following a link or junction.
    Read-only files and folders are made writable first when that is what stops the delete. Works with an
    explicit stack, not recursion, so a tree of any depth is handled (raises OSError, never RecursionError,
    when something stays)."""
    st = os.lstat(path)
    if _is_link_stat(st):
        _rm_link(path)
        return
    if not stat.S_ISDIR(st.st_mode):
        _rm_file(path, st)
        return
    stack = [(path, st, False)]  # (folder, its stat, contents already handled)
    while stack:
        folder, fst, emptied = stack.pop()
        if emptied:
            try:
                os.rmdir(folder)
            except PermissionError:
                os.chmod(folder, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
                os.rmdir(folder)
            continue
        if os.name != "nt" and (fst.st_mode & stat.S_IRWXU) != stat.S_IRWXU:
            with contextlib.suppress(OSError):
                os.chmod(folder, stat.S_IRWXU)  # a read-only folder: its entries can't be removed otherwise
        stack.append((folder, fst, True))
        with os.scandir(folder) as it:
            children = [e.path for e in it]
        for c in children:
            cst = os.lstat(c)
            if _is_link_stat(cst):
                _rm_link(c)
            elif stat.S_ISDIR(cst.st_mode):
                stack.append((c, cst, False))
            else:
                _rm_file(c, cst)


def _rm_file(path: str, st):
    """Delete one file (not a folder or link). A read-only one is made writable first, except a hard link,
    whose flag is shared with names outside the run folder: that name is removed without changing it."""
    try:
        os.unlink(path)
    except PermissionError:
        if st.st_nlink > 1:
            if os.name != "nt":
                raise
            _unlink_keep_attrs(path)
        else:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            os.unlink(path)


def _unlink_keep_attrs(path: str):
    """Windows: remove one name of a file even when it is read-only, without clearing the flag (which a
    hard link shares with the file's other names). Raises OSError if it can't (an old Windows, the file
    in use)."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.CreateFileW.restype = wintypes.HANDLE
    k.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    # DELETE access, share all, open the name itself (never a reparse target), backup semantics
    h = k.CreateFileW(path, 0x10000, 7, None, 3, 0x00200000 | 0x02000000, None)
    if h in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        flags = wintypes.DWORD(0x1 | 0x2 | 0x10)  # DELETE | POSIX_SEMANTICS | IGNORE_READONLY_ATTRIBUTE
        if not k.SetFileInformationByHandle(h, 21, ctypes.byref(flags), 4):  # FileDispositionInfoEx
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        k.CloseHandle(h)


def _rm_run_dir(p: Path):
    """Delete a run folder and everything in it (raises OSError if something stays). Never follows a
    link inside it; on Windows it works through extended-length paths, so deep contents go too. On
    Windows, contents whose permissions refuse the delete (a deny entry the suite set) get their
    inherited permissions back first: the user owns them, so it may always change them."""
    try:
        _rm_entry(_ext(p))
    except OSError:
        if os.name != "nt" or not os.path.lexists(_ext(p)) or _is_link_stat(os.lstat(_ext(p))):
            raise
        _reset_acl(p)
        _rm_entry(_ext(p))


_WIN_SD: list = []  # [security descriptor buffer or None]: owner-only permissions for run folders (Windows)


def _private_sd():
    """Windows: a security descriptor whose protected DACL grants full control only to this user, SYSTEM
    and Administrators (as the user's own %LOCALAPPDATA%\\Temp does), inherited by everything made inside.
    None if it can't be built. Built once per process."""
    if _WIN_SD:
        return _WIN_SD[0]
    sd = None
    try:
        import ctypes
        from ctypes import wintypes
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.LocalFree.argtypes = [ctypes.c_void_p]
        adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD)]
        adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
        tok = wintypes.HANDLE()
        if adv.OpenProcessToken(k.GetCurrentProcess(), 0x8, ctypes.byref(tok)):  # TOKEN_QUERY
            try:
                n = wintypes.DWORD()
                adv.GetTokenInformation(tok, 1, None, 0, ctypes.byref(n))  # TokenUser
                buf = ctypes.create_string_buffer(n.value)
                s = wintypes.LPWSTR()
                if adv.GetTokenInformation(tok, 1, buf, n, ctypes.byref(n)) and adv.ConvertSidToStringSidW(
                        ctypes.c_void_p(ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]), ctypes.byref(s)):
                    sid = s.value
                    k.LocalFree(s)
                    p = ctypes.c_void_p()
                    sddl = f"D:P(A;OICI;FA;;;{sid})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
                    if adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(p), None):
                        sd = p  # kept for the life of the process
            finally:
                k.CloseHandle(tok)
    except (OSError, AttributeError, ValueError):
        sd = None
    _WIN_SD.append(sd)
    return sd


def _mkdir_private(d: Path) -> None:
    """Create a run folder that only this user (plus SYSTEM and Administrators) can open, whatever the root
    above it grants: on Windows with the owner-only descriptor, elsewhere with mode 700. Raises OSError if
    it can't be made that way."""
    if os.name != "nt":
        d.mkdir(mode=0o700)
        return
    import ctypes
    from ctypes import wintypes
    sd = _private_sd()
    if sd is None:
        raise OSError(f"can't build private permissions for {d}")

    class SecurityAttributes(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", wintypes.BOOL)]

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(SecurityAttributes)]
    sa = SecurityAttributes(ctypes.sizeof(SecurityAttributes), sd, False)
    if not k.CreateDirectoryW(_ext(d), ctypes.byref(sa)):
        raise ctypes.WinError(ctypes.get_last_error())


def _reset_acl(p: Path):
    """Windows: give a run folder and everything in it owner-only permissions (one entry at a time, a folder
    before its contents so it can be listed), so a deny entry the suite set no longer stops the delete.
    Each entry's own permissions are replaced without propagating to existing children, and a link,
    junction or hard-linked file is never touched, so nothing outside the run folder changes. Uses an
    explicit stack, so a tree of any depth is handled. Best effort."""
    sd = _private_sd()
    set_security = None
    if sd is not None:
        with contextlib.suppress(OSError, AttributeError):
            import ctypes
            from ctypes import wintypes
            adv = ctypes.WinDLL("advapi32", use_last_error=True)
            adv.SetFileSecurityW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
            set_security = adv.SetFileSecurityW
    stack = [_ext(p)]
    while stack:
        path = stack.pop()
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if _is_link_stat(st) or (not stat.S_ISDIR(st.st_mode) and st.st_nlink > 1):
            continue  # a link, or a hard link whose permissions are shared with a file outside the run folder
        if set_security is not None:
            set_security(path, 0x4, sd)  # DACL only; doesn't propagate to existing children
        if stat.S_ISDIR(st.st_mode):
            with contextlib.suppress(OSError):
                with os.scandir(path) as it:
                    stack.extend(e.path for e in it)


def _root_usable(root: Path, shared: bool) -> bool:
    """Can runs keep their folders under `root`? It is created if missing: a shared root like /tmp itself
    (anyone may add a folder, only its owner may remove it), a private one for this user only. It must be
    a real folder, not a link, that this process can write to; on POSIX either this user's own, or (shared)
    open to everyone with the sticky bit, as /tmp is."""
    try:
        if not os.path.lexists(root):
            if os.name == "nt":
                os.makedirs(root, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(os.path.abspath(root)), exist_ok=True)
                os.mkdir(root, 0o700)
                if shared:
                    os.chmod(root, 0o1777)
        st = os.lstat(root)
    except OSError:
        return False
    if _is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
        return False
    if os.name != "nt":
        mine = st.st_uid == os.getuid()
        if shared and not (mine or (st.st_mode & stat.S_ISVTX and st.st_mode & stat.S_IWOTH)):
            return False
        if not shared:
            if not mine:
                return False
            if st.st_mode & 0o077:
                try:
                    os.chmod(root, 0o700)
                except OSError:
                    return False
    try:  # writable by this process, whatever its permission bits say
        fd, probe = tempfile.mkstemp(dir=str(root), prefix=".lh-")
        os.close(fd)
        os.unlink(probe)
    except OSError:
        return False
    return True


_ROOT_FALLBACK: list = []
_FALLBACK_PREFIX = "lh-run-"
_FALLBACK_DIR = re.compile(r"^lh-run-[A-Za-z0-9_]{8}$")  # what tempfile.mkdtemp(prefix=_FALLBACK_PREFIX) makes
FALLBACK_MIN_AGE = 60  # seconds: an empty fallback root younger than this may be another process's, just made


_ROOT_OWNER = ".lh-root"  # in a last-resort root: the process using it (not shaped like a run folder's name)


def _new_fallback_root() -> Path:
    """A new last-resort root for this process, with a record of this process inside it, so another run's
    clean-up leaves it alone while this process lives (it may sit empty between runs for a long time)."""
    root = Path(tempfile.mkdtemp(prefix=_FALLBACK_PREFIX))
    with contextlib.suppress(OSError):
        _write_record(root / _ROOT_OWNER, {"pid": os.getpid(), "start": str(proc_start(os.getpid()) or ""),
                                           "user": _user()})
    atexit.register(_drop_fallback_root, root)
    return root


def _drop_fallback_root(root: Path):
    """At exit: remove this process's last-resort root if its runs left it empty."""
    with contextlib.suppress(OSError):
        (root / _ROOT_OWNER).unlink()
    with contextlib.suppress(OSError):
        os.rmdir(root)


def _drop_dead_fallback_root(root: Path, idle: float):
    """Remove another process's last-resort root once it is empty and that process is over: by its record
    when it has one (a live one is kept however long it has been idle), else when it had been idle over
    FALLBACK_MIN_AGE (a root just made, before its record is written). Never raises."""
    marker = root / _ROOT_OWNER
    try:
        rec = read_record(marker) if os.path.lexists(marker) else None
        if rec is not None:
            if _is_pid(rec.get("pid")) and holder_alive(rec["pid"], rec.get("start")):
                return
        elif idle <= FALLBACK_MIN_AGE:
            return
        if any(e.name != _ROOT_OWNER for e in os.scandir(root)):
            return  # something is still in it
        if rec is not None:
            marker.unlink()
        os.rmdir(root)
    except OSError:
        pass


def _root_safe(root: Path, shared: bool) -> bool:
    """May start-up clean-up look into `root`? Only a real folder (never a link or junction, whose
    target could be anything) that is this user's own, or on POSIX a shared sticky one."""
    try:
        st = os.lstat(root)
    except OSError:
        return False
    if _is_link_stat(st) or not stat.S_ISDIR(st.st_mode):
        return False
    if os.name != "nt":
        mine = st.st_uid == os.getuid()
        return mine or (shared and bool(st.st_mode & stat.S_ISVTX))
    return True


def sweep_other_roots(used: Path) -> None:
    """Clean up dead runs in the run roots this run isn't using, so a run killed while the shared root
    was unusable (or usable) is cleaned up whichever root the next run gets: the configured root, the
    private fallback, and other processes' last-resort roots, which are also removed once empty and their
    process is over. Never raises."""
    tmp = Path(tempfile.gettempdir())
    roots = [(temp_root(), not os.environ.get(TEMP_ROOT_ENV)),
             (tmp / ("lh" if os.name == "nt" else f"lh-{os.getuid()}"), False)]
    with contextlib.suppress(OSError):
        roots += [(p, False) for p in tmp.iterdir() if _FALLBACK_DIR.match(p.name)]
    seen = {os.path.normcase(os.path.abspath(used))}
    for root, shared in roots:
        key = os.path.normcase(os.path.abspath(root))
        if key in seen or not _root_safe(root, shared):
            continue
        seen.add(key)
        try:
            idle = time.time() - os.lstat(root).st_mtime  # before the sweep, which may change it
        except OSError:
            continue
        sweep_temp_root(root)
        if _FALLBACK_DIR.match(root.name):
            _drop_dead_fallback_root(root, idle)


def _run_root() -> Path:
    """The temp root runs actually use: temp_root() when it's usable, else a private folder for this user
    (<TEMP>\\lh on Windows, $TMPDIR/lh-<uid> elsewhere), else a new private folder from tempfile. Prints one
    warning line when it falls back; a run never fails because the shared root is unusable."""
    root = temp_root()
    if _root_usable(root, shared=not os.environ.get(TEMP_ROOT_ENV)):
        return root
    tmp = Path(tempfile.gettempdir())
    alt = tmp / ("lh" if os.name == "nt" else f"lh-{os.getuid()}")
    if os.path.normcase(os.path.abspath(alt)) != os.path.normcase(os.path.abspath(root)) and \
            _root_usable(alt, shared=False):
        chosen = alt
    else:
        if not _ROOT_FALLBACK or not _root_safe(_ROOT_FALLBACK[0], shared=False):
            _ROOT_FALLBACK[:] = [_new_fallback_root()]  # none yet, or it was removed under us
        chosen = _ROOT_FALLBACK[0]
    if not _TEMP_WARNED:
        _TEMP_WARNED.append(1)
        print(f"⚠ can't use {root} for run temp folders; using {chosen}", flush=True)
    return chosen


def _folder_alive(name: str, owner: Path | None) -> bool:
    """Is the run that made folder `name` still going? By its owner file (pid and start time) when that
    parses, else by the pid in the folder's name."""
    rec = read_record(owner) if owner is not None else {}
    if _is_pid(rec.get("pid")):
        if _start_token(rec.get("start")) and isinstance(proc_start(rec["pid"]), Unopenable):
            # the shared root may hold another user's folders, whose live harness this user can't open
            return rec.get("user") != _user()
        return holder_alive(rec["pid"], rec.get("start"))
    m = _RUN_DIR.match(name)
    return bool(m) and _is_pid(int(m.group(1))) and proc_start(int(m.group(1))) is not None


def sweep_temp_root(root: Path) -> list[str]:
    """Remove run folders whose run is no longer going, and their owner files. Only entries named like run
    folders are touched, whatever they are: real folders are deleted with their contents, a link or
    junction in a folder's place is removed itself (never its target), and any other entry (a file, say)
    is removed when a dead run's owner file sits next to it; without one it is left alone. Never raises.
    Returns the removed entries' names."""
    removed = []
    try:
        entries = list(Path(root).iterdir())
    except OSError:
        return removed
    names = {p.name for p in entries}
    for p in entries:
        name = p.name
        if name.endswith(".owner") or not _RUN_DIR.match(name):
            continue
        owner = p.with_name(name + ".owner") if name + ".owner" in names else None
        try:
            st = os.lstat(p)
        except OSError:
            continue
        if owner is None and not (_is_link_stat(st) or stat.S_ISDIR(st.st_mode)):
            continue  # a file with no owner file next to it was never a run's: not ours to remove
        try:
            if _folder_alive(name, owner):
                continue
            _rm_run_dir(p)  # a link itself, a file, or a folder with its contents
        except Exception:  # noqa: BLE001 - clean-up never stops a run; tried again by the next run that starts
            continue
        removed.append(name)
        if owner is not None:
            with contextlib.suppress(OSError):
                owner.unlink()
    for p in entries:  # owner files whose folder is gone and whose run is over
        name = p.name
        if name.endswith(".owner") and _RUN_DIR.match(name[:-6]) and name[:-6] not in names:
            try:
                if not _folder_alive(name[:-6], p):
                    p.unlink()
            except OSError:
                pass
    return removed


@contextlib.contextmanager
def run_temp(suffix: str = "", label: str | None = None):
    """A new, empty temp folder for one suite or probe run, removed afterwards whatever the outcome.
    Dead runs' folders are cleaned up first. An owner file next to the folder (not in it) records this
    process, so a later process with the same pid can't keep it alive. An old folder under this run's name
    that can't be removed (a process still holds it open) is left for a later run, and this run uses a
    new name instead."""
    root = _run_root()
    sweep_temp_root(root)
    sweep_other_roots(root)
    base = f"{task_slug() or 'task'}-{os.getpid()}{suffix}"
    name = base
    for i in range(1, 1000):  # a folder under our own pid is a dead run's, or this process's earlier run's
        if not os.path.lexists(root / name):
            break
        try:
            _rm_run_dir(root / name)
            break
        except Exception:  # noqa: BLE001 - an old folder that can't go is left; this run takes a new name
            name = f"{base}-r{i}"
    d, owner = root / name, root / f"{name}.owner"
    record = {"pid": os.getpid(), "start": str(proc_start(os.getpid()) or ""), "user": _user()}
    _write_record(owner, record, private=True)  # other users of a shared root mustn't be able to change it
    try:
        _mkdir_private(d)  # only this user may open it, whatever a shared root like C:\lh-tmp grants
    except OSError:
        if os.name != "nt":
            raise
        # owner-only permissions couldn't be set: use the user's own TEMP, which is private already
        with contextlib.suppress(OSError):
            owner.unlink()
        alt = Path(tempfile.gettempdir()) / "lh"
        if not _root_usable(alt, shared=False):
            raise
        d, owner = alt / name, alt / f"{name}.owner"
        _write_record(owner, record)
        d.mkdir()
    try:
        yield d
    finally:
        try:
            left = sum(1 for _ in os.scandir(_ext(d)))
            if left > LEFTOVER_LIMIT:
                LEFTOVERS.append((label or ("suite" if not suffix else f"probe{suffix}"), left))
        except OSError:
            pass
        with contextlib.suppress(Exception):  # clean-up never replaces the run's own outcome
            _rm_run_dir(d)
        if not os.path.lexists(d):
            with contextlib.suppress(OSError):
                owner.unlink()  # otherwise kept, so the next run's start can tell the folder is dead


def run_env(tmp: Path) -> dict:
    """clean_env() plus TEMP, TMP and TMPDIR pointing at the run's own folder. Only for the child process:
    clean_env() itself, which the verify reuse key hashes, is unchanged."""
    env = clean_env()
    env.update(TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp))
    return env


@contextlib.contextmanager
def _signals_stop():
    """POSIX, main thread: SIGTERM and SIGHUP end the harness through an exception, so the suite's tree
    (in its own session, out of reach of group signals) is killed before the harness exits."""
    if os.name == "nt" or threading.current_thread() is not threading.main_thread():
        yield
        return
    import signal

    def stop(signum, frame):
        raise SystemExit(128 + signum)

    old = {}
    for name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is not None:
            with contextlib.suppress(OSError, ValueError):
                old[sig] = signal.signal(sig, stop)
    try:
        yield
    finally:
        for sig, h in old.items():
            with contextlib.suppress(OSError, ValueError, TypeError):
                signal.signal(sig, h)


LIVE_RUNS: dict = {}                        # pid -> Popen of every suite or probe this process is running
_LIVE_LOCK = threading.Lock()
_STOPPING = threading.Event()               # set once an interrupt is stopping this process's runs


def stop_live_runs() -> None:
    """Kill every suite or probe this process is running (each with its whole tree), including probes in
    worker threads, and refuse to start more. Called when the command is interrupted."""
    _STOPPING.set()
    with _LIVE_LOCK:
        procs = list(LIVE_RUNS.values())
    for p in procs:
        kill_tree(p.pid)


@contextlib.contextmanager
def _runs_stop_on_interrupt():
    """Around a suite or a batch of probes, in the thread that runs the command: SIGTERM and SIGHUP end
    the harness through an exception (POSIX, main thread), and any interrupt or error kills every run
    this process started before it goes on, so none keeps running (or holds the lock and slot) after it."""
    _STOPPING.clear()
    with _signals_stop():
        try:
            yield
        except BaseException:
            stop_live_runs()
            raise


def _communicate(p, cmd, timeout: int):
    """p.communicate(timeout), in short slices: a wait for a process doesn't return to Python on Windows, so
    a Ctrl-C would otherwise only be handled once the run ends. Retrying after TimeoutExpired loses no
    output. Raises subprocess.TimeoutExpired once `timeout` seconds have passed."""
    end = time.monotonic() + timeout
    while True:
        left = end - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(cmd, timeout)
        try:
            return p.communicate(timeout=min(0.5, left))
        except subprocess.TimeoutExpired:
            continue


def _finish(p):
    """After a kill: collect what the process wrote, without waiting forever on pipes a grandchild holds."""
    try:
        return p.communicate(timeout=30)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        for s in (p.stdout, p.stderr):
            with contextlib.suppress(Exception):
                s.close()
        with contextlib.suppress(Exception):
            p.kill()
        return "", ""


def run_process(cmd: list[str], env: dict, timeout: int, on_start=None, stdin=None) -> tuple[int, str]:
    """Run a suite or probe: (exit code, stdout + stderr). On POSIX it gets its own session so its whole
    tree can be killed. Past `timeout`, or if the harness is interrupted, the tree is killed and the
    exception (subprocess.TimeoutExpired, KeyboardInterrupt, ...) is re-raised."""
    kw = {"start_new_session": True} if os.name != "nt" else {}
    p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=stdin,
                         encoding=UTF8, errors="replace", env=env, **kw)
    with _LIVE_LOCK:
        LIVE_RUNS[p.pid] = p
    try:
        if _STOPPING.is_set():  # the command is being interrupted: started too late, stop it at once
            raise subprocess.SubprocessError("stopped: the command was interrupted")
        with _signals_stop():
            if on_start:
                on_start(p.pid)
            out, err = _communicate(p, cmd, timeout)
    except BaseException:
        kill_tree(p.pid)
        _finish(p)
        raise
    finally:
        with _LIVE_LOCK:
            LIVE_RUNS.pop(p.pid, None)
    return p.returncode, (out or "") + (err or "")


def probe_bases(entries: list[dict]) -> list[Path]:
    """A fresh export of the files the probes recorded, one folder per probe so probes running at the
    same time can't affect each other through it. Outside the task folder (in the harness's own state,
    which agents can't write), for the probes to compare against."""
    d = state_dir(create=True) / f"probe-base-{task_slug() or 'task'}"
    if os.path.lexists(d):
        _rm_tree(d)
    d.mkdir(parents=True)
    files = sorted({f for e in entries for f in e.get("baseline") or []})
    sha = base_commit()[0] if files else ""
    out = []
    for i in range(len(entries)):
        sub = d / str(i + 1)
        sub.mkdir()
        if files:
            export_base(files, sha, root=sub)
        out.append(sub)
    return out


def base_copies() -> list[str]:
    d = ROOT / BASE_DIR
    return sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()) if d.is_dir() else []


def cmd_baseline(args):
    contract()
    sha, label = base_commit()
    tree = base_tree(sha)
    wanted, missing = [], []
    for raw in args.paths:
        p = Path(raw)
        if p.is_absolute():
            try:
                p = p.resolve().relative_to(ROOT)
            except ValueError:
                die(f"{raw} is outside the task folder {ROOT}")
        p = p.as_posix().strip("/")
        hits = sorted(tree) if p in ("", ".") else \
            sorted(f for f in tree if f == p or f.startswith(p + "/") or fnmatch.fnmatch(f, p))
        (wanted.extend(hits) if hits else missing.append(raw))
    if missing:
        die(f"not in the base commit {sha[:8]} ({label}): {', '.join(missing)}. Paths are relative to the task "
            "folder; a file this task created has no base version.")
    closure = import_closure(wanted, tree, lambda f: blob(sha, f).decode(UTF8, "replace"))
    if args.out:
        # A folder of the caller's own, e.g. one per parallel sweeper: never inside the repo or a task,
        # so it can't show up in the code under test, the task's base copies or the audit trail.
        out = Path(args.out).expanduser().resolve()
        no_go = [(ROOT, "the task folder"), (main_checkout(), "the main checkout"), (common_dir(), "the git folder")]
        no_go += [(Path(w["worktree"]), "a task folder") for w in worktrees() if w.get("worktree")]
        for where, what in no_go:
            if is_within(out, where):
                die(f"--out {args.out} is inside {what} ({where}); pick a folder outside the repository, "
                    "e.g. in your temp folder")
        # Only a new or empty folder: nothing already there is ever replaced or removed.
        if _is_link(Path(args.out).expanduser()) or (os.path.lexists(out) and not out.is_dir()):
            die(f"--out {args.out} is a link or a file; give a new or empty folder")
        if out.is_dir() and any(out.iterdir()):
            die(f"--out {args.out} isn't empty; give a new or empty folder (one per sweep)")
        out.mkdir(parents=True, exist_ok=True)
        files = export_base(closure, sha, root=out)
        TEL.update(files=len(files), out=True)
        print(f"✓ {len(files)} base-commit file(s) from {sha[:8]} ({label}) in {out}:"
              + "".join(f"\n  {f}" for f in files[:40]) + (f"\n  … {len(files) - 40} more" if len(files) > 40 else "")
              + f"\nPass this folder to your sweep as its first argument. {BASE_DIR}/ in the task folder is untouched; "
                "`probe add` saves the base files that are in it, so run `baseline` without --out before saving a probe.")
        return
    ensure_excludes([])  # tasks started before 1.7 lack the BASE_DIR line
    files = export_base(closure, sha)
    TEL.update(files=len(files))
    shown = "".join(f"\n  {f}" for f in files[:40]) + (f"\n  … {len(files) - 40} more" if len(files) > 40 else "")
    print(f"✓ {len(files)} base-commit file(s) from {sha[:8]} ({label}) in {ROOT / BASE_DIR}:{shown}\n"
          "Run the old and the new code side by side, e.g. the same snippet in a separate process with its working "
          f"directory at {BASE_DIR}/ (a saved probe gets a fresh export of these files as the argument after the "
          f"script). Tests must not read {BASE_DIR}/ at run time (it isn't in CI, and the harness moves it out of "
          "the task folder while the suite runs): generate a golden file under the test folder from it instead.")


# Saved probes: a reviewer's sweep that found a defect, kept in the audit trail (agents can't change
# it) and re-run by every `verify`, so a finding becomes a permanent check.
PROBES = "probes.json"
PROBE_TIMEOUT = DEFAULT_CONFIG["probe_timeout"]  # the default; a task's config can set its own
PROBE_RUNNERS = {".py": ["python", "{file}", "{base}"], ".sh": ["sh", "{file}", "{base}"],
                 ".js": ["node", "{file}", "{base}"], ".mjs": ["node", "{file}", "{base}"],
                 ".cjs": ["node", "{file}", "{base}"]}


def probes() -> list[dict]:
    raw = state_file(state_ref(), PROBES)
    try:
        data = json.loads(raw) if raw.strip() else []
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def probe_cmd(entry: dict, path: Path, base: Path | None = None) -> list[str]:
    """The probe's command: `{file}` is the probe script, `{base}` the base-commit copies' folder (both
    appended, in that order, when --run leaves them out). The base path is an argument, never an
    environment variable, so the code under test inherits no marker of a probe run."""
    run = list(entry.get("run") or PROBE_RUNNERS.get(Path(entry["file"]).suffix.lower(), ["{file}", "{base}"]))
    for key in ("{file}", "{base}"):
        if not any(key in a for a in run):
            run.append(key)
    cmd = [a.replace("{file}", str(path)).replace("{base}", str(base or ROOT / BASE_DIR)) for a in run]
    if cmd[0] in ("python", "python3", "py"):
        cmd[0] = sys.executable
    return cmd


def _is_link(p: Path) -> bool:
    """A symlink or a Windows junction (on every Python version: its real path isn't under its parent's)."""
    if p.is_symlink():
        return True
    if not os.path.lexists(p):
        return False
    real, expect = os.path.realpath(p), os.path.join(os.path.realpath(p.parent), p.name)
    return os.path.normcase(real) != os.path.normcase(expect)


def _unlink_entry(p: Path):
    """Remove a file, a symlink or a junction itself, never what a link points to."""
    if os.path.isfile(p) and not _is_link(p):
        os.chmod(p, stat.S_IWRITE | stat.S_IREAD)  # a read-only file on Windows
    try:
        p.unlink()
    except (IsADirectoryError, PermissionError, OSError):
        os.rmdir(p)  # a junction, or a link to a folder on Windows


def _rm_tree(p: Path):
    """Delete a folder without ever following a symlink or junction inside it."""
    if _is_link(p) or not p.is_dir():
        _unlink_entry(p)
        return
    for child in p.iterdir():
        _rm_tree(child)
    p.rmdir()


def reset_base_dir():
    """BASE_DIR must be a real folder in the task folder: remove a link or a file standing in its place."""
    d = ROOT / BASE_DIR
    if os.path.lexists(d) and (_is_link(d) or not d.is_dir()):
        _unlink_entry(d)


def run_probes(entries: list[dict]) -> list[tuple[dict, int, str]]:
    """Run saved probes against fresh base copies outside the task folder, with the task's own
    .light-harness-base/ moved aside: [(entry, exit code, output)]."""
    if not entries:
        return []
    cfg = load_config()
    timeout, workers = probe_timeout(cfg), min(probe_workers(), len(entries))
    with base_hidden(), _runs_stop_on_interrupt():
        bases = probe_bases(entries)
        if workers == 1:
            return [(e, *run_probe(e, b, timeout, n)) for n, (e, b) in enumerate(zip(entries, bases), 1)]
        ex = ThreadPoolExecutor(max_workers=workers)
        try:  # results in saved order, whichever ends first
            futures = [ex.submit(run_probe, e, b, timeout, n) for n, (e, b) in enumerate(zip(entries, bases), 1)]
            return [(e, *f.result()) for e, f in zip(entries, futures)]
        except BaseException:
            stop_live_runs()  # before waiting for the workers, so an interrupt ends the command promptly
            raise
        finally:
            ex.shutdown(wait=True, cancel_futures=True)


def run_probe(entry: dict, base: Path, timeout: int | None = None, n: int = 1) -> tuple[int, str]:
    """Run a saved probe from its audit-trail copy (working directory: the task folder; the base-commit
    copies' folder `base` as its argument after the script). Exit 0: its defect class is gone; 1: it
    found differences; anything else: the probe broke."""
    timeout = timeout or probe_timeout(load_config())
    content = state_file(state_ref(), entry["file"])
    pdir = ROOT / LIVE / "probes"
    pdir.mkdir(parents=True, exist_ok=True)
    path = pdir / entry["file"]
    path.write_bytes(content.encode(UTF8))
    cmd = probe_cmd(entry, path, base)
    # nothing in the environment marks a probe run (no session or harness markers either); its own temp
    # folder; past its timeout its whole process tree is killed
    with run_temp(f"-p{n}", label=f"probe {entry.get('id', n)}") as tmp:
        try:
            return run_process(cmd, run_env(tmp), timeout, stdin=subprocess.DEVNULL)
        except FileNotFoundError as e:
            return 127, f"can't run {cmd[0]}: {e}"
        except subprocess.TimeoutExpired:
            return 124, f"timed out after {timeout}s"


def cmd_probe(args):
    text = contract()
    if args.action == "list":
        ps = probes()
        if not ps:
            print("No saved probes for this task.")
        for p in ps:
            run = " ".join(p.get("run") or PROBE_RUNNERS.get(Path(p["file"]).suffix.lower(), ["?"]))
            print(f"{p['id']:<10} {p['issue']:<8} {p['file']:<28} {run:<22} saved {p.get('added', '?')}")
        return
    if args.action == "run":
        ps, bad = probes(), 0
        if not ps:
            print("No saved probes for this task.")
        for p, rc, out in run_probes(ps):
            bad += rc != 0
            print(f"{'✗' if rc else '✓'} {p['id']} ({p['issue']}): exit {rc}" + (f"\n{tail(out, 15)}" if rc else ""))
        TEL.update(probes=len(ps), failing=bad)
        sys.exit(1 if bad else 0)
    if args.action == "promote":
        st = get_status(text)
        if st not in ("Build", "Rework"):
            die(f"status is {st}; probes are promoted in Build or Rework: before review, or after a FAIL sends the "
                "task back (the promoted test is a commit, and `verdict pass` refuses when tracked files changed "
                "during Review)")
        ps = probes()
        hit = next((p for p in ps if p["id"].lower() == (args.target or "").lower()), None)
        if not hit:
            die(f"no saved probe {args.target!r} (see `light-harness probe list`)")
        if not args.test:
            die("name the regression test that keeps the probe's defect class: --test <path>")
        rel = Path(args.test)
        rel = (rel.resolve().relative_to(ROOT.resolve()) if rel.is_absolute() and is_within(rel, ROOT) else rel)
        rel = rel.as_posix()
        if not (ROOT / rel).is_file():
            die(f"test file not found: {rel}")
        cfg = load_config()
        if not matches(rel, cfg["test_globs"]) or matches(rel, cfg["always_allowed"]):
            die(f"{rel} isn't a test file (it doesn't match test_globs in {LIVE}/config.json); promote the probe "
                "to a regression test in the suite")
        if rel not in git("ls-files", "-z", "--", rel, check=False).split("\0"):
            die(f"{rel} isn't tracked; commit the promoted test as a step-N commit first")
        if rel not in task_test_files(cfg):
            die(f"{rel} wasn't added or changed in this task; the promoted test is this task's own regression "
                "test for the probe's defect class")
        body = (ROOT / rel).read_text(encoding=UTF8, errors="ignore")
        if not probe_referenced({"id": hit["id"]}, body):
            die(f"{rel} doesn't name the probe {hit['id']}; name it in the test (its docstring or title)")
        hit["promoted"] = {"test": rel, "when": now()}
        record(f"harness: probe-promoted {hit['id']} to {rel}", {PROBES: json.dumps(ps, indent=2) + "\n"})
        TEL.update(issue=hit["issue"])
        print(f"✓ Probe {hit['id']} promoted to the regression test {rel}. `verify` still runs the probe while "
              "the task is open.")
        return
    if args.action == "waive":
        require_human("probe waive")
        if not args.reason:
            die("probe waive needs --reason \"...\" (why this probe isn't kept as a regression test)")
        ps = probes()
        hit = next((p for p in ps if p["id"].lower() == (args.target or "").lower()), None)
        if not hit:
            die(f"no saved probe {args.target!r} (see `light-harness probe list`)")
        hit["waived"] = {"reason": args.reason, "by": args.name or "", "when": now()}
        record(f"harness: probe-waived {hit['id']}" + (f" by {args.name}" if args.name else "") + f": {args.reason}",
               {PROBES: json.dumps(ps, indent=2) + "\n"})
        TEL.update(reason_given=args.reason[:200])
        print(f"✓ Probe {hit['id']} waived: it isn't kept as a regression test. `verify` still runs it while the "
              "task is open.")
        return
    if args.action == "drop":
        require_human("probe drop")
        if not (args.name and args.reason):
            die("probe drop needs --name \"Full Name\" and --reason \"...\"")
        ps = probes()
        hit = next((p for p in ps if p["id"].lower() == (args.target or "").lower()), None)
        if not hit:
            die(f"no saved probe {args.target!r} (see `light-harness probe list`)")
        rest = [p for p in ps if p is not hit]
        record(f"harness: probe-dropped {hit['id']} by {args.name}: {args.reason}",
               {PROBES: json.dumps(rest, indent=2) + "\n", hit["file"]: None})
        TEL.update(reason_given=args.reason[:200])
        print(f"✓ Probe {hit['id']} dropped; `verify` no longer runs it.")
        return
    # add
    st = get_status(text)
    if st not in ("Build", "Review", "Rework"):
        die(f"status is {st}; probes are saved in Build, Review or Rework")
    iid = (args.issue or "").strip().upper()
    if not iid:
        die("name the issue the probe checks: --issue RV-n")
    if not any(r["id"].upper() == iid for r in issue_rows(text)):
        die(f"no issue {iid} in §11.2; log the issue, with its Class, before saving its probe")
    src = Path(args.target) if args.target else None
    if not src or not src.is_file():
        die(f"probe script not found: {args.target}")
    data = src.read_bytes()
    if len(data) > 512 * 1024:
        die("the probe is larger than 512 KB; keep a probe a small, self-contained script")
    try:
        content = data.decode(UTF8)
    except UnicodeDecodeError:
        die("the probe must be a UTF-8 text script")
    ext = src.suffix.lower()
    run = shlex.split(args.run, posix=os.name != "nt") if args.run else None
    if run and os.name == "nt":
        run = [a[1:-1] if len(a) > 1 and a[0] == a[-1] and a[0] in "\"'" else a for a in run]
    if not run and ext not in PROBE_RUNNERS:
        die(f"no default runner for {ext or 'a file without an extension'}; pass --run \"<command> {{file}}\"")
    n = 1 + sum(s.startswith(f"harness: probe-saved {iid}.") for _, _, s in harness_log())
    pid = f"{iid}.{n}"
    entry = {"id": pid, "issue": iid, "file": f"probe-{pid.lower()}{ext}", "run": run, "baseline": base_copies(),
             "added": now(), "stage": st}
    exe = probe_cmd(entry, src)[0]
    if not (shutil.which(exe) or Path(exe).is_file()):
        die(f"can't find the probe's runner {exe!r}; fix --run (nothing was saved)")
    record(f"harness: probe-saved {pid} for {iid}",
           {PROBES: json.dumps(probes() + [entry], indent=2) + "\n", entry["file"]: content})
    _, rc, out = run_probes([entry])[0]
    TEL.update(issue=iid, failing=int(rc != 0))
    print(f"✓ Probe {pid} saved for {iid} ({entry['file']}, kept in the task's audit trail). `verify` re-runs it "
          f"from now on and fails while it fails.\n  Now: {'fails' if rc else 'passes'} (exit {rc})\n{tail(out, 10)}"
          + ("" if entry["baseline"] else f"\n  Note: no base-commit copies were in {BASE_DIR}/ when it was saved, so "
             "verify restores none for it. If it reads them, run `light-harness baseline` first and save it again."))


def probe_referenced(entry: dict, text: str) -> bool:
    """The text names the probe's id (RV-1.1) or its issue (RV-1) as a whole id (not RV-12 or XRV-1)."""
    ids = "|".join(re.escape(x) for x in (entry.get("id", ""), entry.get("issue", "")) if x)
    return bool(ids) and re.search(rf"(?<![A-Za-z0-9])(?:{ids})(?![0-9])", text) is not None


def promoted_test_problem(entry: dict, cfg: dict | None, tree: str | None = None) -> str | None:
    """What makes a promoted probe's regression test no longer keep it, or None: the test must still be a test
    file (test_globs; skipped when `cfg` is None), tracked (in `tree`, a commit, when given; else in the index
    and on disk) and naming the probe. The promote record alone isn't enough: the test can be deleted or
    edited after it."""
    rel = str((entry.get("promoted") or {}).get("test") or "")
    pid = entry.get("id", "?")
    if not rel:
        return "its promote record names no test"
    if cfg is not None and (not matches(rel, cfg.get("test_globs") or [])
                            or matches(rel, cfg.get("always_allowed") or [])):
        return f"its promoted test {rel} is not a test file (it doesn't match test_globs)"
    if tree:
        there = subprocess.run(["git", "cat-file", "-e", f"{tree}:{rel}"], cwd=str(ROOT),
                               capture_output=True).returncode == 0
        text = state_file(tree, rel) if there else None
    else:
        there = (ROOT / rel).is_file() and rel in git("ls-files", "-z", "--", rel, check=False).split("\0")
        text = (ROOT / rel).read_text(encoding=UTF8, errors="ignore") if there else None
    if text is None:
        return f"its promoted test {rel} isn't tracked any more (deleted?)"
    if not probe_referenced(entry, text):
        return f"its promoted test {rel} no longer names {pid}"
    return None


def unkept_probes(entries: list[dict], cfg: dict | None = None, tree: str | None = None,
                  check: bool = False) -> list[str]:
    """Saved probes that are neither promoted to a regression test nor waived by a human: their ids, and with
    `check`, also each promoted probe whose test no longer keeps it (`id (why)`, see promoted_test_problem)."""
    out = []
    for p in entries:
        if not isinstance(p, dict) or p.get("waived"):
            continue
        if not p.get("promoted"):
            out.append(p.get("id", "?"))
        elif check and (why := promoted_test_problem(p, cfg, tree)):
            out.append(f"{p.get('id', '?')} ({why})")
    return out


KEEP_HINT = ("promote each to a tracked regression test with `light-harness probe promote <id> --test <path>` "
             "(a step-N commit, before review), or ask the human to run `light-harness probe waive <id> --reason ...`")


# Review issues and their defect class
def issue_rows(text: str | None = None) -> list[dict]:
    """§11.2 rows as dicts keyed by the header's first word, lowercased (id, severity, status, area,
    class, description, ref). Older contracts have no Class column: their class is ""."""
    rows, head = [], None
    for line in block("issues", text).splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        body = line[1:-1] if line.endswith("|") and not line.endswith("\\|") else line[1:]
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", body)]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if head is None:
            head = [m.group(0) if (m := re.match(r"\w+", c.lower())) else f"col{i}" for i, c in enumerate(cells)]
            continue
        if not any(filled(c) for c in cells[1:]):
            continue
        row = {k: (cells[i] if i < len(cells) else "") for i, k in enumerate(head)}
        for k in ("id", "severity", "status", "class"):
            row.setdefault(k, "")
        rows.append(row)
    return rows


class_name = telemetry.class_name
same_class_reopened = telemetry.same_class_reopened


def issue_rounds(slug: str) -> list[list[dict]]:
    """The §11.2 issues each time a review started and at each verdict, oldest first (audit trail)."""
    out = git("log", "--first-parent", "--reverse", "--format=%H%x09%s", REF_TASKS + slug, check=False)
    return [issue_rows(state_file(sha, "contract.md")) for sha, _, subj in (l.partition("\t") for l in out.splitlines())
            if subj.startswith(("harness: verdict", "harness: review-requested"))]


# Over-fit check: a rework regression test whose inputs are all quoted from its issue
_TEST_DEF = re.compile(r"\s*(?:async\s+)?def\s+test|\s*class\s+Test|\s*(?:it|test)(?:\.\w+)?\s*\(")
_TRIPLE = re.compile(r'("""|\'\'\')(.*?)\1', re.S)
_LITERAL = re.compile(r"""(['"`])((?:\\.|(?!\1).)*?)\1""")
_IDS = re.compile(r"\b(?:AC|BR|EX|RV|R)-\d+\b")


def test_chunks(src: str) -> list[str]:
    """A test file split into one chunk per test (a test function with its decorators, or an it()/test()
    call); text before the first test is a chunk of its own."""
    chunks, cur, in_deco = [], [], False
    for line in src.splitlines():
        if line.strip().startswith("@"):
            if not in_deco:
                if cur:
                    chunks.append(cur)
                cur, in_deco = [], True
        elif in_deco and re.match(r"\s*(?:async\s+)?(?:def|class)\s", line):
            in_deco = False  # the decorated function, test or helper (a fixture), stays with its decorators
        elif _TEST_DEF.match(line):
            if cur:
                chunks.append(cur)
            cur = []
        cur.append(line)
    if cur:
        chunks.append(cur)
    return ["\n".join(c) for c in chunks]


def overfit_warnings(issues: list[dict], files: dict) -> list[str]:
    texts = {r["id"].upper(): " ".join(r.values()) for r in issues if r.get("id")}
    out = []
    for path, src in files.items():
        for chunk in test_chunks(src):
            ids = sorted({i.upper() for i in re.findall(r"\bRV-\d+\b", chunk)} & set(texts))
            if not ids:
                continue
            lits = [m.group(2) for m in _LITERAL.finditer(_TRIPLE.sub("", chunk))]
            lits = [l for l in lits if len(l.strip()) >= 4 and not _IDS.search(l)]
            m = re.search(r"def\s+(test\w*)", chunk) or re.search(r"\b(?:it|test)\s*\(\s*['\"`]([^'\"`]*)", chunk)
            name = m.group(1) if m else "a test"
            for iid in ids:
                if lits and all(l in texts[iid] for l in lits):
                    out.append(f"Over-fit (review): {path} {name} for {iid} only uses inputs quoted in the issue "
                               f"({len(lits)} value(s)); a regression test should cover the class's dimensions")
    return out


# --- gate checks --------------------------------------------------------------
def check_init(text: str) -> list[str]:
    if not block_span(text, "plan"):
        return ["contract.md is missing the harness:plan block that holds §1–§8"]
    p = []
    if not filled(re.sub(r"\*\*[^*]+\*\*", "", block("goal", text))):
        p.append("§1 Task is empty")
    if not table_rows("examples", text):
        p.append("§3 needs at least one example")
    if not acs(text):
        p.append("§4 needs at least one acceptance criterion (AC-n: ...)")
    return p


def check_plan(text: str, *, cfg: dict | None = None) -> list[str]:
    """Validate a plan with the supplied effective config, or load the live config by default."""
    p = check_init(text)
    if not table_rows("risks", text):
        p.append("§7.2 has no risks (if truly none, add a row saying so and why)")
    if not table_rows("impact", text):
        p.append("§7.3 impact analysis is empty")
    if not scope_globs(text):
        p.append("§8.1 files-in-scope is empty")
    steps = list_items("steps", text)
    if not steps:
        p.append("§8.3 has no implementation steps")
    plan_refs = block("steps", text) + block("test-strategy", text)
    missing = [a for a in acs(text) if not re.search(rf"\b{a}\b", plan_refs)]
    if missing:
        p.append(f"ACs not covered by §8.3 steps / §8.4 test strategy: {', '.join(missing)}")
    try:
        if cfg is None:
            cfg = load_config()
        cmd_files_problem = test_cmd_files_problem(cfg) or test_file_globs_problem(cfg)
        if "test_cmd_targeted" in cfg:
            try:
                regression_plan(cfg, text)
            except ValueError as e:
                p.append(str(e))
    except (OSError, ValueError, TypeError, AttributeError):  # an unreadable config fails elsewhere, as before
        cmd_files_problem = None
    if cmd_files_problem:
        p.append(cmd_files_problem)
    return (p + sweep_plan_problems(text) + level_problems(text) + small_plan_problems(text)
            + failsafe_problems(text) + scope_plan_problems(text))


# --- task levels, review rounds and the review tree (#22) ----------------------
LEVELS = ("small", "standard", "critical")
SMALL_QUESTION_CAP = 5
SMALL_SAMPLE_CAP = 200
GOLDEN_LIMIT = 200 * 1024          # bytes
FOLLOW_UP_ROUND = 3
REVIEW_TREE = "review-tree.json"   # file in the `harness: review-requested` audit-trail commit


_LEVEL_LINE = re.compile(r"^\s*(?:\*\*|__)?Level\s*:\s*(?:\*\*|__)?\s*(.*)$", re.I | re.M)


def _level_value(text: str | None) -> str | None:
    """The Level value as written in §1 (its first word), or None when there's no line or only the
    template's <placeholder>."""
    m = _LEVEL_LINE.search(block("goal", text))
    if not m:
        return None
    v = re.sub(r"<[^>]*>", "", m.group(1)).strip()
    v = re.split(r"\s+[—–-]\s+|\s+|[—–]", v, maxsplit=1)[0].strip("*_`.,;:")
    return v or None


def task_level(text: str | None = None) -> str:
    """'small' | 'standard' | 'critical' from §1's `**Level:**` line. No line, the placeholder or an
    unknown value -> 'standard'."""
    v = (_level_value(text) or "").lower()
    return v if v in LEVELS else "standard"


def level_problems(text: str) -> list[str]:
    """[] unless the Level value is filled and not one of LEVELS."""
    v = _level_value(text)
    if v is None or v.lower() in LEVELS:
        return []
    return [f"§1 Level is '{v}'; use small, standard or critical"]


def _section6(text: str | None) -> str:
    plan = block("plan", text)
    m = re.search(r"^##\s*6\b[^\n]*\n(.*?)(?=^##\s*7\b|\Z)", plan, re.S | re.M)
    return m.group(1) if m else ""


def open_questions(text: str | None = None) -> list[str]:
    """Top-level filled bullets in §6, in order."""
    out = []
    for line in _section6(text).splitlines():
        m = _BULLET.match(line)
        if m and not m.group(1) and filled(re.sub(r"[—–]", "", m.group(2))):  # `<question> — <answer>` is empty
            out.append(m.group(2).strip())
    return out


_SEED = re.compile(r"\bseed\s*:[ \t]*[^\s<]", re.I)
_SAMPLE = re.compile(r"\bsample\s*:[ \t]*([^\s<]*)", re.I)


def _sample_issue(entry: str) -> str | None:
    """What is wrong with a small task's sweep entry, or None."""
    seed = _SEED.search(entry)
    sm = _SAMPLE.search(entry)
    raw = sm.group(1).rstrip(",;.") if sm else ""
    if not seed and not raw:
        return "it has no `seed:` and no `sample:`"
    if not raw:
        return "it has no `sample:`"
    if not re.fullmatch(r"\d[\d,_]*", raw):
        return f"its `sample:` isn't a number: {raw}"
    if int(re.sub(r"[,_]", "", raw)) > SMALL_SAMPLE_CAP:
        return f"it says sample: {raw}"
    if not seed:
        return "it has no `seed:`"
    return None


def small_plan_problems(text: str) -> list[str]:
    """The small-task caps on §6 questions and §8.4 sweep entries ([] unless the level is small)."""
    if task_level(text) != "small":
        return []
    p = []
    n = len(open_questions(text))
    if n > SMALL_QUESTION_CAP:
        p.append(f"§6 has {n} open questions; a small task allows {SMALL_QUESTION_CAP}. Decide the rest and list "
                 "them under Assumptions in §7.1.")
    for br, s in rule_specs(text).items():
        if s["kind"] not in SPACE_KINDS or s.get("critical"):
            continue
        for entry in sweep_entries(text, br):
            issue = _sample_issue(entry)
            if issue:
                p.append(f"{br}: on a small task its §8.4 [sweep] entry needs a fixed `seed:` and a `sample:` of at "
                         f"most {SMALL_SAMPLE_CAP} cases ({issue}); tag the rule `[Invariant, critical]` or "
                         "`[Preservation, critical]` to sweep it in full")
                break
    return p


_SKIP_TYPE = re.compile(r"skip|reus|cach|\bnot\s+(?:re-?)?run|\bisn'?t\s+(?:re-?)?run|\bnever\s+(?:re-?)?runs?\b|"
                        r"bypass|omit|\bstale\b", re.I)


def failsafe_problems(text: str) -> list[str]:
    """[Invariant] rules whose Unacceptable failure is a skip, reuse, cache or not-run, without `Fail-safe:`."""
    return [f"{br} [Invariant]: its Unacceptable failure is something skipped, reused, cached or not run, so it "
            "needs a `Fail-safe:` sub-bullet (on doubt or any error, do the full work)"
            for br, s in rule_specs(text).items()
            if s["kind"] == "Invariant" and _SKIP_TYPE.search(s["fields"].get("unacceptable failure", ""))
            and "fail-safe" not in s["fields"]]


def oversized_test_files(files: list[str], root: Path | None = None) -> list[tuple[str, int]]:
    """(path, bytes) for each existing file larger than GOLDEN_LIMIT, in order."""
    root = root if root is not None else ROOT
    out = []
    for f in files:
        p = root / f
        try:
            if p.is_file() and (n := p.stat().st_size) > GOLDEN_LIMIT:
                out.append((f, n))
        except OSError:
            continue
    return out


def human_size(n: int) -> str:
    """`1.65 MB` / `340 KB` (base 1024)."""
    return f"{n / 1024 / 1024:.2f} MB" if n >= 1024 * 1024 else f"{round(n / 1024)} KB"


def review_round(text: str | None = None) -> int:
    """1 + the number of status-log lines containing '→ Rework'."""
    return 1 + sum("→ Rework" in line for line in block("status-log", text).splitlines())


_DIRECTION = re.compile(r"\bdirection\s*:\s*(more work|wrong result)\b", re.I)


def issue_direction(row: dict) -> str | None:
    """'more work' | 'wrong result' | None, from any cell of an issues row."""
    for cell in row.values():
        m = _DIRECTION.search(str(cell))
        if m:
            return m.group(1).lower()
    return None


def is_follow_up(status: str) -> bool:
    return re.sub(r"[\s_-]+", "-", status.strip().lower()) == "follow-up"


def follow_ups(rows: list[dict]) -> list[dict]:
    """The issues rows whose status is Follow-up."""
    return [r for r in rows if is_follow_up(r.get("status", ""))]


_FINDING_FIELD = re.compile(r"(?:^|;\s*)(scope|impact)\s*:\s*([^;]*)", re.I)
_FINDING_SCOPES = {"supported", "fallback", "outside", "uncertain"}
_BLOCKING_IMPACTS = {"contract violation", "regression", "unsafe"}
_FOLLOW_UP_EVENT = "harness: follow-up-accepted"
_FOLLOW_UP_FILE = "follow-up-accepted.json"
_FINDING_SCHEMA_MARKER = "<!-- harness:finding-scope-impact-v1 -->"


def finding_schema_approved(text: str | None = None) -> bool:
    return _FINDING_SCHEMA_MARKER in block("plan", text)


def finding_fields(row: dict) -> dict:
    """Read the structured scope and impact labels in a §11.2 description."""
    fields = {}
    for key, value in _FINDING_FIELD.findall(row.get("description", "")):
        key = key.lower()
        fields[key] = value.strip().lower() if key not in fields else ""
    return fields


def finding_blocks(fields: dict) -> bool:
    return (fields.get("scope") in {"supported", "fallback", "uncertain"}
            or fields.get("impact") in _BLOCKING_IMPACTS)


def finding_problems(row: dict, fields: dict, rules: dict, approved_acs: set[str],
                     *, require_evidence: bool) -> list[str]:
    refs = re.split(r"\s*,\s*", row.get("ref", "").upper())
    approved_refs = approved_acs | {br for br, spec in rules.items() if filled(spec["text"])}
    follow_up = is_follow_up(row["status"])
    problems = []
    if require_evidence or fields or follow_up:
        if not re.fullmatch(r"RV-\d+", row["id"], re.I):
            problems.append("give the finding an RV-n ID")
        if fields.get("scope") not in _FINDING_SCOPES:
            problems.append("state Scope: supported, fallback, outside, or uncertain in the description")
        if fields.get("impact") not in _BLOCKING_IMPACTS | {"benign"}:
            problems.append("state Impact: contract violation, regression, unsafe, or benign in the description")
        if not all(ref in approved_refs or ref == "PLAN" for ref in refs):
            problems.append("reference the affected approved BR, AC or Plan")
        evidence = _DIRECTION.sub("", _FINDING_FIELD.sub("", row.get("description", "")))
        if not filled(evidence.strip(" ;")) or not re.search(r"\w", evidence):
            problems.append("describe the concrete input, expected behavior and observed impact")
        if issue_direction(row) is None:
            problems.append("state Direction: wrong result or Direction: more work")
    if follow_up:
        if (fields.get("scope") != "outside" or fields.get("impact") != "benign"
                or row["severity"].lower() != "low"):
            problems.append("Follow-up requires a Low, benign finding outside the approved scope with its fallback met")
        directions = [direction.lower() for cell in row.values() for direction in _DIRECTION.findall(cell)]
        if directions != ["more work"]:
            problems.append("Follow-up must state only Direction: more work")
        if not all(ref in approved_refs for ref in refs):
            problems.append("Follow-up must cite an approved BR or AC")
        if any(spec["kind"] in SPACE_KINDS for spec in rules.values()) and not any(ref in rules for ref in refs):
            problems.append("Follow-up must cite the affected BR when the approved plan has open-ended rules")
        if any(ref in rules and rules[ref]["kind"] in SPACE_KINDS
               and not all(filled(rules[ref]["fields"].get(key, "")) for key in ("input space", "otherwise"))
               for ref in refs):
            problems.append("Follow-up needs supported inputs and a fallback in the approved open-ended rule")
    return problems


def review_approval():
    """The original approval event and contract. Config amendments do not replace it."""
    row = latest("harness: plan-approved")
    if row is None:
        return "", ""
    return row[1], state_file(row[1], "contract.md")


def prior_blocking_findings(audit: list[tuple[int, str, str]]) -> set[str]:
    snapshots = []
    for _, sha, subject in audit:
        if subject.startswith(("harness: task-start", "harness: verdict pass")):
            break
        if subject.startswith(("harness: verdict fail", "harness: review-requested")):
            snapshots.append(sha)
    blocked = set()
    for sha in reversed(snapshots):
        for row in issue_rows(state_file(sha, "contract.md")):
            fields = finding_fields(row)
            if fields.get("scope") in {"supported", "fallback"} or fields.get("impact") in _BLOCKING_IMPACTS:
                if row["status"].lower() == "resolved":
                    blocked.discard(row["id"].upper())
                else:
                    blocked.add(row["id"].upper())
    return blocked


def follow_up_key(approval_sha: str, round_: int, row: dict) -> dict:
    return {"approval": approval_sha, "round": round_, "finding": row}


def accepted_follow_ups(audit: list[tuple[int, str, str]]) -> dict:
    accepted = {}
    for _, sha, subject in audit:
        if not subject.startswith(_FOLLOW_UP_EVENT + " "):
            continue
        data = _json_or_raw(state_file(sha, _FOLLOW_UP_FILE))
        if isinstance(data, dict) and isinstance(data.get("key"), dict):
            finding = data["key"].get("finding")
            if (isinstance(finding, dict) and isinstance(finding.get("id"), str)
                    and all(isinstance(data.get(k), str) and data[k].strip() for k in ("actor", "reason"))):
                accepted.setdefault(finding["id"], data["key"])
    return accepted


def cmd_accept_follow_up(args):
    require_human("accept-follow-up")
    actor, reason = args.name.strip(), args.reason.strip()
    for label, value in (("--name", actor), ("--reason", reason)):
        if not value or re.search(r"[\r\n]", value):
            die(f"{label} must be nonempty and on one line")

    def candidate(text):
        if get_status(text) != "Review":
            die("accept-follow-up requires Review")
        round_ = review_round(text)
        if round_ < FOLLOW_UP_ROUND:
            die(f"Follow-up is allowed from review round {FOLLOW_UP_ROUND} (this is round {round_})")
        ok, msg, _ = approval_state(text)
        if not ok:
            die(msg)
        approval_sha, approved = review_approval()
        if not approved or plan_hash(approved) != plan_hash(text):
            die("the approved plan snapshot does not match; return to Plan for fresh approval")
        matches = [r for r in issue_rows(text) if r["id"].upper() == args.id.upper()]
        if len(matches) != 1 or not is_follow_up(matches[0]["status"]):
            die(f"{args.id}: expected one finding with status Follow-up")
        row = matches[0]
        problems = finding_problems(row, finding_fields(row), rule_specs(approved), set(acs(approved)),
                                    require_evidence=True)
        if row["id"].upper() in prior_blocking_findings(harness_log()):
            problems.append("earlier blocking findings require verified resolution")
        if problems:
            die(f"{row['id']}: " + "; ".join(problems))
        return follow_up_key(approval_sha, round_, row)

    ref = state_ref()
    tip = ref_sha(ref)
    text = contract()
    key = candidate(text)
    row = key["finding"]
    audit = harness_log()
    if accepted_follow_ups(audit).get(row["id"]) == key:
        print(f"✓ {row['id']} already accepted for review round {key['round']}.")
        return
    print(f"Review round {key['round']}, plan approval {key['approval']}")
    for field, value in row.items():
        print(f"{field.capitalize()}: {value}")
    print(f"Acceptance reason: {reason}")
    confirm("ACCEPT", f'Accept this follow-up as "{actor}"?')

    def before_publish():
        if ref_sha(ref) != tip or candidate(contract()) != key or ref_sha(ref) != tip:
            die("review changed while confirming; run accept-follow-up again")

    payload = {"key": key, "actor": actor, "reason": reason}
    record(f"{_FOLLOW_UP_EVENT} {row['id']} by {actor}: {reason}",
           {"contract.md": text, _FOLLOW_UP_FILE: json.dumps(payload, ensure_ascii=False) + "\n"},
           before_publish=before_publish)
    print(f"✓ Accepted follow-up {row['id']}.")


def gh_issue_command(slug: str, round_: int, row: dict) -> str:
    """`gh issue create --title <q> --body <q>` with shlex-quoted title and body."""
    desc = row.get("description", "")
    title = f"[{slug}] {row.get('id', '')}: {row.get('area', '')}: {desc[:60]}"
    body = (f"{desc} — Severity: {row.get('severity', '')}; Direction: {issue_direction(row) or '-'}; "
            f"Ref: {row.get('ref', '')}. Follow-up from light-harness task {slug}, review round {round_}.")
    return f"gh issue create --title {shlex.quote(title)} --body {shlex.quote(body)}"


def _flat_raw_tree(entries: list, prefix: str = "") -> dict:
    """raw_tree() as {on-disk path: [raw blob id, exec bit]}; an embedded repo, link or uninitialised
    submodule is one entry holding a hash of everything under it. Test-tool cache folders are left out."""
    out = {}
    for e in entries:
        if not isinstance(e, list) or not e or not isinstance(e[0], str):
            # raw_tree's "unreadable" marker: no record can vouch for this tree (verdict uses the git tree)
            raise ValueError(f"the worktree can't be read as it is on disk ({e!r})")
        if len(e) == 4 and isinstance(e[2], str) and not isinstance(e[3], list):
            path, val = prefix + e[1], [e[2], e[3]]
        else:
            path = prefix + e[0]
            val = [hashlib.sha256(json.dumps(e[1:], sort_keys=True, default=str).encode(UTF8)).hexdigest(), None]
        if any(part in CACHE_DIRS for part in path.split("/")):
            continue
        out[path] = val
    return out


def review_tree_record() -> str:
    """JSON {"files": {path: [raw blob id, exec bit]}} of the worktree, for the review-requested record."""
    tree = {"files": _flat_raw_tree(raw_tree(ROOT))}
    if "test_cmd_targeted" in load_config():
        tree["revision"] = git("rev-parse", "HEAD").strip()
    return json.dumps(tree, sort_keys=True)


def review_tree_changes() -> tuple[list[str], str]:
    """(sorted changed paths since Review began, how compared: 'raw' | 'git tree' | 'error').
    The raw record catches line endings, the exec bit and case-only renames, which git's own tree hides.
    A Review entered without a readable record (an older harness, a failed write) is compared by git tree.
    Any other error is reported as a change, so a pass is refused rather than let through."""
    try:
        row = latest("harness: review-requested")
        if not row:
            return ["<tree could not be read: no record of entering Review>"], "error"
        targeting = "test_cmd_targeted" in load_config()
        try:
            reviewed = json.loads(state_file(row[1], REVIEW_TREE) or "null")
            old = reviewed["files"]
            if not isinstance(old, dict) or (targeting and not isinstance(reviewed.get("revision"), str)):
                raise ValueError("not a file map")
        except (ValueError, TypeError, KeyError):
            if targeting:
                return ["<reviewed revision record is missing or invalid>"], "error"
            then = git("rev-parse", f"{snap_of(row[1])}^{{tree}}").strip()
            now_tree = worktree_tree()
            names = git("diff-tree", "-r", "--name-only", "--no-renames", then, now_tree).splitlines()
            return sorted({n for n in names if n and not any(p in CACHE_DIRS for p in n.split("/"))}), "git tree"
        new = _flat_raw_tree(raw_tree(ROOT))
        changed = sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k))
        if "revision" in reviewed and reviewed["revision"] != git("rev-parse", "HEAD").strip():
            changed.append("HEAD revision")
        return changed, "raw"
    except Exception as e:  # noqa: BLE001 (fail-safe: an error refuses the pass)
        return [f"<tree could not be read: {e}>"], "error"


def task_levels(slugs) -> dict:
    """{slug: {"level": str, "questions": int | None}} for `metrics`, from the live contract of a task in
    progress, else the newest contract in its audit trail. A contract that can't be read counts as
    standard with questions None (shown as `-`)."""
    try:
        live = {s: p / LIVE / "contract.md" for s, p in tasks_in_progress()}
    except Exception:  # noqa: BLE001
        live = {}
    out = {}
    for slug in slugs:
        try:
            p = live.get(slug)
            text = p.read_text(encoding=UTF8) if p and p.is_file() else state_file(REF_TASKS + slug, "contract.md")
            if not text.strip():
                raise ValueError("no contract")
            out[slug] = {"level": task_level(text), "questions": len(open_questions(text))}
        except Exception:  # noqa: BLE001
            out[slug] = {"level": "standard", "questions": None}
    return out


def approval_state(text: str | None = None, *, check_config: bool = False):
    """Return (ok, message, log_index)."""
    row = latest("harness: plan-approved")
    # A Done task that was reopened starts again at its PASS verdict; an older approval is stale.
    markers = ("harness: task-start",) + (() if get_status(text) == "Done" else ("harness: verdict pass",))
    start = next((r for r in harness_log() if r[2].startswith(markers)), None)
    if not row or (start and start[0] < row[0]):
        return False, "plan has not been approved by a human", None
    m = re.search(r"\[plan:([0-9a-f]+)\]", row[2])
    current = plan_hash(text)
    if not m or m.group(1) != current:
        return False, (f"plan changed after approval (approved {m.group(1) if m else '?'}, "
                       f"current {current}); re-approval required"), row[0]
    if check_config:
        if plan_hash(state_file(row[1], "contract.md")) != current:
            return False, "the approval snapshot does not match its plan hash; re-approval required", row[0]
        effective = effective_approved_row()
        approved = state_file(effective[1], "config.json") or None
        live = _approval_config_text()
        if (approved is None) != (live is None) or not _same(_json_or_raw(approved or ""), _json_or_raw(live or "")):
            return False, "config.json changed after the plan was approved; run `approve` in Plan", row[0]
    return True, row[2].removeprefix("harness: "), row[0]


def redgate_state():
    """Return (ok, message, state sha of the red-gate event)."""
    ok, msg, appr_idx = approval_state()
    rg = latest("harness: red-gate")
    if not rg:
        return False, "red gate has not been passed", None
    if appr_idx is None or rg[0] > appr_idx:
        return False, "red gate predates the current plan approval; run it again", None
    unlock = latest("harness: tests-unlocked")
    if unlock and unlock[0] < rg[0]:
        return False, "tests were unlocked after the red gate; re-run the red gate", None
    return True, f"red gate at {snap_of(rg[1])[:8]}", rg[1]


def test_files(cfg) -> list[str]:
    return [f for f in all_files() if matches(f, cfg["test_globs"]) and not matches(f, cfg["always_allowed"])]


def reported_test_path(source: str) -> str | None:
    try:
        return (ROOT / source.replace("\\", "/")).resolve().relative_to(ROOT).as_posix()
    except (OSError, ValueError, RuntimeError):
        return None


def targeted_junit_identity(testcase, parents) -> tuple[str, str | None]:
    """Qualify Node's generic classname with its source file and enclosing describe blocks."""
    classname = testcase.get("classname", "")
    source = testcase.get("file")
    suites = []
    parent = parents.get(testcase)
    while parent is not None:
        if label := parent.get("name"):
            suites.append(label)
        parent = parents.get(parent)
    # Older Node reporters can identify the file via a path-named describe instead of a file attribute.
    file_suites = {label: reported_test_path(label) for label in suites
                   if Path(label).suffix.lower() in CODE_EXT and (ROOT / label).is_file()}
    if not source and file_suites:
        source = next(iter(file_suites))
        if classname != "test":
            classname = source
    if classname == "test" and source:
        path = reported_test_path(source)
        classname = path if path is not None else source.replace("\\", "/")
        context = [label for label in reversed(suites)
                   if label not in file_suites or file_suites[label] != path]
        if context:
            # Keep the test title after the first double colon for tagged sweep recognition.
            classname += "." + json.dumps(context).replace(":", r"\u003a")
    return f"{classname}::{testcase.get('name', '')}", source


def run_tests(cfg, files=None):
    """Run the test command and read its JUnit report: (rc, out, {id: outcome}). With `files` (paths
    relative to the task folder, or absolute), the command is `test_cmd_files` with its `{files}` argument
    replaced by one argument per file (issue #31); otherwise `test_cmd`."""
    if files is None:
        cmd = list(cfg["test_cmd"])
    else:
        cmd = []
        for a in cfg["test_cmd_files"]:
            cmd.extend(files if a == "{files}" else [a])
    if any(isinstance(a, str) and "{concurrency}" in a for a in cmd):
        n = str(concurrency())
        cmd = [a.replace("{concurrency}", n) if isinstance(a, str) else a for a in cmd]
    if cmd and cmd[0] in ("python", "python3", "py"):
        cmd[0] = sys.executable  # same interpreter as the harness (portable across OSes/venvs)
    junit_path = ROOT / cfg["junit_path"] if cfg.get("junit_path") else JUNIT
    if cfg.get("junit_arg"):
        cmd.append(cfg["junit_arg"].format(path=str(junit_path)))
    timeout = suite_timeout(cfg)
    results, where = {}, {}
    targeting = "test_cmd_targeted" in cfg
    try:  # Hold the task's run lock through the report read so concurrent checks cannot swap reports.
        with base_hidden(), run_temp() as tmp, _runs_stop_on_interrupt():
            junit_path.parent.mkdir(parents=True, exist_ok=True)
            junit_path.unlink(missing_ok=True)
            rc, out = run_process(cmd, run_env(tmp), timeout, on_start=note_suite)
            if junit_path.exists():
                root = ET.parse(junit_path).getroot()
                if targeting and root.tag not in ("testsuite", "testsuites"):
                    raise ET.ParseError("expected a JUnit testsuite or testsuites element")
                parents = {child: suite for suite in root.iter("testsuite") for child in suite} if targeting else {}
                for tc in root.iter("testcase"):
                    if targeting:
                        name, source = targeted_junit_identity(tc, parents)
                        if name in results or not tc.get("name"):
                            raise ET.ParseError(f"missing or duplicate JUnit test identity: {name}")
                    else:
                        name = f"{tc.get('classname', '')}::{tc.get('name', '')}"
                        source = tc.get("file")
                    if source:
                        where[name] = source
                    outcome = "passed"
                    for child, label in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
                        if tc.find(child) is not None:
                            outcome = label
                            break
                    results[name] = outcome
    except subprocess.TimeoutExpired:
        raise SuiteTimeout(timeout) from None  # lock and slot released, base copies back, folder removed
    LAST_RESULTS.clear()
    LAST_RESULTS.update(results)
    LAST_FILES.clear()
    LAST_FILES.update(where)
    return rc, out, results


# The task's sweep folder in a junit report: a path holding `.light-harness/sweeps/` (the dot anchors it,
# so a project's own `light-harness/sweeps/` doesn't count), or a dotted classname that starts with it
# (pytest's `.light-harness.sweeps.test_x`; runners that drop the leading dot write `light-harness.sweeps.…`).
_SWEEP_FILE = re.compile(r"(?:^|/)\.light-harness/sweeps/")
_SWEEP_CLASS = re.compile(r"^\.?light-harness\.sweeps\.")


def suite_ran_sweeps(results: dict) -> list[str]:
    """Tests of a regression-suite run that come from the task's sweep folder (by classname or junit file):
    `test_cmd`'s own discovery reached .light-harness/sweeps/, which vitest and jest don't skip. A report
    with neither (jest-junit's defaults) can't be checked."""
    def path_hit(p: str) -> bool:
        return bool(_SWEEP_FILE.search(p.replace("\\", "/")))

    return sorted(n for n in results if _SWEEP_CLASS.search(n.split("::", 1)[0])
                  or path_hit(n.split("::", 1)[0]) or path_hit(LAST_FILES.get(n, "")))


def sweep_leak_message(leaked: list[str]) -> str:
    return (f"the regression suite ran {len(leaked)} test(s) from the task's sweep folder ({SWEEPS}/): "
            + ", ".join(leaked[:5]) + (" …" if len(leaked) > 5 else "")
            + ". Exclude that folder from test_cmd's discovery (pytest skips dot folders; for vitest, jest and "
            "node --test see the README's \"Sweeps are task evidence\"); the sweeps run in their own pass.")


SUITE_GATES = ("redgate", "verify", "baseline", "review")


def record_suite_run(gate: str, *, duration_s, result: str | None, cache: str | None = None,
                     key: str | None = None, scope: str = "full", env_failures: int = 0,
                     slots=None, running=None, load_avg=None, wait_s=None) -> None:
    """Append one suite-run record (`suite` event, for `metrics`). Best effort: never raises, prints
    nothing, so recording can't change a gate's outcome. `scope` is "full", "targeted" for a check
    with selected test files, or "sweep" for a task's own sweep pass. `env_failures` is fixed for now and exists for environment-failure
    detection (#12). `slots`, `running`, `load_avg` and
    `wait_s` describe the machine's load when the run took its slot (None, and so left out, when no slot
    was taken)."""
    try:
        emit("suite", gate=gate, scope=scope, duration_s=duration_s, cache=cache, result=result,
             env_failures=env_failures, key=key, slots=slots, running=running, load_avg=load_avg, wait_s=wait_s)
    except Exception:  # noqa: BLE001 - metrics must never break a gate
        pass


def suite_result(rc) -> str | None:
    """A suite run's result from its exit code: "pass" (0), "fail", "interrupted" (negative: killed by a
    signal on POSIX), None (no code)."""
    if rc is None:
        return None
    return "pass" if rc == 0 else ("interrupted" if rc < 0 else "fail")


@contextlib.contextmanager
def suite_timer(gate: str, cache: str | None = None, key: str | None = None, scope: str = "full"):
    """Times its body with time.monotonic() (never negative, unlike the wall clock) and records one suite
    run on exit; the body sets run["rc"]. Time spent waiting for a run slot isn't suite time. Ctrl-C is
    recorded as `interrupted` with the time so far and a suite timeout as `timeout`, then re-raised; any
    other exception passes through unrecorded."""
    run: dict = {}
    RUN_LOAD.clear()
    RUN_LOAD.update(gate=gate, slots=None, running=None, load_avg=None, wait_s=None)
    t0 = time.monotonic()

    def took():
        return round(max(0.0, time.monotonic() - t0 - (RUN_LOAD.get("wait_s") or 0)), 3)

    def load():
        return {k: RUN_LOAD.get(k) for k in ("slots", "running", "load_avg", "wait_s")}

    try:
        yield run
    except KeyboardInterrupt:
        record_suite_run(gate, duration_s=took(), result="interrupted", cache=cache, key=key, scope=scope, **load())
        raise
    except SuiteTimeout:
        record_suite_run(gate, duration_s=took(), result="timeout", cache=cache, key=key, scope=scope, **load())
        raise
    record_suite_run(gate, duration_s=took(), result=suite_result(run.get("rc")), cache=cache, key=key, scope=scope,
                     **load())


def run_suite(cfg: dict, gate: str, files=None, scope=None) -> tuple[int, str, dict]:
    """run_tests(cfg) inside suite_timer(gate), for gates that run the test command alone (redgate,
    baseline); returns run_tests's tuple unchanged. With `files`, runs only those (see run_tests); `scope`
    is what the suite-run record says (default "full")."""
    with suite_timer(gate, scope=scope or "full") as run:
        ret = run_tests(cfg) if files is None else run_tests(cfg, files)
        run["rc"] = ret[0]
    return ret


def run_sweeps(cfg: dict, gate: str, files: list[str], cache: str | None = None,
               key: str | None = None, *, budget: int | None = None) -> tuple[int, str, dict]:
    """The task's sweeps as their own pass (scope "sweep"), after the regression suite; returns
    run_tests's tuple, whose results are the sweeps' only. Sweep results stay in that channel: LAST_RESULTS
    and LAST_FILES keep the regression suite's (the next task's baseline, the red gate's `tests` and
    `existing` and the stored reuse results are the tracked suite's alone), so a later task's sweep of the
    same name is never an "existing" test."""
    suite, where = dict(LAST_RESULTS), dict(LAST_FILES)
    # one sweep at a time on the machine, and one worker inside it: `{concurrency}` is 1 in the sweep pass
    cfg = dict(cfg, test_cmd_files=[a.replace(CONC, "1") if isinstance(a, str) else a
                                    for a in cfg.get("test_cmd_files") or []])
    if budget is not None:
        cfg["suite_timeout"] = budget
    try:
        with sweep_lock(gate), suite_timer(gate, cache, key, scope="sweep") as run:
            ret = run_tests(cfg, files=files)
            run["rc"] = ret[0]
    finally:
        LAST_RESULTS.clear()
        LAST_RESULTS.update(suite)
        LAST_FILES.clear()
        LAST_FILES.update(where)
    return ret


def combined_rc(cfg: dict, *codes: int) -> int:
    """One exit code for several runs of a gate: the first that is neither 0 nor a red exit code (a
    collection or usage error), else the first non-zero, else 0."""
    red = set(cfg.get("red_exit_codes") or [1])
    return next((c for c in codes if c and c not in red), next((c for c in codes if c), 0))


def tail(s: str, n: int = 25) -> str:
    return "\n".join(s.strip().splitlines()[-n:])


def string_literals(lines: list[str]) -> set[str]:
    lits = set()
    for l in lines:
        for m in re.finditer(r"(['\"])((?:(?!\1).){6,})\1", l):
            lits.add(m.group(2))
    return lits


def _json_or_raw(s: str):
    try:
        return json.loads(s) if s.strip() else None
    except json.JSONDecodeError:
        return s


# Reusing a passing verify run. Between the implementer's last `verify`, `set-status Review`, the
# reviewer's `verify` and `verdict pass` the code usually doesn't change, yet each ran the whole suite
# and every probe. Only the slow parts are reused (the suite's results and the probes' exit codes), only
# from a run where all of them passed, and only while everything that could change their outcome is the
# same (the key: see reuse_parts). How old the run is plays no part. Every other check in verify() runs
# each time. `verdict pass` reuses a pass only if it is also anchored in the audit trail (anchor_reuse),
# so a cache file written by other means can get a task into Review but not through the final gate; a run
# whose code is swapped and restored before it ends is still trusted. `verdict pass --fresh` always runs.
SHORT_KEY = 12                         # hex chars of the key shown to users
LAST_REUSE_PARTS = {}                  # key -> its per-part hashes, filled by reuse_key(), read by store_reuse()
CACHE_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".hypothesis", ".cache"}
VOLATILE_ENV = {"PWD", "OLDPWD", "SHLVL", "_"}  # differ between shells without changing a run


def ignored_names(cfg: dict) -> list[str]:
    """Ignored files and folders in the task folder, by name (git collapses a wholly ignored folder to
    one entry), without the harness's own folders, test-tool caches and the JUnit report. Adding or
    removing one changes the reuse key; editing an ignored file's content doesn't (see the README)."""
    junit = str(cfg.get("junit_path") or "").replace("\\", "/").strip("/")
    out = []
    for p in git("ls-files", "-z", "-o", "-i", "--exclude-standard", "--directory", check=False).split("\0"):
        parts = p.rstrip("/").split("/")
        if not p or parts[0] in (LIVE, BASE_DIR) or CACHE_DIRS & set(parts) or (junit and p.rstrip("/") == junit):
            continue
        out.append(p)
    return sorted(out)


def _long(p: Path) -> Path:
    """On Windows, a path over 260 characters needs the \\\\?\\ form unless long paths are switched on."""
    if os.name == "nt" and len(str(p)) >= 248 and not str(p).startswith("\\\\?\\"):
        return Path("\\\\?\\" + os.path.abspath(p))
    return p


def _exec_bit(p: Path) -> bool:
    try:
        return bool(p.stat().st_mode & 0o111)
    except OSError:
        return False


def _folder_files(top: Path, seen: set) -> list:
    """Every file under a folder git doesn't look into (an uninitialised submodule's folder), by
    relative name, raw bytes and exec bit; embedded repos inside it are read like any other."""
    out = []
    for dirpath, dirs, fnames in os.walk(top, followlinks=False):
        d = Path(dirpath)
        dirs.sort()
        for sub in list(dirs):
            if (d / sub).is_symlink():  # os.walk doesn't follow it: record the link and what's behind it
                dirs.remove(sub)
                real = os.path.realpath(d / sub)
                rel = (d / sub).relative_to(top).as_posix()
                if real in seen:
                    out.append([rel, os.readlink(d / sub), "already read"])
                else:
                    seen.add(real)
                    out.append([rel, os.readlink(d / sub), _folder_files(Path(real), seen)])
            elif (d / sub / ".git").exists():
                dirs.remove(sub)
                out.append([(d / sub).relative_to(top).as_posix(), raw_tree(d / sub, seen)])
        for f in sorted(fnames):
            p = d / f
            try:
                data = hashlib.sha256(p.read_bytes()).hexdigest()
            except OSError:
                data = ""
            out.append([p.relative_to(top).as_posix(), data, _exec_bit(p)])
    return out


def raw_tree(cwd: Path, seen: set | None = None) -> list:
    """The working tree as it is on disk, which worktree_tree() can't see: git stores a file's content
    after its line-ending filters (core.autocrlf, .gitattributes text/eol), matches names without case
    where core.ignorecase is set, ignores the exec bit where core.filemode is false, and records an
    embedded repo (or a submodule) only by its HEAD. So for every tracked and untracked (not ignored)
    file: its name as the folder lists it, its raw bytes' blob id and its exec bit; for every embedded
    repo, the same of its own working tree, however deep; and for a submodule folder without a repo
    (not initialised), every file in it. A repo reached twice (through a link) is read once."""
    seen = set() if seen is None else seen
    real = os.path.realpath(cwd)
    if real in seen:
        return ["already read"]
    seen.add(real)
    # git runs from the checkout and is pointed at cwd with -C: Windows can't start a process in a
    # working folder of 260+ characters, while git itself handles long paths (core.longpaths).
    at = ("-C", str(cwd))
    if subprocess.run(["git", *at, "rev-parse", "--git-dir"], cwd=ROOT, capture_output=True).returncode:
        # git can't enter it (e.g. a Windows path too long for it): no key can vouch for its content,
        # so this marker differs every time and the suite always runs instead of reusing a pass.
        return ["unreadable", os.urandom(16).hex()]
    names =[p for p in git(*at, "ls-files", "-z", "-c", "-o", "--exclude-standard").split("\0") if p]
    gitlinks = {e.partition("\t")[2] for e in git(*at, "ls-files", "-z", "-s").split("\0")
                if e.startswith("160000 ")}
    listed: dict = {}

    def on_disk(rel: str) -> str:
        """Each part of the path as its folder lists it (a case-only rename of a file or a folder)."""
        out = []
        for part in rel.split("/"):
            parent = "/".join(out)
            if parent not in listed:
                try:
                    listed[parent] = os.listdir(cwd / parent) if parent else os.listdir(cwd)
                except OSError:
                    listed[parent] = []
            here = listed[parent]
            same = [] if part in here else sorted(n for n in here if n.lower() == part.lower())
            out.append(same[0] if same else part)
        return "/".join(out)

    files, nested = [], []
    for rel in sorted(set(p.rstrip("/") for p in names)):
        plain = cwd / rel
        full = _long(plain)  # for Python's own checks only: git can't take a \\?\ working folder
        if full.is_symlink() and not full.is_file():
            # a link to a folder, or a dangling one: an embedded repo's HEAD doesn't show it, so record
            # where it points and, for a folder not read yet, what's behind it
            real = os.path.realpath(full)
            behind = "missing" if not os.path.isdir(real) else "already read" if real in seen else None
            if behind is None and os.path.exists(os.path.join(real, ".git")):
                behind = raw_tree(Path(real), seen)  # marks it read itself
            elif behind is None:
                seen.add(real)
                behind = _folder_files(Path(real), seen)
            nested.append([on_disk(rel), os.readlink(full), behind])
        elif full.is_dir() and (full / ".git").exists():
            nested.append([on_disk(rel), raw_tree(plain, seen)])
        elif rel in gitlinks and full.is_dir() and not full.is_symlink():
            nested.append([on_disk(rel), _folder_files(plain, seen)])
        elif full.is_file():
            files.append(rel)
    ids = hash_paths(files, "--no-filters", cwd=cwd) if files else {}
    return [[f, on_disk(f), ids.get(f, ""), _exec_bit(_long(cwd / f))] for f in files] + nested


def scripts_hash() -> str:
    """The harness's own code: every *.py and *.sh file directly in its scripts folder, by name and bytes.
    While the harness is being worked on, its code changes without its version string changing."""
    h = hashlib.sha256()
    for f in sorted(PLUGIN_ROOT.joinpath("scripts").iterdir(), key=lambda p: p.name):
        if f.is_file() and f.suffix in (".py", ".sh"):
            h.update(json.dumps([f.name, hashlib.sha256(f.read_bytes()).hexdigest()]).encode(UTF8))
    return h.hexdigest()


def _reuse_env() -> dict[str, str]:
    return {k: v for k, v in clean_env().items() if k.upper() not in VOLATILE_ENV}


def _reuse_part_hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode(UTF8)).hexdigest()


def reuse_parts(cfg: dict, saved: list[dict], rg_state: str, appr_state: str) -> dict:
    """Everything a suite or probe run's outcome depends on that the harness can see, one hash per part,
    in the order `status` names changed parts: the code (tracked and untracked files as in the working
    tree, plus the ignored entries' names), the red-gate record (it holds the locked test ids), the saved
    probes, the config, the harness version and code, the approval, the base commit, the interpreter and
    the environment the suite and probes run with (a pass under a PYTHONPATH shim isn't reused by a run
    without it). Only the hashes are kept, never the values (the environment may hold secrets)."""
    base = task_base_row()
    values = {
        "tree": [worktree_tree(), raw_tree(ROOT), ignored_names(cfg)],
        "tests": rg_state,
        # promoting or waiving a probe doesn't change what it checks, so it doesn't change the key
        "probes": [[{k: v for k, v in p.items() if k not in ("promoted", "waived")},
                    state_file(state_ref(), p.get("file", ""))] for p in saved],
        "config": CONFIG.read_text(encoding=UTF8) if CONFIG.exists() else "",
        "version": [__version__, scripts_hash()],
        "approval": appr_state,
        "base": snap_of(base[1]) if base else "",
        "python": sys.executable,
        "env": _reuse_env(),
    }
    if "test_cmd_targeted" in cfg:
        values["revision"] = git("rev-parse", "HEAD").strip()
    return {k: _reuse_part_hash(v) for k, v in values.items()}


def reuse_key(cfg: dict, saved: list[dict], rg_state: str, appr_state: str, files=None) -> str:
    """One hash over reuse_parts(); the parts are remembered so store_reuse() can save them with a pass."""
    parts = reuse_parts(cfg, saved, rg_state, appr_state)
    if files is not None:
        parts["selection"] = _reuse_part_hash(files)
    key = hashlib.sha256(json.dumps(parts, sort_keys=True).encode(UTF8)).hexdigest()
    LAST_REUSE_PARTS[key] = parts
    return key


def reuse_file() -> Path:
    """In the harness's own state inside .git, which the guard keeps agents from writing."""
    return state_dir(create=True) / f"verify-cache-{task_slug() or 'task'}.json"


def scoped_evidence_name(name: str, files) -> str:
    return name if files is None else name.removesuffix(".json") + ".scoped-" + _reuse_part_hash(files) + ".json"


def stored_reuse(files=None):
    """The stored entry if the cache file parses and has a valid shape, else None. It decides nothing:
    load_reuse() decides, and reuse_report() uses this to say what changed."""
    try:
        f = reuse_file()
        c = json.loads(f.with_name(scoped_evidence_name(f.name, files)).read_text(encoding=UTF8))
    except (OSError, ValueError):
        return None
    if not isinstance(c, dict) or not isinstance(c.get("key"), str):
        return None
    when, results = c.get("when"), c.get("results")
    if isinstance(when, bool) or not isinstance(when, (int, float)) or not isinstance(results, dict) \
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in results.items()):
        return None
    where = c.get("where", {})
    if not isinstance(where, dict) or not all(isinstance(path, str) for path in where.values()):
        return None
    return c


_READ_REUSE_ENTRY = object()


def load_reuse(key: str, *, entry=_READ_REUSE_ENTRY):
    """Return a passing entry with this key. An explicit entry is a snapshot from stored_reuse()."""
    if entry is _READ_REUSE_ENTRY:
        entry = stored_reuse()
    if entry is None or entry.get("key") != key or entry.get("result") != "pass":
        return None
    return entry


def drop_reuse(files=None):
    f = reuse_file()
    f.with_name(scoped_evidence_name(f.name, files)).unlink(missing_ok=True)


def drop_conflicting_reuse(key: str, failed_tests: set, failed_files: set, shared_failure: bool) -> None:
    """Invalidate previously passing scopes contradicted by a check of the same inputs."""
    if not (failed_tests or failed_files or shared_failure):
        return
    full = reuse_file()
    inputs = {k: v for k, v in LAST_REUSE_PARTS[key].items() if k != "selection"}
    for path in [full, *full.parent.glob(full.stem + ".scoped-*.json")]:
        try:
            entry = json.loads(path.read_text(encoding=UTF8))
            parts = {k: v for k, v in entry["parts"].items() if k != "selection"}
            if parts != inputs:
                continue
            files = entry.get("files")
            if shared_failure or files is None or failed_files.intersection(files) or failed_tests.intersection(entry["results"]):
                path.unlink(missing_ok=True)
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            continue  # an unreadable entry is ineligible for reuse


_ENV_DIAGNOSTICS = "env_fingerprints"
_ENV_KEY = "verify-env-hmac.key"
_ENV_KEY_BYTES = 32
_DIAGNOSTIC_HASH = re.compile(r"[0-9a-f]{64}")
_PRINTABLE_ENV_NAME = re.compile(r"[\w.()%+-]+")


def _win_private_env_key(path: Path) -> bool:
    """Check that this user owns the saved key and its private DACL is intact."""
    import ctypes
    from ctypes import wintypes

    expected = _private_sd()
    if expected is None:
        return False
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    get_security = adv.GetFileSecurityW
    get_security.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                             ctypes.POINTER(wintypes.DWORD)]
    to_sddl = adv.ConvertSecurityDescriptorToStringSecurityDescriptorW
    to_sddl.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR),
                        ctypes.c_void_p]
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    owner, dacl = 0x1, 0x4
    size = wintypes.DWORD()
    get_security(_ext(path), owner | dacl, None, 0, ctypes.byref(size))
    if not size.value:
        return False
    actual = ctypes.create_string_buffer(size.value)
    if not get_security(_ext(path), owner | dacl, actual, size.value, ctypes.byref(size)):
        return False

    def sddl(descriptor, info):
        result = wintypes.LPWSTR()
        if not to_sddl(descriptor, 1, info, ctypes.byref(result), None):
            return None
        try:
            # Inheritance flags on the DACL's allowed entries have no effect on a regular file.
            return result.value.replace(";OICI;", ";;")
        finally:
            kernel.LocalFree(result)

    policy = sddl(expected, dacl)
    if policy is None or sddl(actual, dacl) != policy:
        return False
    # The first ACE in _private_sd() is for the current user, before SYSTEM and Administrators.
    user_sid = policy.partition(";;;")[2].partition(")")[0]
    return bool(user_sid) and sddl(actual, owner) == f"O:{user_sid}"


def _verify_env_key(state: Path, *, create: bool = False) -> bytes | None:
    """Use an owner-only local key. Inaccessible, damaged or insecure storage disables details."""
    try:
        parent = state.lstat()
        if _is_link_stat(parent) or not stat.S_ISDIR(parent.st_mode):
            return None
        path = state / _ENV_KEY
        if create and not os.path.lexists(path):
            tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
            key = secrets.token_bytes(_ENV_KEY_BYTES)
            if os.name == "nt":
                if _private_sd() is None:
                    return None
                _write_private_file(tmp, key)
            else:
                _write_new_file(tmp, key, 0o600)
            try:
                # Publish a complete key without replacing a concurrent writer's key.
                with contextlib.suppress(FileExistsError):
                    os.link(tmp, path)
            finally:
                tmp.unlink()
        st = path.lstat()
        if _is_link_stat(st) or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return None
        if os.name == "nt":
            if not _win_private_env_key(path):
                return None
        elif st.st_uid != os.geteuid() or st.st_mode & 0o077:
            return None
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        # A path replaced with a FIFO after lstat must not hang this optional diagnostic.
        flags |= getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as stream:
            if not os.path.samestat(st, os.fstat(stream.fileno())):
                return None
            key = stream.read(_ENV_KEY_BYTES + 1)
        return key if len(key) == _ENV_KEY_BYTES else None
    except (OSError, ValueError):
        return None


def _env_hmac(secret: bytes, purpose: bytes, value) -> str:
    payload = json.dumps(value, sort_keys=True).encode(UTF8)
    return hmac.digest(secret, purpose + b"\0" + payload, "sha256").hex()


def _env_fingerprints(env: dict[str, str], secret: bytes) -> dict[str, str]:
    return {name: _env_hmac(secret, b"variable", [name, value]) for name, value in env.items()}


def _stored_env_fingerprints(state: Path, env_hash: str | None) -> dict | None:
    env = _reuse_env()
    if _reuse_part_hash(env) != env_hash or (secret := _verify_env_key(state, create=True)) is None:
        return None
    hashes = _env_fingerprints(env, secret)
    return {"hashes": hashes, "tag": _env_hmac(secret, b"snapshot-v1", [env_hash, hashes])}


def store_reuse(key: str, out: str, results: dict, sweep_results: dict | None = None, *, files=None, where=None):
    """Store a passing run: the regression suite's `results`, and, for a task with sweeps, the sweep pass's
    per-test results in their own field (`sweep_results`), so a reused pass is checked like a real one."""
    f = reuse_file()
    f = f.with_name(scoped_evidence_name(f.name, files))
    tmp = f.with_name(f".{f.name}.{os.getpid()}")
    entry = {"key": key, "parts": LAST_REUSE_PARTS.get(key, {}), "result": "pass", "when": time.time(),
             "label": now(), "out": tail(out, 40), "results": results}
    if sweep_results is not None:
        entry["sweep_results"] = sweep_results
    if where is not None:
        entry.update(files=files, where=where)
    env = _stored_env_fingerprints(f.parent, entry["parts"].get("env"))
    if env is not None:
        entry[_ENV_DIAGNOSTICS] = env
    tmp.write_text(json.dumps(entry), encoding=UTF8)
    os.replace(tmp, f)


def _changed_env_names(env_hash: str, old_env_hash, metadata) -> list[str] | None:
    if not isinstance(metadata, dict) or not isinstance(old_env_hash, str) \
            or not _DIAGNOSTIC_HASH.fullmatch(old_env_hash):
        return None
    hashes, tag = metadata.get("hashes"), metadata.get("tag")
    if not isinstance(hashes, dict) or not isinstance(tag, str) or not _DIAGNOSTIC_HASH.fullmatch(tag) \
            or not all(isinstance(name, str) and isinstance(value, str) and _DIAGNOSTIC_HASH.fullmatch(value)
                       for name, value in hashes.items()):
        return None
    env = _reuse_env()
    if _reuse_part_hash(env) != env_hash:
        return None
    try:
        common = quiet_common()
    except (OSError, RuntimeError, ValueError):
        return None
    secret = _verify_env_key(common / STATE) if common is not None else None
    if secret is None:
        return None
    if not hmac.compare_digest(tag, _env_hmac(secret, b"snapshot-v1", [old_env_hash, hashes])):
        return None
    current = _env_fingerprints(env, secret)
    changed = sorted(name for name in hashes.keys() | current.keys() if hashes.get(name) != current.get(name))
    return changed if changed and all(_PRINTABLE_ENV_NAME.fullmatch(name) for name in changed) else None


def reuse_miss_details(key: str, entry: dict | None) -> tuple[list[str], list[str] | None]:
    """Explain a key mismatch against one pre-run cache snapshot, without changing reuse eligibility."""
    if not entry or entry.get("result") != "pass":
        return [], None
    old_parts = entry.get("parts")
    current = LAST_REUSE_PARTS.get(key, {})
    if not isinstance(old_parts, dict) or not old_parts:
        return [], None
    parts = [part for part in current if old_parts.get(part) != current[part]]
    names = None
    if "env" in parts:
        names = _changed_env_names(current["env"], old_parts.get("env"), entry.get(_ENV_DIAGNOSTICS))
    return parts, names


def reuse_report(cfg: dict) -> str:
    """What `status` says about a stored pass: whether the next verify would reuse it, and if not, which
    parts of the key changed since it was stored."""
    rg_ok, _, rg_state = redgate_state()
    if not rg_ok:
        return "no cached pass"
    files = None
    if "test_cmd_targeted" in cfg:
        _, approved = regression_plan(cfg, contract())
        red = json.loads(state_file(rg_state, "redgate.json") or "{}")
        files = regression_files(cfg, [*red.get("story_files", []), *approved])
    entry = stored_reuse(files)
    if entry is None:
        return "no cached pass"
    appr = latest("harness: plan-approved")
    key = reuse_key(cfg, probes(), rg_state, appr[1] if appr else "", files)
    hit = load_reuse(key, entry=entry)
    if hit and (files is None or reuse_anchored(hit)):
        return f"cached, key {key[:SHORT_KEY]} (passed {hit.get('label', '?')})"
    if hit:
        return "no anchored targeted pass"
    changed, names = reuse_miss_details(key, entry)
    details = f"stale (changed: {', '.join(changed) or 'unknown'}), stored key {entry['key'][:SHORT_KEY]}"
    return details + (f"; environment variables: {', '.join(names)}" if names else "")


def verify_reuse_decision(key: str, fresh: bool, *, entry=_READ_REUSE_ENTRY) -> tuple[str, dict | None]:
    """The single point where verify decides to reuse a stored passing run. Returns ("bypass", None)
    when fresh; else ("hit", entry) if a stored run is reusable, ("miss", None) otherwise. Whatever rule
    decides reuse (today load_reuse), its outcome comes through here, so `metrics` sees every decision."""
    if fresh:
        return "bypass", None
    entry = load_reuse(key) if entry is _READ_REUSE_ENTRY else load_reuse(key, entry=entry)
    return ("hit", entry) if entry else ("miss", None)


VERIFY_ANCHOR = "verify-pass.json"   # file in the audit-trail commit tree that anchors a stored pass
LAST_VERIFY: dict = {}               # filled by verify() with the scope, key and reuse decision
LAST_REUSE_FAILURE: str | None = None  # reason the most recent anchored_hit() could not reuse a pass


def reuse_digest(entry: dict) -> str:
    """sha256 hex of the stored pass's key, result and results. When, label, output and per-part hashes are
    left out: they don't change what was verified, and an old pass on the same key is still the same pass."""
    body = {"key": entry.get("key"), "result": entry.get("result"), "results": entry.get("results")}
    if entry.get("sweep_results") is not None:  # a task with sweeps: their results are anchored too
        body["sweep_results"] = entry["sweep_results"]
    if "files" in entry:
        body.update(files=entry["files"], where=entry.get("where"))
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode(UTF8)).hexdigest()


def trail_anchor(files=None) -> dict | None:
    """The verify-pass anchor in the newest commit of this task's audit trail, or None."""
    slug = task_slug()
    head = ref_sha(REF_TASKS + slug) if slug else None
    if not head:
        return None
    try:
        a = json.loads(state_file(head, scoped_evidence_name(VERIFY_ANCHOR, files)) or "null")
    except ValueError:
        return None
    return a if isinstance(a, dict) else None


def anchor_reuse(key: str, results: dict, sweep_results: dict | None = None, *, files=None, where=None) -> None:
    """Record the pass just stored under `key` in the task's audit trail (refs the guard keeps agents from
    writing), so `verdict pass` can tell it from a cache file written by other means. Nothing is written when
    the newest trail commit already anchors the same pass. A failure here only costs the reuse: the next
    `verdict pass` runs fresh, so it never changes verify's outcome (errors and exits are swallowed)."""
    try:
        entry = {"key": key, "result": "pass", "results": results, "sweep_results": sweep_results}
        if where is not None:
            entry.update(files=files, where=where)
        digest = reuse_digest(entry)
        old = trail_anchor() if files is None else trail_anchor(files)
        if not task_slug() or (old and old.get("digest") == digest):
            return
        label = (stored_reuse(files) or {}).get("label", "?")
        proof = {"digest": digest, "key": key, "label": label}
        if files is not None:
            proof["files"] = files
        body = json.dumps(proof, indent=2) + "\n"
        record(f"harness: verify-pass (key {key[:SHORT_KEY]})", {scoped_evidence_name(VERIFY_ANCHOR, files): body})
    except (Exception, SystemExit):
        return


def reuse_anchored(entry: dict) -> bool:
    """True iff the newest audit-trail commit anchors exactly this stored pass (its digest). Any error or a
    missing anchor is False, so `verdict pass` runs fresh."""
    try:
        files = entry.get("files")
        a = trail_anchor() if files is None else trail_anchor(files)
        return bool(a) and a.get("digest") == reuse_digest(entry)
    except (Exception, SystemExit):
        return False


def reuse_checks_sweeps(entry: dict | None, rg_state, *, stage: str = "Review") -> dict | None:
    """The stored pass if its locked sweeps are covered through stage. PASS always needs Review coverage."""
    if not entry:
        return None
    rg = json.loads(state_file(rg_state, "redgate.json") or "{}") if rg_state else {}
    results = entry.get("sweep_results")
    if results is not None and (not isinstance(results, dict) or any(value != "passed" for value in results.values())):
        return None
    schedule = _staged_sweeps(None)
    if schedule:
        locked = json.loads(state_file(rg_state, SWEEPS_RECORD) or "{}") if rg_state else {}
        pre = SWEEPS + "/"
        globs = load_config()["test_globs"]
        files = {path: src for path, src in locked.items() if path in (rg.get("sweeps") or {})
                 and matches(path[len(pre):], globs)}
        batches, problems = _sweep_batches(schedule, files)
        if problems or any(_sweep_result_problems(br, sources, results or {}) for br, sources in batches.items()
                           if stage == "Review" or schedule[br][0] == "Build"):
            return None
    elif rg.get("sweeps") and not results:
        return None
    if any((results or {}).get(name) != "passed" for name in rg.get("sweep_tests", [])):
        return None
    return entry


def anchored_hit():
    """The stored verify pass that `verdict pass` would reuse now (same key, anchored in the audit trail), or
    None. Runs nothing."""
    global LAST_REUSE_FAILURE
    LAST_REUSE_FAILURE = None
    try:
        rg_ok, _, rg_state = redgate_state()
        if not rg_ok:
            LAST_REUSE_FAILURE = "no prior passing run"
            return None
        appr = latest("harness: plan-approved")
        key = reuse_key(load_config(), probes(), rg_state, appr[1] if appr else "")
        snapshot = stored_reuse()
        _, entry = verify_reuse_decision(key, False, entry=snapshot)
        if not entry:
            if snapshot and snapshot.get("result") == "pass":
                changed, names = reuse_miss_details(key, snapshot)
                LAST_REUSE_FAILURE = f"stale (changed: {', '.join(changed) or 'unknown'})"
                if names:
                    LAST_REUSE_FAILURE += f"; environment variables: {', '.join(names)}"
            else:
                LAST_REUSE_FAILURE = "no prior passing run"
            return None
        if reuse_checks_sweeps(entry, rg_state, stage="Review") is None:
            LAST_REUSE_FAILURE = "missing sweep evidence"
            return None
        if not reuse_anchored(entry):
            LAST_REUSE_FAILURE = "anchor rejected"
            return None
        return entry
    except (Exception, SystemExit):  # noqa: BLE001 - no reusable pass
        LAST_REUSE_FAILURE = "reuse evidence unavailable"
        return None


def verdict_source(decision: dict) -> str:
    """The §11.4 text for how the PASS verdict's suite run was obtained: the reused verify's label and key,
    or a fresh run."""
    source = "fresh run"
    if decision.get("cache") == "hit":
        source = f"reused verify {decision.get('label')} (key {str(decision.get('key'))[:SHORT_KEY]})"
    if decision.get("scope"):
        selection = ", ".join(decision["files"]) if decision["files"] is not None else "full suite"
        source += f"; regression {decision['scope']} ({selection}); evidence key {decision['key'][:SHORT_KEY]}"
    return source


def verify(write: bool = True, fresh: bool = False, require_anchor: bool = False, *,
           full: bool = False, additional=(), final: bool = False) -> bool:
    LAST_VERIFY.clear()
    cfg = load_config()
    text = contract()
    fails, warns, info = [], [], []

    ok, msg, _ = approval_state(text)
    (info if ok else fails).append(f"Plan approval: {msg}")
    rg_ok, rg_msg, rg_state = redgate_state()
    (info if rg_ok else fails).append(f"Red gate: {rg_msg}")
    targeting = "test_cmd_targeted" in cfg
    files = None
    rg_meta = {}
    mode = "full"
    if ok and rg_ok and targeting:
        try:
            mode, approved_files = regression_plan(cfg, text)
            rg_meta = json.loads(state_file(rg_state, "redgate.json") or "{}")
            if not (full or (fresh and not final) or (final and mode == "full")):
                files = regression_files(cfg, [*rg_meta.get("story_files", []), *approved_files, *additional])
                if not files:
                    raise ValueError("targeted verification has no runnable test files")
                if not rg_meta.get("story_tests") or rg_meta.get("story_unattributed"):
                    raise ValueError("red gate did not identify the source files of all locked story tests")
        except ValueError as e:
            fails.append(f"Regression scope: {e}")
            rg_ok = False
    if additional and (not targeting or full or fresh):
        die("--test-file requires targeted verification")
    schedule = _staged_sweeps(text)
    stage = "Review" if get_status(text) == "Review" else "Build"

    appr = latest("harness: plan-approved")  # the code baseline for the scans below, even after config amendments
    cfg_row = effective_approved_row()        # the config to compare with: the latest amendment, else the approval
    if ok and appr:
        approved_cfg = _json_or_raw(state_file(cfg_row[1], "config.json"))
        live_cfg = _json_or_raw(CONFIG.read_text(encoding=UTF8)) if CONFIG.exists() else None
        if approved_cfg != live_cfg:
            fails.append(f"Anti-gaming: {LIVE}/config.json changed after the plan was approved")

    if rg_ok and ok:
        rg_sha = snap_of(rg_state)
        # 1. test integrity: red-gate tests and protected files byte-identical
        rg_blobs = {}  # path -> blob id at the red gate (-z: paths are never quoted)
        for entry in git("ls-tree", "-r", "-z", rg_sha).split("\0"):
            if entry:
                meta, _, path = entry.partition("\t")
                rg_blobs[path] = meta.split()[2]
        rg_tree = set(rg_blobs)
        guarded = [f for f in rg_tree if matches(f, cfg["test_globs"] + cfg["protected_globs"])
                   and not matches(f, cfg["always_allowed"])]
        present = sorted(f for f in guarded if (ROOT / f).is_file())
        for f in sorted(set(guarded) - set(present)):
            fails.append(f"Anti-gaming: red-gate file deleted: {f}")
        # Compare blob ids, not raw bytes: hash-object applies the same EOL/clean filters as
        # `git add`, so an unchanged file checked out with CRLF (core.autocrlf=true, the Git for
        # Windows default) still matches, while any real content change does not.
        current = hash_paths(present)
        # Without an index, hash-object can't apply git's "the committed blob already has CRLF, leave
        # it alone" rule, so such a file hashes as its LF form. A file whose raw bytes are exactly the
        # red-gate blob is unchanged, so re-check only the mismatches that hold a CR without filters.
        differ = [f for f in present if current.get(f) != rg_blobs[f]]
        crlf = [f for f in differ if b"\r" in (ROOT / f).read_bytes()]
        raw = hash_paths(crlf, "--no-filters")
        for f in differ:
            if raw.get(f) != rg_blobs[f]:
                fails.append(f"Anti-gaming: red-gate test/protected file modified: {f}")
        promoted = {}
        for p in probes():
            if isinstance(p.get("promoted"), dict) and p["promoted"].get("test"):
                promoted.setdefault(p["promoted"]["test"], []).append(p["id"])
        for f in all_files():
            if f in rg_tree:
                continue
            if matches(f, cfg["protected_globs"]):
                fails.append(f"Anti-gaming: protected file added after red gate: {f}")
            elif matches(f, cfg["test_globs"]) and not matches(f, cfg["always_allowed"]):
                if f in promoted:
                    info.append(f"Promoted probe test (added after red gate): {f} (for {', '.join(promoted[f])})")
                else:
                    warns.append(f"Test file added after red gate (not part of the gate): {f}")
        # 1b. the task's sweeps (never committed) byte-identical to the red-gate snapshot
        if not rg_meta:
            rg_meta = json.loads(state_file(rg_state, "redgate.json") or "{}")
        rg_sweeps = rg_meta.get("sweeps") or {}
        now_sweeps = sweep_snapshot()
        for f in sorted(set(rg_sweeps) | set(now_sweeps)):
            if f not in now_sweeps:
                fails.append(f"Anti-gaming: sweep file deleted after red gate: {f}")
            elif f not in rg_sweeps:
                fails.append(f"Anti-gaming: sweep file added after red gate: {f}")
            elif now_sweeps[f] != rg_sweeps[f]:
                fails.append(f"Anti-gaming: sweep file modified after red gate: {f}")
        sweeps = [f for f in task_sweep_files(cfg) if f in rg_sweeps]
        batches = {}
        sweep_problems = []
        if schedule:
            locked = json.loads(state_file(rg_state, SWEEPS_RECORD) or "{}")
            batches, sweep_problems = _sweep_batches(schedule, {f: locked[f] for f in sweeps if f in locked})
            fails.extend(f"Sweep plan: {problem}" for problem in sweep_problems)
            deferred = [br for br in schedule if stage == "Build" and schedule[br][0] == "Review"]
            if deferred:
                info.append(f"Task sweeps scheduled for Review: {', '.join(deferred)}")

        # 2. green: full suite passes and every red-gate test now passes. A fully passing run of the
        #    suite and the probes on exactly this code is reused for a while (see reuse_key).
        saved = probes()
        approval = appr[1] if appr else ""
        key = reuse_key(cfg, saved, rg_state, approval, files)
        reuse_snapshot = None if fresh else stored_reuse(files)
        cache, hit = verify_reuse_decision(key, fresh, entry=reuse_snapshot)
        reuse_reason = "fresh bypass" if cache == "bypass" else None
        if cache == "miss":
            if reuse_snapshot and reuse_snapshot.get("result") == "pass":
                changed, names = reuse_miss_details(key, reuse_snapshot)
                reuse_reason = f"stale (changed: {', '.join(changed) or 'unknown'})"
                if names:
                    reuse_reason += f"; environment variables: {', '.join(names)}"
            else:
                reuse_reason = "no prior passing run"
        # Completing Review evidence writes a new anchor. Only extend suite and probe evidence that
        # already had a trusted anchor, or run those checks again before anchoring the combined pass.
        if hit and targeting and (hit.get("files") != files or not isinstance(hit.get("where"), dict)
                                  or (files is not None and targeted_report_problems(files, hit["results"], hit["where"]))):
            cache, hit = "miss", None
            reuse_reason = "missing file evidence"
        if hit and (files is not None or require_anchor or (schedule and stage == "Review")) and not reuse_anchored(hit):
            cache, hit = "miss", None
            reuse_reason = "anchor rejected"
        if hit and not reuse_checks_sweeps(hit, rg_state, stage="Build"):
            cache, hit = "miss", None  # stored before sweep results were kept: they can't be checked, so run
            reuse_reason = "missing sweep evidence"
        if hit and _SWEEP_POLICY in block("test-strategy", text) and in_suite_rules(text):
            # The cache stores JUnit identities, not its optional `file` attributes. Reuse only when each
            # planned in-suite result's classname still identifies its source; otherwise run the suite again.
            LAST_FILES.clear()
            LAST_FILES.update(hit.get("where") or {})
            task_sources = {f: (ROOT / f).read_text(encoding=UTF8, errors="ignore")
                            for f in task_test_files(cfg) if (ROOT / f).is_file()}
            if _in_suite_result_problems(text, task_sources, hit.get("results") or {}):
                cache, hit = "miss", None
                reuse_reason = "missing or stale in-suite evidence"
        if reuse_reason:
            print(f"Verification reuse: {reuse_reason}", flush=True)
        LAST_VERIFY.update(cache=cache, key=key, label=hit.get("label", "?") if hit else None,
                           reason=reuse_reason)
        if targeting:
            LAST_VERIFY.update(scope="full" if files is None else (mode if final else "targeted"), files=files)
            info.append("Regression scope: " + ("full suite" if files is None else ", ".join(files)))
        gate = "review" if stage == "Review" else "verify"
        run_scope = "full" if files is None else "targeted"
        reused, sweep_rc, leaked, sresults = "", 0, [], {}
        product_failure = False
        failed_tests = set()
        where = {}
        ran_sweep = False
        if hit:
            with base_lock():
                restore_aside()  # what a run would have done: put back copies a killed run left aside
            rc, out, results = 0, hit.get("out", ""), dict(hit.get("results") or {})
            sresults = dict(hit.get("sweep_results") or {})
            LAST_RESULTS.clear()
            LAST_RESULTS.update(results)
            where = hit.get("where") or {}
            LAST_FILES.clear()
            LAST_FILES.update(where)
            probe_runs = [(p, 0, "") for p in saved]
            reused = f"; cached, key {key[:SHORT_KEY]}, passed {hit.get('label', '?')}; `verify --fresh` re-runs"
            record_suite_run(gate, duration_s=0, result="pass", cache="hit", key=key, scope=run_scope)
        else:
            LEFTOVERS.clear()
            try:
                with suite_timer(gate, cache, key, scope=run_scope) as run:
                    if files is None:
                        rc, out, results = run_tests(cfg)
                    else:
                        rc, out, results = run_tests(dict(cfg, test_cmd_files=cfg["test_cmd_targeted"]), files)
                    if targeting:
                        where = regression_report_files(cfg, results, LAST_FILES)
                    leaked = suite_ran_sweeps(results)
                    probe_runs = run_probes(saved)
                    run["rc"] = rc
                if sweeps and not schedule:  # legacy sweeps keep their own pass and locked IDs
                    src, sout, sresults = run_sweeps(cfg, gate, sweeps, cache, key)
                    sweep_rc = src
                    if src:
                        product_failure |= src in cfg["red_exit_codes"]
                        fails.append(f"Green gate: sweeps failed (exit {src})\n```\n{tail(sout)}\n```")
            except SuiteTimeout:
                drop_reuse(files)  # a timed-out run is a failing real run
                raise
            except (ET.ParseError, OSError) as e:
                if not targeting:
                    raise
                drop_reuse(files)
                rc, out, results, probe_runs = 2, f"runner or JUnit report unavailable: {e}", {}, []
            for label, n in LEFTOVERS:
                warns.append(f"Suite cleanup: {label} left {n} entries in its temp folder (more than "
                             f"{LEFTOVER_LIMIT}); the suite's own clean-up looks broken")
        if schedule and not sweep_problems and rg_sweeps == now_sweeps:
            for br, sources in batches.items():
                planned_stage, budget = schedule[br]
                if stage == "Build" and planned_stage == "Review":
                    continue
                if not _sweep_result_problems(br, sources, sresults):
                    info.append(f"Task sweep: {br} passed (reused verification evidence)")
                    continue
                ran_sweep = True
                sweep_cache = "miss" if hit and targeting else cache
                try:
                    src, sout, outcomes = run_sweeps(cfg, gate, list(sources), sweep_cache, key, budget=budget)
                except SuiteTimeout:
                    sweep_rc = 124
                    fails.append(f"Task sweep: {br} timed out after {budget} s in {stage}")
                    continue
                except (ET.ParseError, OSError) as e:
                    if not targeting:
                        raise
                    sweep_rc = 2
                    fails.append(f"Task sweep: {br} has no usable report in {stage}: {e}")
                    continue
                problems = _sweep_result_problems(br, sources, outcomes)
                if src or problems or any(o != "passed" for o in outcomes.values()) or sresults.keys() & outcomes.keys():
                    sweep_rc = src or 1
                    product_failure |= src == 0 or src in cfg["red_exit_codes"]
                    details = "\n".join(problems) or tail(sout) or "duplicate or non-passing test results"
                    fails.append(f"Task sweep: {br} failed in {stage} (exit {src})\n```\n{details}\n```")
                else:
                    sresults.update(outcomes)
                    info.append(f"Task sweep: {br} passed in {stage} ({len(outcomes)} test(s), {budget} s budget)")
        TEL["reused"] = bool(hit)
        green = rc == 0 and sweep_rc == 0 and not leaked and not sweep_problems and rg_sweeps == now_sweeps
        if leaked:
            fails.append("Sweep isolation: " + sweep_leak_message(leaked))
        if rc != 0:
            fails.append(f"Green gate: test suite failed (exit {rc})\n```\n{tail(out)}\n```")
        else:
            info.append(f"Green gate: test suite passed ({len(results) or '?'} tests{reused})")
        if targeting:
            failed_tests.update(n for n, o in results.items() if o in ("failed", "error"))
            product_failure |= bool(failed_tests)
            if not results:
                green = False
                fails.append("Green gate: the runner produced no per-test JUnit results")
            if files is not None:
                for problem in targeted_report_problems(files, results, where):
                    green = False
                    fails.append(f"Green gate: {problem}")
            if failed_tests and rc == 0:
                green = False
                fails.append("Green gate: the report contains failing test results")
        if results:
            # Every red-gate test and every test that passed before the task (the baseline) must run and
            # pass, so deleting, skipping or breaking an existing test fails whichever way the red gate ran.
            # An existing test that already skipped before the task (a platform skip, #56) may keep skipping.
            rg_ids = set(rg_meta.get("tests", []))
            baseline = baseline_tests() or set()
            baseline_paths = {}
            skips_ok = set(rg_meta.get("existing_skipped", []))
            if files is not None:
                rg_ids = set(rg_meta["story_tests"])
                saved_paths = baseline_sources()
                inferred = regression_report_files(cfg, dict.fromkeys(baseline - saved_paths.keys()), {})
                baseline_paths = {**where, **inferred, **saved_paths}
                unknown = sorted(baseline - baseline_paths.keys())
                if unknown:
                    green = False
                    fails.append(f"Green gate: cannot attribute {len(unknown)} existing baseline test(s) to files: "
                                 + ", ".join(unknown[:5]))
                baseline = {n for n in baseline if baseline_paths.get(n) in files}
            if targeting:
                skips_ok.update((baseline_skipped() or set()) - set(rg_meta.get("red_reported", [])))
            for name in sorted(rg_ids | baseline | (set(results) if targeting else set())):
                what = "test"
                if name in rg_ids:
                    what = "red-gate test"
                elif name in baseline:
                    what = "existing test (passed before this task)"
                outcome = results.get(name)
                if outcome is None:
                    green = False
                    product_failure |= rc == 0
                    if rc == 0:
                        failed_tests.add(name)
                    fails.append(f"Green gate: {what} no longer runs: {name}")
                elif outcome == "skipped" and name in skips_ok:
                    continue
                elif outcome != "passed":
                    green = False
                    product_failure |= outcome == "skipped"
                    failed_tests.add(name)
                    fails.append(f"Green gate: {what} is {outcome}: {name}")
                elif name in baseline_paths and name in baseline and where.get(name) != baseline_paths[name]:
                    green = False
                    product_failure |= rc == 0
                    failed_tests.add(name)
                    fails.append(f"Green gate: existing test {name} no longer reports from {baseline_paths[name]}")
            if targeting:
                for name, path in rg_meta.get("story_tests", {}).items():
                    if name in results and where.get(name) != path:
                        green = False
                        product_failure |= rc == 0
                        failed_tests.add(name)
                        fails.append(f"Green gate: locked test {name} no longer reports from {path}")
        if _SWEEP_POLICY in block("test-strategy", text):
            task_sources = {f: (ROOT / f).read_text(encoding=UTF8, errors="ignore")
                            for f in task_test_files(cfg) if (ROOT / f).is_file()}
            in_suite_problems = _in_suite_result_problems(text, task_sources, results)
            if in_suite_problems:
                green = False
                fails.extend(f"Green gate: in-suite sweep: {problem}" for problem in in_suite_problems)
        # the sweep channel gets the same per-test checks, against its own results (a sweep that skips or
        # stops running exits 0, so the exit code alone can't tell)
        sweeps_ok = not sweep_rc
        for name in rg_meta.get("sweep_tests", []):
            outcome = sresults.get(name)
            if outcome != "passed":
                green = sweeps_ok = False
                product_failure |= not sweep_rc
                fails.append(f"Green gate: red-gate test no longer runs: {name}" if outcome is None
                             else f"Green gate: red-gate test is {outcome}: {name}")
        if sweeps and not schedule and sweeps_ok:
            info.append(f"Task sweeps: all {len(sweeps)} file(s) pass{reused}")

        # 2b. saved probes: every sweep a reviewer saved still passes (run from the audit-trail copy)
        failing = []
        for p, prc, pout in probe_runs:
            if prc:
                product_failure |= prc == 1
                failing.append(p["id"])
                why = "its defect class is still there" if prc == 1 else "the probe itself broke (see its output)"
                fails.append(f"Saved probe: {p['id']} (for {p['issue']}) fails with exit {prc}: {why}"
                             f"\n```\n{tail(pout, 15)}\n```")
        if saved and not failing:
            info.append(f"Saved probes: all {len(saved)} pass{reused}")
        for p in saved:  # a promoted probe is kept only while its regression test is (PR #55)
            if isinstance(p, dict) and p.get("promoted") and not p.get("waived") \
                    and (why := promoted_test_problem(p, cfg)):
                fails.append(f"Saved probe: {p.get('id', '?')} was promoted, but {why}. Restore it, or promote "
                             "the probe to another test (`light-harness probe promote`)")
        TEL.update(probes=len(saved), probes_failing=len(failing))
        LAST_VERIFY["product_failure"] = product_failure
        same_inputs = None
        if targeting:
            same_inputs = (approval_state(check_config=True)[0] and redgate_state()[2] == rg_state
                           and reuse_key(cfg, probes(), rg_state, approval, files) == key)
        if targeting and (not hit or ran_sweep):
            failed_files = {where[n] for n in failed_tests if n in where}
            drop_conflicting_reuse(key, failed_tests, failed_files, bool(failing or sweep_rc))
        if targeting and not same_inputs:
            fails.append("Verification inputs changed during the check; run it again")
        if not hit or ran_sweep:
            # Store only a fully passing run, and only if the key is the same after the run as before it
            # (this catches code left changed by the run; a swap that is undone before the run ends can
            # still store a pass, and `verdict pass` trusts it like any other). The stored pass is anchored
            # in the audit trail, and `verdict pass` reuses only an anchored one, so a cache file written by
            # other means can't pass the final gate. Any other real run drops the stored one, so a failing
            # `verify --fresh` is never followed by a reused pass.
            sweep_results = sresults if sresults or (sweeps and not schedule) else None
            if same_inputs is None:
                same_inputs = reuse_key(cfg, probes(), rg_state, approval) == key
            if green and not failing and same_inputs and (not targeting or not fails):
                evidence = {"files": files, "where": where} if targeting else {}
                store_reuse(key, out, results, sweep_results, **evidence)
                anchor_reuse(key, results, sweep_results, **evidence)
            else:
                drop_reuse(files)

        # 3. anti-gaming scan of everything changed since the plan was approved
        #    (covers stubs written before the red gate as well as the implementation)
        base = snap_of(appr[1])
        changed = [f for f in changed_files(base)
                   if matches(f, MACHINERY) or not matches(f, cfg["always_allowed"])]
        test_lits = set()
        for f in test_files(cfg):
            try:
                lines = (ROOT / f).read_text(encoding=UTF8, errors="ignore").splitlines()
            except (IsADirectoryError, FileNotFoundError):
                continue
            test_lits |= string_literals([l for l in lines if re.search(r"assert|expect", l)])
        for f in changed:
            if not (ROOT / f).is_file() or matches(f, MACHINERY):
                continue
            lines = added_lines(base, f)
            is_test = matches(f, cfg["test_globs"])
            for pat, why in FAIL_PATTERNS:
                if is_test and "runtime" in why:
                    continue
                if any(re.search(pat, l) for l in lines):
                    fails.append(f"Anti-gaming: {f} {why}")
            if is_test:
                continue
            cg_fails, cg_warns = code_gaming(f, lines, probes_saved=bool(saved),
                                             waived=matches(f, deviation_paths(text)))
            fails += cg_fails
            warns += cg_warns
            for pat, why in WARN_PATTERNS:
                if any(re.search(pat, l) for l in lines):
                    warns.append(f"Anti-gaming (review): {f} has {why}")
            for l in lines:
                if re.search(r"\b(if|elif|case|when|switch)\b|==", l):
                    hit = [x for x in test_lits if x in l]
                    if hit:
                        warns.append(f"Anti-gaming (review): {f} compares against a test literal "
                                     f"{hit[0]!r}: `{l.strip()[:90]}`")

        # 4. anti-drift: changed files vs. approved scope
        scope = scope_globs(text)
        devs = deviation_paths(text)
        for f in changed:
            if matches(f, MACHINERY):
                # Only a .claude/ entry in the approved §8.1 sanctions this; §10.3 deviations never do
                if ok and machinery_allowed(f, text):
                    warns.append(f"Anti-gaming (review): {f} changes agent permissions or agents "
                                 "(approved in §8.1; reviewer must assess)")
                else:
                    fails.append(f"Anti-gaming: agent permissions or agents modified after approval: {f} "
                                 "(only a .claude/ path listed in the approved §8.1 may change)")
                continue
            if matches(f, cfg["test_globs"] + cfg["protected_globs"]):
                continue
            if matches(f, scope):
                continue
            if f in devs or matches(f, devs):
                warns.append(f"Anti-drift: {f} is outside §8.1 scope (declared deviation; reviewer must assess)")
            else:
                fails.append(f"Anti-drift: {f} changed but is outside §8.1 scope and not declared in §10.3")

    # 5. traceability: every AC exercised by this task's tests (earlier tasks may reuse AC ids), and
    #    each planned sweep has a tagged test
    texts = {f: (ROOT / f).read_text(encoding=UTF8, errors="ignore")
             for f in task_test_files(cfg) if (ROOT / f).is_file()}
    sweep_texts = [(ROOT / f).read_text(encoding=UTF8, errors="ignore")
                   for f in task_sweep_files(cfg) if (ROOT / f).is_file()]
    alltests = "\n".join(list(texts.values()) + sweep_texts)  # [sweep] tags: tracked tests and the sweeps
    missing = [a for a in acs(text) if not re.search(rf"\b{a}\b", "\n".join(texts.values()))]
    if missing:
        fails.append(f"Traceability: no test added or changed in this task references {', '.join(missing)}")
    else:
        info.append(f"Traceability: all {len(acs(text))} ACs referenced by this task's tests")
    specs = rule_specs(text)
    swept = [b for b, s in specs.items() if s["kind"] in SPACE_KINDS and sweep_entries(text, b)]
    unswept = missing_sweeps(text, alltests, tracked_text="\n".join(texts.values()))
    for b in unswept:
        fails.append(f"Traceability: {b} [{specs[b]['kind']}] has no generated sweep test tagged `{b} [sweep]` "
                     "in this task's tests")
    if swept and not unswept:
        info.append(f"Traceability: {', '.join(swept)} covered by [sweep]-tagged tests")
    if task_level(text) == "small":  # #22: no multi-megabyte goldens on a small task, tracked or in the sweep
        for f, n in oversized_test_files(task_test_files(cfg) + _sweep_dir_files()):  # folder (#37 puts them there)
            fails.append(f"Golden size: {f} is {human_size(n)} ({n:,} bytes); a small task allows test files up to "
                         f"{GOLDEN_LIMIT // 1024} KB. Generate the expected results from a small fixture set or from "
                         "`light-harness baseline` instead.")

    # 5b. a `BR-n [sweep]` tag this task added to a tracked test (one added after the red gate included)
    for f, br in tracked_sweep_tags(text, task_added_text(list(texts))):
        fails.append(f"Sweep isolation: {f} carries `{br} [sweep]`, but a task's sweeps live in {SWEEPS}/ "
                     f"(never committed); for a cheap sweep the plan keeps in the suite, §8.4 marks the entry "
                     f"`{br} [sweep] {IN_SUITE}`")

    # 6. over-fit: a rework regression test whose inputs all come from its issue's text
    warns += overfit_warnings(issue_rows(text), texts)

    if ok:
        warns += [f"Config amended after approval: {r} raised (reviewer: check probes and tests that rely on "
                  "the timeout)" for r in raised_timeouts()]
    runner_warn = parallel_runner_warning(cfg)
    if runner_warn:
        warns.append(runner_warn)
    passed = not fails
    TEL.update(failures=len(fails), warnings=len(warns),
               fail_kinds=dict(collections.Counter(f.split(":", 1)[0] for f in fails)))
    report = [f"**Result: {'PASS' if passed else 'FAIL'}** — {now()} (plan {plan_hash(text)})", ""]
    report += [f"- ✓ {i}" for i in info]
    report += [f"- ✗ {f}" for f in fails]
    report += [f"- ⚠ {w}" for w in warns]
    print("\n".join(report))
    if write:
        set_block("verify", "\n".join(report))
    return passed


def baseline_json(source: str, *, scoped: bool = False):
    passing = {n for n, o in LAST_RESULTS.items() if o == "passed"}
    skipped = {n for n, o in LAST_RESULTS.items() if o == "skipped"}
    cfg = load_config()
    where = regression_report_files(cfg, LAST_RESULTS, LAST_FILES) if LAST_FILES or "test_cmd_targeted" in cfg else {}
    if scoped:
        # Keep the next task's inherited regression obligations. The verdict's own
        # evidence separately identifies exactly which tests ran on this revision.
        passing.update((baseline_tests() or set()) - LAST_RESULTS.keys())
        skipped.update((baseline_skipped() or set()) - LAST_RESULTS.keys())
        where = {**baseline_sources(), **where}
    data = {"source": source, "when": now(), "passing": sorted(passing), "skipped": sorted(skipped)}
    if where:
        data["where"] = {n: where[n] for n in sorted((passing | skipped) & where.keys())}
    return json.dumps(data, indent=2) + "\n", data["passing"]


def ensure_baseline():
    """Record which tests already pass before this task changes any code (an existing codebase).
    Runs once per task, on entering Build; skipped when a baseline came with the task's base
    (the finished task it builds on) or when there are no tests yet (new development). With
    test_cmd_files set and no tests yet, an empty baseline is recorded, so the red gate runs only the
    task's test files instead of falling back to the full suite (#56)."""
    cfg = load_config()
    if baseline_tests() is not None:
        return
    if not test_files(cfg):
        if cfg.get("test_cmd_files"):
            body = json.dumps({"source": "no test files before this task", "when": now(), "passing": [],
                               "skipped": []}, indent=2) + "\n"
            record("harness: baseline (0 existing tests: no file matches test_globs)", {"baseline.json": body})
            print("✓ Baseline: no file matches test_globs yet, so there are no existing tests "
                  "(the red gate will run only this task's test files)")
        return
    # The baseline must come from before the task's tests: once a test file has changed (e.g. re-entering
    # Build after the test-author wrote them), a new test passing on stubs would be recorded as "existing"
    # and skip the passes-on-stubs check at the red gate (PR #57 review).
    base = task_base_row()
    changed = task_test_files(cfg, base) if base else []
    if changed:
        print(f"⚠ No baseline recorded: this task already changed test files ({', '.join(changed[:5])}"
              f"{', …' if len(changed) > 5 else ''}), so a run now can't tell existing tests from new ones. "
              "The red gate will run the full suite, and existing tests that pass there need --allow-passing.")
        return
    print_runner_warning(cfg)
    rc, out, results = run_suite(cfg, "baseline")
    if not results:
        print(f"⚠ Couldn't read per-test results from the existing suite (exit {rc}); no baseline "
              f"recorded. Existing tests that pass at the red gate will need --allow-passing.\n{tail(out, 10)}")
        return
    body, passing = baseline_json("existing tests before this task")
    record(f"harness: baseline ({len(passing)} existing tests passing)", {"baseline.json": body})
    print(f"✓ Baseline: {len(passing)} existing tests pass before this task (they must keep passing)")


# --- local ignore rules (.git/info/exclude, never committed) -------------------
def exclude_file() -> Path:
    return common_dir() / "info" / "exclude"


def ensure_excludes(extra: list[str]):
    ex = exclude_file()
    text = ex.read_text(encoding=UTF8) if ex.exists() else ""
    # The harness's own folders (the task's contract and config, and base-commit copies), plus the
    # caches its Python test runs create, so they never land in a snapshot or a commit. Local to this clone; `uninstall` removes the block.
    want = [f"/{LIVE}/", f"/{BASE_DIR}/", "__pycache__/", "*.py[cod]", ".pytest_cache/"] + extra
    m = re.search(rf"{re.escape(EXCLUDE_BEGIN)}\n(.*?){re.escape(EXCLUDE_END)}\n?", text, re.S)
    have = m.group(1).splitlines() if m else []
    lines = have + [w for w in want if w not in have]
    if m and lines == have:
        return
    blk = f"{EXCLUDE_BEGIN}\n" + "".join(l + "\n" for l in lines) + f"{EXCLUDE_END}\n"
    text = (text[:m.start()] + blk + text[m.end():]) if m else (text.rstrip("\n") + ("\n" if text.strip() else "") + blk)
    ex.parent.mkdir(parents=True, exist_ok=True)
    ex.write_text(text, encoding=UTF8)


def strip_excludes() -> bool:
    ex = exclude_file()
    if not ex.exists():
        return False
    text = ex.read_text(encoding=UTF8)
    new = re.sub(rf"{re.escape(EXCLUDE_BEGIN)}\n.*?{re.escape(EXCLUDE_END)}\n?", "", text, flags=re.S)
    if new != text:
        ex.write_text(new, encoding=UTF8)
    return new != text


# --- tasks: one worktree + branch per task -------------------------------------
def resolve_base(ref: str):
    """(sha, finished-task slug or None) for --from: a finished task (`done/<name>` or `<name>`),
    or any branch, tag or commit."""
    for slug in ([ref[5:]] if ref.startswith("done/") else []) + [ref]:
        sha = ref_sha(REF_DONE + slug)
        if sha:
            return sha, slug
    return ref_sha(ref), None


def legacy_files(root: Path) -> list[str]:
    """Light Harness 1.x files committed into the work repo (it vendored itself before 1.4)."""
    found = []
    c = root / "contract.md"
    if c.is_file() and "<!-- harness:plan -->" in c.read_text(encoding=UTF8, errors="replace"):
        found.append("contract.md")
    for f in ("scripts/harness.py", ".harness"):
        if (root / f).exists():
            found.append(f)
    cm = root / "CLAUDE.md"
    if cm.is_file() and LEGACY_MARKER in cm.read_text(encoding=UTF8, errors="replace"):
        found.append("CLAUDE.md (harness rules)")
    return found


def cmd_start_task(args):
    main_wt = main_checkout()
    if not same_path(ROOT, main_wt):
        die(f"run start-task from the main checkout ({main_wt}), not from a task worktree")
    if legacy_files(ROOT):
        die("this repo still has files from Light Harness 1.x, which copied itself into the repo: "
            f"{', '.join(legacy_files(ROOT))}. Light Harness no longer keeps anything in the work "
            "repo. A human should run `light-harness uninstall` here first; it removes those files "
            "and leaves the changes for review.")
    if not ref_sha("HEAD"):
        die("this repository has no commits yet, and a task folder is made from a commit. "
            "Make a first commit (for example `git commit --allow-empty -m \"Initial commit\"`), then retry.")
    slug = slugify(args.name)
    branch = TASK_PREFIX + slug
    if ref_sha(f"refs/heads/{branch}"):
        die(f"branch {branch} already exists; pick another task name")
    if ref_sha(REF_TASKS + slug) or ref_sha(REF_DONE + slug):
        die(f"task {slug!r} already exists or is finished (see `light-harness tasks`); pick another name")
    TEL.update(task=slug)  # only now: a refused name belongs to no task

    ref = args.from_ref or "HEAD"
    sha, from_slug = resolve_base(ref)
    if not sha:
        die(f"unknown ref {ref!r} (use a finished task's name, done/<task>, a branch or a commit)")
    TEL.update(built_on=from_slug or None)

    # Starting config: the task it builds on, else the repo's last task, else the plugin template
    cfg_text = state_file(REF_TASKS + from_slug, "config.json") if from_slug else ""
    repo_cfg = state_dir() / "config.json"
    if not cfg_text.strip() and repo_cfg.exists():
        cfg_text = repo_cfg.read_text(encoding=UTF8)
    if not cfg_text.strip():
        cfg_text = (TEMPLATE / "config.json").read_text(encoding=UTF8)
    baseline = state_file(REF_TASKS + from_slug, "baseline.json") if from_slug else ""

    wdir = Path(json.loads(cfg_text).get("worktree_dir", DEFAULT_CONFIG["worktree_dir"]).format(repo=ROOT.name))
    wroot = (wdir if wdir.is_absolute() else ROOT / wdir).resolve()
    state_dir(create=True)
    ensure_excludes([f"/{wroot.relative_to(ROOT).as_posix()}/"] if is_within(wroot, ROOT) and not same_path(wroot, ROOT) else [])

    path = wroot / slug
    if path.exists():
        die(f"{path} already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    git("worktree", "add", "-q", "-b", branch, str(path), sha)
    (path / LIVE).mkdir(parents=True, exist_ok=True)
    tpl = (TEMPLATE / "contract.md").read_text(encoding=UTF8)
    (path / LIVE / "contract.md").write_text(tpl.replace("<task name>", args.name, 1), encoding=UTF8)
    (path / LIVE / "config.json").write_text(cfg_text, encoding=UTF8)
    set_root(path)
    record(f"harness: task-start {slug} [base:{sha[:12]}]",
           {"baseline.json": baseline} if baseline.strip() else None, slug=slug)
    print(f"✓ Task '{slug}' started\n  folder:   {path}\n  branch:   {branch} (from {ref} @ {sha[:8]})\n"
          f"  contract: {path / LIVE / 'contract.md'}\n"
          f"Run every harness command for it with --task {slug}, e.g. `light-harness status --task {slug}`")


def cmd_finish_task(args):
    name = args.name or args.task
    if name:
        slug = slugify(name)
    else:
        slug = task_slug()
    if not slug:
        die("not in a task worktree; pass the task name: finish-task <name>")
    TEL.update(task=slug)
    main_wt = main_checkout()
    branch = TASK_PREFIX + slug
    st = ref_sha(REF_TASKS + slug)
    done = ref_sha(REF_DONE + slug)
    wt = task_worktree(slug)
    if not st:
        die(f"no task {slug!r} (see `light-harness tasks`)")
    if done and not wt:
        print(f"✓ Task '{slug}' is already finished")
        return
    if wt:
        set_root(wt)
    status = get_status(CONTRACT.read_text(encoding=UTF8) if wt else state_file(st, "contract.md"))
    if status != "Done":
        die(f"task {slug!r} is at {status}; only a task with a PASS verdict (Done) can be finished")
    if wt and git("status", "--porcelain").strip():
        die(f"{wt} has uncommitted changes. Commit the task's work on {branch} first "
            f"(`git add -A && git commit -m \"<summary>\"` in the task folder).")
    tip = ref_sha(f"refs/heads/{branch}", cwd=main_wt)
    if not tip:
        die(f"branch {branch} is gone, so there is nothing to finish")
    try:
        saved = json.loads(state_file(st, PROBES) or "[]")
    except ValueError:
        saved = []
    unkept = unkept_probes(saved if isinstance(saved, list) else [], load_config() if wt else None, tree=tip,
                           check=True)
    if unkept:
        die(f"saved probes not promoted or waived: {', '.join(unkept)}; " + KEEP_HINT)
    vrow = next((r for r in (harness_log() if wt else []) if r[2].startswith("harness: verdict pass")), None)
    if wt and not vrow:
        die("no PASS verdict recorded for this task")
    if vrow:
        reviewed = git("rev-parse", f"{snap_of(vrow[1])}^{{tree}}").strip()
        if git("rev-parse", f"{tip}^{{tree}}").strip() != reviewed:
            die(f"{branch} doesn't match the work the reviewer passed (snapshot {snap_of(vrow[1])[:8]}). "
                "Commit exactly the reviewed work, or reopen the task and review it again.")
    git("update-ref", "-m", f"light-harness: task {slug} done", REF_DONE + slug, tip, cwd=main_wt)
    if wt and CONFIG.exists():  # the next task in this repo starts with this task's stack config
        (common_dir(main_wt) / STATE).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(CONFIG, common_dir(main_wt) / STATE / "config.json")
    if wt and is_within(Path.cwd(), wt):  # can't delete the folder we're running in
        print(f"✓ Task '{slug}' finished. To remove its folder, run\n"
              f"  light-harness finish-task {slug}\nfrom the main checkout ({main_wt}).")
        return
    if wt:
        git("worktree", "remove", str(wt), cwd=main_wt)
    final = branch
    if args.branch and args.branch != branch:
        git("branch", "-m", branch, args.branch, cwd=main_wt)
        final = args.branch
    base_line = git("log", "--first-parent", "--format=%s", REF_TASKS + slug, cwd=main_wt).splitlines()
    base = next((re.search(r"\[base:([0-9a-f]+)\]", s).group(1) for s in reversed(base_line)
                 if s.startswith("harness: task-start") and "[base:" in s), None)
    ahead = git("rev-list", "--count", f"{base}..{tip}", cwd=main_wt, check=False).strip() if base else "?"
    print(f"✓ Task '{slug}' finished: its folder is removed, and the reviewed work is on branch {final} "
          f"({ahead} commit(s) on top of {base[:8] if base else 'its base'}).\n"
          f"  Merge it or open a pull request from it as you would any branch; it carries no harness files.\n"
          f"  Contract and audit trail: `light-harness show {slug}` and `light-harness log {slug}` "
          f"(kept locally in refs/light-harness, never pushed by a normal push).")


def cmd_tasks(args):
    open_ = tasks_in_progress()
    print(f"In progress ({len(open_)}):")
    for slug, p in open_:
        st = get_status((p / LIVE / "contract.md").read_text(encoding=UTF8))
        print(f"  {slug:<30} {st:<10} {p}")
    legacy = [w for w in worktrees() if w.get("branch", "").startswith(f"refs/heads/{TASK_PREFIX}")
              and not is_task_checkout(Path(w["worktree"]))]
    if legacy:
        print(f"Other task/ worktrees, not run by this harness version ({len(legacy)}):")
        for w in legacy:
            print(f"  {w['branch'][len('refs/heads/'):]:<30} {w['worktree']}")
    done = git("for-each-ref", "--sort=-committerdate", "--format=%(refname)\t%(committerdate:short)",
               REF_DONE).splitlines()
    print(f"Done ({len(done)}){', newest first' if done else ''}:")
    for line in done[: args.limit]:
        ref, _, when = line.partition("\t")
        slug = ref[len(REF_DONE):]
        on = TASK_PREFIX + slug if ref_sha(f"refs/heads/{TASK_PREFIX}{slug}") else "branch renamed or removed"
        print(f"  {slug:<30} {when}  ({on})")
    if len(done) > args.limit:
        print(f"  … {len(done) - args.limit} more")


def _slug_arg(args) -> str:
    slug = slugify(args.name) if args.name else (slugify(args.task) if args.task else task_slug())
    if not slug:
        die("pass the task name")
    return slug


def cmd_show(args):
    slug = _slug_arg(args)
    wt = task_worktree(slug)
    if wt and (wt / LIVE / "contract.md").exists():
        sys.stdout.write((wt / LIVE / "contract.md").read_text(encoding=UTF8))
        return
    if not ref_sha(REF_TASKS + slug):
        die(f"no task {slug!r}")
    sys.stdout.write(state_file(REF_TASKS + slug, "contract.md"))


def cmd_log(args):
    slug = _slug_arg(args)
    if not ref_sha(REF_TASKS + slug):
        die(f"no task {slug!r}")
    out = git("log", "--first-parent", "--format=%ad%x09%p%x09%s", "--date=format:%Y-%m-%d %H:%M",
              REF_TASKS + slug)
    print("When              Code      Event")
    for line in out.splitlines():
        when, parents, subj = line.split("	", 2)
        if subj.startswith("harness:"):
            snap = parents.split()[1] if len(parents.split()) > 1 else "?"
            print(f"{when}  {snap[:8]:<8}  {subj.removeprefix('harness: ')}")


def require_human(action: str):
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        die(f"`{action}` must be run by a human in an interactive terminal, not by an agent.", 3)


def confirm(word: str, prompt: str):
    if input(f"{prompt} Type {word} to continue: ").strip() != word:
        die("cancelled")


def cmd_forget(args):
    require_human("forget")
    slug = _slug_arg(args)
    if task_worktree(slug):
        die(f"task {slug!r} is in progress; finish it first")
    refs = [r for r in (REF_TASKS + slug, REF_DONE + slug) if ref_sha(r)]
    if not refs:
        die(f"no task {slug!r}")
    confirm("FORGET", f"This deletes the contract and audit trail of task {slug!r} (its branch is kept).")
    for r in refs:
        git("update-ref", "-d", r)
    n = telemetry.drop_task(common_dir(), slug)
    print(f"✓ Forgot task '{slug}'" + (f" (and its {n} telemetry events)" if n else ""))


# --- uninstall -----------------------------------------------------------------
LEGACY_MARKER = "<!-- light-harness rules -->"
LEGACY_ENV_EXAMPLE = "# Copy to .env and fill in. Never commit .env.\n# EXAMPLE_API_KEY=\n"
LEGACY_GITIGNORE_OWN = {".harness/junit.xml", ".tasks/", "/.tasks/"}
LEGACY_PERMISSIONS = {
    "deny": ["Bash(script:*)", "Bash(git commit --amend:*)", "Bash(git rebase:*)", "Bash(git reset:*)",
             "Bash(git push --force:*)", "Bash(git filter-branch:*)", "Bash(git checkout:*)",
             "Bash(git switch:*)", "Bash(git merge:*)", "Bash(git worktree:*)", "Bash(git branch -d:*)",
             "Bash(git branch -D:*)", "Bash(git branch --delete:*)", "Bash(git tag -d:*)",
             "Bash(git tag --delete:*)", "Bash(git update-ref:*)", "Bash(rm -rf:*)", "Read(.env)",
             "Read(.env.*)"],
    "ask": ["Bash(curl:*)", "Bash(wget:*)", "Bash(ssh:*)", "Bash(scp:*)", "Bash(psql:*)",
            "Bash(mysql:*)", "Bash(git push:*)"],
    "allow": ["Bash(python3 -m pytest:*)", "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)",
              "Bash(git add:*)", "Bash(git commit -m:*)"],
}


def legacy_cleanup(root: Path, dry: bool) -> list[str]:
    """Undo what Light Harness 1.x's installer put into the work repo. Only the harness's own
    content is removed; anything else in a shared file (CLAUDE.md, settings.json, .gitignore) stays.
    Changes are left uncommitted for review."""
    done = []

    def rm(p: Path, why: str):
        done.append(f"delete   {p.relative_to(root).as_posix()}{why}")
        if not dry:
            shutil.rmtree(p) if p.is_dir() else p.unlink()

    c = root / "contract.md"
    if c.is_file() and "<!-- harness:plan -->" in (t := c.read_text(encoding=UTF8, errors="replace")):
        if get_status(t) in ("Draft",):
            rm(c, "")
        else:
            done.append(f"keep     contract.md (status {get_status(t)}: an unfinished in-place task; "
                        "delete it yourself when you no longer need it)")
    h = root / "scripts" / "harness.py"
    if h.is_file() and "Light harness: stage gates" in h.read_text(encoding=UTF8, errors="replace"):
        rm(h, "")
        if not dry and not any((root / "scripts").iterdir()):
            (root / "scripts").rmdir()
    hd = root / ".harness"
    if hd.is_dir():
        own = {"config.json", "redgate.json", "baseline.json", "junit.xml"}
        names = {p.name for p in hd.iterdir()}
        if names <= own:
            rm(hd, "/")
        else:
            for n in sorted(names & own):
                rm(hd / n, "")
            done.append(f"keep     .harness/ (also holds: {', '.join(sorted(names - own))})")
    env = root / ".env.example"
    env_removed = False
    if env.is_file() and env.read_text(encoding=UTF8, errors="replace").replace("\r\n", "\n") == LEGACY_ENV_EXAMPLE:
        rm(env, "")
        env_removed = True

    cm = root / "CLAUDE.md"
    if cm.is_file():
        t = cm.read_text(encoding=UTF8, errors="surrogateescape")
        i = t.find(LEGACY_MARKER)
        if i >= 0:
            rest = t[:i].rstrip()
            done.append("edit     CLAUDE.md (removed the Light Harness rules block from "
                        f"'{LEGACY_MARKER}' to the end of the file; check the diff)")
            if not dry:
                if rest:
                    cm.write_text(rest + "\n", encoding=UTF8, errors="surrogateescape")
                else:
                    cm.unlink()

    sp = root / ".claude" / "settings.json"
    if sp.is_file():
        try:
            s = json.loads(sp.read_text(encoding=UTF8))
        except json.JSONDecodeError:
            s = None
        perms = s.get("permissions") if isinstance(s, dict) else None
        if isinstance(perms, dict):
            removed = 0
            for key in ("deny", "ask", "allow"):
                cur = perms.get(key)
                if not isinstance(cur, list):
                    continue
                keep = [r for r in cur if r not in LEGACY_PERMISSIONS.get(key, []) and "scripts/harness.py" not in r]
                removed += len(cur) - len(keep)
                if keep:
                    perms[key] = keep
                else:
                    perms.pop(key)
            if removed:
                if not perms:
                    s.pop("permissions")
                done.append(f"delete   .claude/settings.json (it held only {removed} Light Harness permission rules)" if not s
                            else f"edit     .claude/settings.json (removed {removed} Light Harness permission rules)")
                if not dry:
                    if s:
                        sp.write_text(json.dumps(s, indent=2) + "\n", encoding=UTF8)
                    else:
                        sp.unlink()
                        if not any(sp.parent.iterdir()):
                            sp.parent.rmdir()

    gi = root / ".gitignore"
    if gi.is_file():
        lines = gi.read_text(encoding=UTF8).splitlines()
        own = set(LEGACY_GITIGNORE_OWN) | ({"!.env.example"} if env_removed else set())
        if any(w.get("branch", "").startswith(f"refs/heads/{TASK_PREFIX}") for w in worktrees(cwd=root)[1:]):
            own -= {".tasks/", "/.tasks/"}  # a 1.x task folder is still there; keep it out of git status
        keep = [l for l in lines if l.strip() not in own]
        if keep != lines:
            done.append(f"edit     .gitignore (removed {', '.join(sorted(own & {l.strip() for l in lines}))})")
            if not dry:
                if any(l.strip() for l in keep):
                    gi.write_text("\n".join(keep) + "\n", encoding=UTF8)
                else:
                    gi.unlink()
    tags = git("tag", "-l", "done/*", cwd=root).split()
    if tags:
        done.append(f"keep     {len(tags)} tag(s) from 1.x ({', '.join(tags[:5])}{', …' if len(tags) > 5 else ''}): "
                    "delete them with `git tag -d <tag>` once you no longer need them")
    return done


def cmd_uninstall(args):
    if not args.dry_run:
        require_human("uninstall")
    main_wt = main_checkout()
    if not same_path(ROOT, main_wt):
        die(f"run uninstall from the main checkout ({main_wt})")
    busy = tasks_in_progress()
    if busy and not args.force:
        die("tasks still in progress: " + ", ".join(f"{s} ({p})" for s, p in busy) +
            ". Finish them (`finish-task`) first, or re-run with --force to drop their folders "
            "(their branches and committed work are kept).")
    dirty = [s for s, p in busy if git("status", "--porcelain", cwd=p).strip()]
    if dirty:
        die(f"these unfinished tasks have uncommitted changes, which --force would lose: {', '.join(dirty)}. "
            "Commit or discard them first.")
    refs = git("for-each-ref", "--format=%(refname)", "refs/light-harness/").split()
    orphans = []
    for r in refs:
        if r.startswith(REF_DONE):
            sha = ref_sha(r)
            if not git("for-each-ref", "--contains", sha, "--count=1", "refs/heads/", "refs/tags/").strip():
                orphans.append(r[len(REF_DONE):])
    if orphans and not args.force:
        die("these finished tasks' work isn't on any branch or tag any more, so uninstalling would lose "
            f"it: {', '.join(orphans)}. Recover it (`git branch <name> refs/light-harness/done/<task>`) "
            "or re-run with --force.")
    plan = [f"remove   unfinished task folder {p} (branch {TASK_PREFIX}{s} is kept)" for s, p in busy]
    if refs:
        plan.append(f"delete   {len(refs)} ref(s) under refs/light-harness/ (task contracts and audit trails)")
    sd = common_dir() / STATE
    if sd.exists():
        plan.append(f"delete   {sd}")
    ex = exclude_file()
    if ex.exists() and EXCLUDE_BEGIN in ex.read_text(encoding=UTF8):
        plan.append("edit     .git/info/exclude (remove the light-harness block)")
    td = ROOT / DEFAULT_CONFIG["worktree_dir"]
    if td.is_dir() and all(any(same_path(c, p) for _, p in busy) for c in td.iterdir()):
        plan.append(f"delete   {DEFAULT_CONFIG['worktree_dir']}/")
    legacy = legacy_cleanup(ROOT, dry=True)
    legacy += [f"keep     {w['worktree']} (a Light Harness 1.x task on {w['branch'][len('refs/heads/'):]}; "
               "it carries its own copy of the 1.x harness. Finish it with that copy, then merge or delete it)"
               for w in worktrees()[1:] if w.get("branch", "").startswith(f"refs/heads/{TASK_PREFIX}")
               and not is_task_checkout(Path(w["worktree"]))]
    if not plan and not legacy:
        print("✓ Nothing to remove: Light Harness has left nothing in this repo.")
        return
    print("Light Harness uninstall" + (" (dry run, nothing changed)" if args.dry_run else "") + ":")
    for line in plan + legacy:
        print(f"  {line}")
    if args.dry_run:
        return
    confirm("UNINSTALL", "\nContracts and audit trails are deleted for good (`light-harness show <task>` "
                         "prints one if you want to keep it).")
    for _, p in busy:
        git("worktree", "remove", "--force", str(p))
    for r in refs:
        git("update-ref", "-d", r)
    if sd.exists():
        shutil.rmtree(sd)
    strip_excludes()
    if td.is_dir() and not any(td.iterdir()):
        td.rmdir()
    legacy_cleanup(ROOT, dry=False)
    print("✓ Light Harness removed." + (" Review and commit the file changes above (`git status`)."
                                         if any(not l.startswith("keep") for l in legacy) else ""))


# --- commands -----------------------------------------------------------------
def cmd_status(args):
    if not CONTRACT.exists():
        open_ = tasks_in_progress()
        print(f"Checkout:  {ROOT} (main checkout, no task here)")
        print("Tasks:     " + (", ".join(f"{s} ({get_status((p / LIVE / 'contract.md').read_text(encoding=UTF8))})"
                                         for s, p in open_) or "none in progress"))
        print("Next:      " + ("pass --task <name>" if open_ else "/light-harness:task-init <name>"))
        return
    text = contract()
    st = get_status(text)
    try:
        ok, msg, _ = approval_state(text, check_config=st == "Plan")
    except Exception as e:  # noqa: BLE001 - status should explain unavailable approval state, not crash
        ok, msg = False, f"approval state unavailable ({type(e).__name__}); re-approval required"
    rg_ok, rg_msg, _ = redgate_state()
    nxt = {"Draft": "/task-init", "Initialize": "/task-plan",
           "Plan": "human approval, then /task-implement" if not ok else "/task-implement",
           "Build": "finish build and `verify`, then /task-review",
           "Review": "reviewer records verdict", "Rework": "/task-implement (fix review issues)",
           "Done": "commit the reviewed work, then finish-task (keeps it on its branch)"}[st]
    slug = task_slug()
    base = task_base_row()
    print(f"Task:      {slug} (folder {ROOT}, branch {TASK_PREFIX}{slug})")
    if base:
        print(f"Base:      {snap_of(base[1])[:8]} {base[2].removeprefix('harness: ')}")
    schedule = _staged_sweeps(text)
    routine = in_suite_rules(text) if _SWEEP_POLICY in block("test-strategy", text) else set()
    swept = [f"{b} [{s['kind']}]" for b, s in rule_specs(text).items()
             if s["kind"] in SPACE_KINDS and b not in schedule and b not in routine and sweep_entries(text, b)]
    staged = [f"{br} ({stage}, {budget} s)" for br, (stage, budget) in schedule.items()]
    amended = effective_approved_row() if ok else None
    amended = amended if amended and amended[2].startswith(AMEND_EVENT) else None
    try:
        cache = reuse_report(load_config())
    except Exception as e:  # status must never fail on this line
        cache = f"unknown ({e})"
    print(f"Status:    {st}\nLevel:     {task_level(text)}\nPlan hash: {plan_hash(text)}\nApproval:  {'✓ ' if ok else '✗ '}{msg}\n"
          f"Red gate:  {'✓ ' if rg_ok else '✗ '}{rg_msg}\n"
          + (f"Config:    {amended[2].removeprefix('harness: ')}\n" if amended else "")
          + f"Verify:    {cache}\n"
          + (f"Review:    round {review_round(text)}\n" if st in ("Build", "Review", "Rework", "Done") else "")
          + f"ACs:       {', '.join(acs(text)) or 'none'}\n"
          + (f"Sweeps:    {', '.join(swept)} (each needs an independent sweep; sweepers run one at a time, "
             "through `light-harness sweep-run`)\n" if swept else "")
          + (f"Planned sweeps: {', '.join(staged)}\n" if staged else "")
          + f"Contract:  {CONTRACT}\nNext:      {nxt}")


def glob_hints(cfg: dict) -> list[str]:
    """`check plan` hints about the test globs (#56): a glob of the task's own that matches no file (fnmatch's
    `*` crosses `/`), and, for a scoped red gate without test_file_globs, files under test_globs that the
    runner may not treat as tests (a helper run on its own leaves an id the full suite never reports)."""
    hints, files = [], all_files()
    own = [g for g in cfg.get("test_globs") or [] if g not in DEFAULT_CONFIG["test_globs"]]
    tfg = cfg.get("test_file_globs") if isinstance(cfg.get("test_file_globs"), list) else []
    for key, globs in (("test_globs", own), ("test_file_globs", tfg)):
        dead = [g for g in globs if isinstance(g, str) and not any(matches(f, [g]) for f in files)]
        if dead:
            hints.append(f"{key}: {', '.join(dead)} match{'es' if len(dead) == 1 else ''} no file in the repo yet. "
                         "Globs match like fnmatch: `*` also crosses `/`, and `**/` may match zero folders, "
                         "so `tests/*.test.mjs` already matches tests in subfolders.")
    if cfg.get("test_cmd_files") and not tfg:
        odd = [f for f in test_files(cfg) if Path(f).suffix.lower() in CODE_EXT
               and Path(f).name not in ("__init__.py", "conftest.py") and not matches(f, TEST_NAME_GLOBS)]
        if odd:
            hints.append("test_cmd_files is set, and test_globs matches code files that don't look like tests ("
                         + ", ".join(odd[:5]) + (", …" if len(odd) > 5 else "") + "). If this task changes one, "
                         "the scoped red gate runs it on its own and verify may then miss its id; set "
                         'test_file_globs to the runner\'s test-file pattern, e.g. ["tests/*.test.mjs"].')
    return hints


def cmd_check(args):
    text = contract()
    probs = check_plan(text) if args.stage == "plan" else check_init(text)
    hints = rule_hints(text)
    if args.stage == "plan":
        try:
            runner_warn = parallel_runner_warning(load_config())
        except (OSError, ValueError, TypeError):  # a broken config is the plan gate's business, not this hint's
            runner_warn = None
        if runner_warn:
            hints.append(runner_warn)
        try:
            cfg = load_config()
            no_tests = bool(cfg.get("test_cmd_files")) and not test_files(cfg)
            hints += glob_hints(cfg)
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            no_tests = False
        if no_tests:  # #56
            hints.append("test_cmd_files is set, but no file matches test_globs yet. Fine if all of this task's "
                         "tests are new (an empty baseline is recorded on entering Build); if test_globs should "
                         "match existing tests, fix it before approval.")
    TEL.update(problems=len(probs), hints=len(hints))
    if probs:
        TEL["reason"] = probs[0][:200]
        print("\n".join([f"✗ {p}" for p in probs] + [f"⚠ {h}" for h in hints]))
        sys.exit(1)
    print("\n".join([f"✓ contract satisfies the {args.stage} gate"] + [f"⚠ {h}" for h in hints]))


def cmd_set_status(args):
    target = args.status
    if target == "Build":
        with _approval_lock():
            _enter_build(args.note or "")
        return
    text = contract()
    cur = get_status(text)
    if target in ("Done", "Rework"):
        die("Done/Rework are set only by `verdict`")
    if target not in TRANSITIONS.get(cur, set()):
        die(f"illegal transition {cur} → {target}. Allowed: {sorted(TRANSITIONS.get(cur, set())) or 'verdict only'}")
    if target == "Initialize":
        probs = check_init(text)
    elif target == "Plan":
        probs = check_plan(text)
    elif target == "Review":
        probs = [] if verify() else ["verification failed (see report above)"]
    else:
        probs = []
    TEL.update(**{"from": cur}, problems=len(probs))
    if probs:
        TEL["reason"] = probs[0][:200]
        die("gate not satisfied:\n  - " + "\n  - ".join(probs))
    if target == "Review":
        # the issues table as the implementer hands it back (issues set to Fixed), so a reviewer's
        # reopening of a Fixed issue is visible to `metrics` (same class reopened)
        # and the worktree as it is on disk, so `verdict pass` can tell if the review changed the work (#22);
        # if it can't be read, any older record is dropped and verdict falls back to the git tree
        try:
            tree_rec = review_tree_record()
        except Exception:  # noqa: BLE001
            if "test_cmd_targeted" in load_config():
                die("cannot enter Review: could not record the candidate revision")
            tree_rec = None
    write_status(target, args.note or "")
    if target == "Review":
        record("harness: review-requested", {REVIEW_TREE: tree_rec})
    print(f"✓ Status: {cur} → {target}")


def _approval_lock(slug: str | None = None):
    return _os_lock(state_dir() / "approvals" / f"{state_ref(slug).removeprefix(REF_TASKS)}.lock")


def _enter_build(note: str):
    text = contract()
    cur = get_status(text)
    if "Build" not in TRANSITIONS.get(cur, set()):
        die(f"illegal transition {cur} → Build. Allowed: {sorted(TRANSITIONS.get(cur, set())) or 'verdict only'}")
    ok, msg, _ = approval_state(text, check_config=True)
    if ok and cur == "Plan":
        ensure_baseline()
        text = contract()
        if get_status(text) != cur:
            ok, msg = False, "status changed while preparing Build; run `set-status Build` again"
        else:
            ok, msg, _ = approval_state(text, check_config=True)
    TEL.update(**{"from": cur}, problems=int(not ok))
    if not ok:
        TEL["reason"] = msg[:200]
        die(f"gate not satisfied:\n  - {msg}")
    write_status("Build", note)
    print(f"✓ Status: {cur} → Build")


def _approval_config_text() -> str | None:
    try:
        return CONFIG.read_bytes().decode(UTF8)
    except FileNotFoundError:
        return None


def _with_approval_note(text: str, note: str, status_entry: str | None = None) -> str:
    plan_end = block_span(text, "plan").end()
    metadata = text[plan_end:]
    updates = {"approval": note}
    if status_entry is not None:
        log = block("status-log", metadata).rstrip()
        updates["status-log"] = f"{log}\n{status_entry}" if log else status_entry
    for key, body in updates.items():
        m = block_span(metadata, key)
        if not m:
            die(f"contract.md is missing the harness:{key} block")
        metadata = metadata[:m.start(1)] + body + "\n" + metadata[m.end(1):]
    return text[:plan_end] + metadata


def cmd_approve(args):
    require_human("approve")
    slug = task_slug()
    ref = state_ref(slug)
    previous = ref_sha(ref)
    text = contract()
    if get_status(text) != "Plan":
        die(f"status is {get_status(text)}; approval happens in Plan")
    config = _approval_config_text()
    try:
        cfg = json.loads(config) if config is not None else {}
    except ValueError:
        die(f"{LIVE}/config.json is not valid JSON")
    if not isinstance(cfg, dict):
        die(f"{LIVE}/config.json is not a JSON object")
    captured_effective_cfg = {**DEFAULT_CONFIG, **cfg}
    probs = check_plan(text, cfg=captured_effective_cfg)
    if probs:
        die("plan is incomplete:\n  - " + "\n  - ".join(probs))
    h = plan_hash(text)
    config_label = (f"Config hash {hashlib.sha256(config.encode(UTF8)).hexdigest()[:16]} ({LIVE}/config.json)"
                    if config is not None else "Config: defaults (no config.json)")
    print(f"Plan hash {h}\n{config_label}\nLevel: {task_level(text)}\nScope: {', '.join(scope_globs(text))}\n"
          f"Steps: {len(list_items('steps', text))}  Risks: {len(table_rows('risks', text))}  "
          f"ACs: {', '.join(acs(text))}\n")
    mach = approved_machinery(text)
    if mach:
        print("⚠ This plan lets the task change agent permissions or agents (Claude Code settings, agents,\n"
              "  commands or skills). Approve only if that is the point of the task:\n"
              + "".join(f"    {g}" + (f"  (covers {', '.join(machinery_kinds(g))})" if machinery_kinds(g) else "")
                        + "\n" for g in mach))
    if input(f'Type APPROVE to approve this plan as "{args.name}": ').strip() != "APPROVE":
        die("not approved")

    stale = "approval prompt is stale; reopen approval by running `approve` again in Plan"
    plan = block("plan", text)
    status_log = block("status-log", text[block_span(text, "plan").end():])

    def confirm_current() -> str:
        if task_slug() != slug or ref_sha(ref) != previous:
            die(stale)
        try:
            current = CONTRACT.read_text(encoding=UTF8)
            current_config = _approval_config_text()
        except (OSError, UnicodeError):
            die(stale)
        plan_region = block_span(current, "plan")
        if (get_status(current) != "Plan" or not plan_region or plan_region.group(1) != plan
                or block("status-log", current[plan_region.end():]) != status_log or current_config != config):
            die(stale)
        return current

    with _approval_lock(slug):
        current = confirm_current()
        when = now()
        note = (f"**Approved by:** {args.name}  \n**When:** {when}  \n**Plan hash:** `{h}`\n\n"
                "_Editing §1–§8 after this point invalidates the approval._")
        approved = _with_approval_note(current, note, f"- {when}: Plan → Plan (approved by {args.name})")

        def check_current():
            if confirm_current() != current:
                die(stale)

        record(f"harness: plan-approved by {args.name} [plan:{h}]",
               {"contract.md": approved, "config.json": config}, slug=slug, before_publish=check_current)
    TEL.update(wait_s=plan_wait())
    print(f"✓ Plan approved by {args.name}. Next: /task-implement")


def cmd_unlock_tests(args):
    require_human("unlock-tests")
    ok, msg, _ = redgate_state()
    if not ok:
        die(f"nothing to unlock: {msg}")
    note = block("redgate").rstrip()
    set_block("redgate", note + f"\n\n**Tests unlocked** by {args.name} at {now()}: {args.reason}")
    record(f"harness: tests-unlocked by {args.name}: {args.reason}")
    TEL.update(unlock_reason=args.reason[:200])  # the reason only, never the --name
    print("✓ Tests unlocked. The test-author may revise tests; the red gate must be passed again.")


TIMEOUT_RAISE_CAP = 3  # amend-config may raise a timeout up to this multiple of its plan-approved value
AMEND_EVENT = "harness: config-amended"
CONC = "{concurrency}"
TIMEOUT_KEYS = ("suite_timeout", "probe_timeout")
_ABSENT = object()


def _argv_name(item) -> str:
    """An argv item's program name: its last path part, without a launcher suffix (.exe, .cmd, .js, .mjs)."""
    name = re.split(r"[\\/]", str(item))[-1]
    return re.sub(r"\.(exe|cmd|js|mjs|cjs)$", "", name, flags=re.I)


def test_runner(cmd: list) -> tuple[str | None, int | None]:
    """The test runner `cmd` starts, and the index of its marker item (the item concurrency arguments follow):
    ("node", index of `--test`) when cmd[0] is node and `--test` comes before the first non-option item;
    ("pytest", index of `pytest`/`py.test` or of `pytest` in `-m pytest`); ("jest"|"vitest", index).
    (None, None) for anything else, including npm-script wrappers."""
    items = [str(x) for x in cmd]
    if items and _argv_name(items[0]).lower() == "node":
        first = next((i for i in range(1, len(items)) if not items[i].startswith("-")), len(items))
        if "--test" in items[1:first]:
            return "node", items.index("--test", 1)
        return None, None
    for i, x in enumerate(items):
        if _argv_name(x).lower() in ("pytest", "py.test") or (x == "pytest" and i and items[i - 1] == "-m"):
            return "pytest", i
    for i, x in enumerate(items):
        if _argv_name(x) in ("jest", "vitest"):
            return _argv_name(x), i
    return None, None


def _conc_value_ok(runner: str, v: str) -> bool:
    if v == CONC:
        return True
    if runner == "node":
        return bool(re.fullmatch(r"[1-9][0-9]*", v))
    if runner == "pytest":
        return bool(re.fullmatch(r"0|[1-9][0-9]*", v)) or v in ("auto", "logical")
    return bool(re.fullmatch(r"[1-9][0-9]*%?", v))  # jest, vitest


def _conc_unit(runner: str, items: list[str], i: int) -> int:
    """How many items starting at `i` form one concurrency argument of `runner` with an allowed value (0: none)."""
    if i >= len(items):
        return 0
    t = items[i]
    nxt = items[i + 1] if i + 1 < len(items) else None
    if runner == "node":
        flags_sep, flags_eq = (), ("--test-concurrency=",)
    elif runner == "pytest":
        flags_sep, flags_eq = ("-n", "--numprocesses"), ("--numprocesses=", "-n=")
    else:
        flags_sep, flags_eq = ("--maxWorkers",), ("--maxWorkers=",)
    if t in flags_sep:
        return 2 if nxt is not None and _conc_value_ok(runner, nxt) else 0
    for f in flags_eq:
        if t.startswith(f):
            return 1 if _conc_value_ok(runner, t[len(f):]) else 0
    if runner == "pytest" and t.startswith("-n") and len(t) > 2 and not t.startswith("-n="):
        return 1 if _conc_value_ok(runner, t[2:]) else 0
    return 0


def strip_concurrency(cmd: list) -> tuple[list, list]:
    """(cmd without its runner's concurrency arguments, the removed items). Only arguments in an allowed
    position are removed: one after another right after the runner's marker item, or (pytest, jest, vitest,
    with no `--` in cmd) the last argument of cmd. Anything else stays, so it shows up as a difference."""
    items = [str(x) for x in cmd]
    runner, marker = test_runner(items)
    if runner is None:
        return list(cmd), []
    drop: set[int] = set()
    i = marker + 1
    while (k := _conc_unit(runner, items, i)):
        drop.update(range(i, i + k))
        i += k
    if runner != "node" and "--" not in items and len(items) - 1 not in drop:
        n = len(items)
        if n - 2 > marker and _conc_unit(runner, items, n - 2) == 2:
            drop.update((n - 2, n - 1))
        elif n - 1 > marker and _conc_unit(runner, items, n - 1) == 1:
            drop.add(n - 1)
    return [x for j, x in enumerate(cmd) if j not in drop], [items[j] for j in sorted(drop)]


def _pos_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and v > 0


def _same(a, b) -> bool:
    """Equal as JSON values (1 and true, or 600 and 600.0, are different config values)."""
    return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def classify_config_change(approved: dict, plan_approved: dict, live: dict) -> dict:
    """The difference between the effective approved config and the live one, for `amend-config` (BR-4).
    Allowed: the test runner's concurrency arguments in test_cmd (position and value rules in
    strip_concurrency), `parallel` (1..4 or removed), and the two timeouts (lowered freely; raised up to
    TIMEOUT_RAISE_CAP x the plan-approved value). Anything else is refused, naming the field.
    Returns {"ok", "changes", "raised", "refused"}."""
    changes, raised, refused = [], [], []
    for key in sorted(set(approved) | set(live)):
        a, l = approved.get(key, _ABSENT), live.get(key, _ABSENT)
        if key == "test_cmd":
            a = DEFAULT_CONFIG["test_cmd"] if a is _ABSENT else a
            l = DEFAULT_CONFIG["test_cmd"] if l is _ABSENT else l
            if _same(a, l):
                continue
            if isinstance(a, list) and isinstance(l, list):
                rest_a, gone = strip_concurrency(a)
                rest_l, new = strip_concurrency(l)
                if _same(rest_a, rest_l):
                    changes.append("test_cmd " + " ".join([f"-{x}" for x in gone] + [f"+{x}" for x in new]))
                    continue
            refused.append("test_cmd: only the test runner's concurrency argument may change (e.g. "
                           "--test-concurrency=…, -n …, --maxWorkers=…, right after the runner)")
            continue
        if a is not _ABSENT and l is not _ABSENT and _same(a, l):
            continue
        if key == "parallel":
            if l is not _ABSENT and not (_pos_int(l) and l <= PARALLEL_MAX):
                refused.append(f"parallel: {json.dumps(l)} is not a whole number from 1 to {PARALLEL_MAX}")
            else:
                old = "(absent)" if a is _ABSENT else json.dumps(a)
                changes.append(f"parallel {old} → " + ("(absent: probes one at a time)" if l is _ABSENT else str(l)))
        elif key in TIMEOUT_KEYS:
            default = DEFAULT_CONFIG[key]
            if l is not _ABSENT and not _pos_int(l):
                refused.append(f"{key}: {json.dumps(l)} is not a positive whole number of seconds")
                continue
            new_v = default if l is _ABSENT else l
            pv = plan_approved.get(key, default) if isinstance(plan_approved, dict) else default
            plan_v = pv if _pos_int(pv) else default
            if new_v > TIMEOUT_RAISE_CAP * plan_v:
                refused.append(f"{key} {plan_v} → {new_v} raises it past {TIMEOUT_RAISE_CAP}x its approved value; "
                               "that needs re-approval")
                continue
            av = default if a is _ABSENT else a
            changes.append(f"{key} {av if _pos_int(av) else default} → {new_v}")
            if new_v > plan_v:
                raised.append(f"{key} {plan_v} → {new_v}")
        else:
            refused.append(f"{key} changed: only concurrency, parallel and timeouts can be amended")
    return {"ok": not refused, "changes": changes, "raised": raised, "refused": refused}


def effective_approved_row():
    """The audit row whose config.json verify compares with (BR-2): the newest config-amended event newer than
    the current plan-approved event, else plan-approved; None when not approved."""
    appr = latest("harness: plan-approved")
    if not appr:
        return None
    for row in harness_log():
        if row[0] >= appr[0]:
            break
        if row[2].startswith(AMEND_EVENT):
            return row
    return appr


def _config_at(sha: str):
    """The config.json object recorded at an audit event, or None if it's missing or not a JSON object."""
    raw = state_file(sha, "config.json")
    try:
        v = json.loads(raw) if raw.strip() else None
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def raised_timeouts() -> list[str]:
    """Timeouts the latest config amendment raised above their plan-approved values (BR-9)."""
    appr, eff = latest("harness: plan-approved"), effective_approved_row()
    if not appr or not eff or eff[0] == appr[0]:
        return []
    plan, amended = _config_at(appr[1]) or {}, _config_at(eff[1]) or {}
    out = []
    for key in TIMEOUT_KEYS:
        p, n = plan.get(key, DEFAULT_CONFIG[key]), amended.get(key, DEFAULT_CONFIG[key])
        p = p if _pos_int(p) else DEFAULT_CONFIG[key]
        if _pos_int(n) and n > p:
            out.append(f"{key} {p} → {n}")
    return out


def parallel_runner_warning(cfg: dict) -> str | None:
    """A warning when test_cmd's runner runs test files in parallel by default and test_cmd has no
    `{concurrency}` (BR-10); None when it has one, runs serially, or isn't a known runner. A well-formed
    `test_cmd_files` (#31) is checked the same way, its warning following test_cmd's."""
    warns = [w for w in (_runner_warning(cfg.get("test_cmd", DEFAULT_CONFIG["test_cmd"]), "test_cmd"),
                         _runner_warning(cfg.get("test_cmd_files"), "test_cmd_files")
                         if cfg.get("test_cmd_files") is not None and not test_cmd_files_problem(cfg) else None)
             if w]
    return " ".join(warns) or None


def _runner_warning(cmd, key: str) -> str | None:
    if not isinstance(cmd, list):
        return None
    items = [str(x) for x in cmd]
    if any(CONC in x for x in items):
        return None
    runner, _ = test_runner(items)

    def value_of(seps, eqs, short=None):
        for i, t in enumerate(items):
            if t in seps:
                return items[i + 1] if i + 1 < len(items) else ""
            for f in eqs:
                if t.startswith(f):
                    return t[len(f):]
            if short and t.startswith(short) and len(t) > len(short):
                return t[len(short):]
        return None

    if runner == "node":
        if value_of((), ("--test-concurrency=",)) == "1":
            return None
        form = "--test-concurrency={concurrency}"
    elif runner == "pytest":
        v = value_of(("-n", "--numprocesses"), ("--numprocesses=", "-n="), "-n")
        if v is None or v in ("0", "1"):
            return None
        form = "-n {concurrency}"
    elif runner in ("jest", "vitest"):
        serial = {"--runInBand", "-i"} if runner == "jest" else {"--no-file-parallelism"}
        if serial & set(items) or value_of(("--maxWorkers",) + (("-w",) if runner == "jest" else ()),
                                           ("--maxWorkers=",)) == "1":
            return None
        form = "--maxWorkers={concurrency}"
    else:
        return None
    return (f"{key} runs {runner}, which runs test files in parallel, and has no {CONC}: "
            f"`lightharness.slots` limits how many suite runs share the machine, not how many test files "
            f"run at once inside one run. Add `{form}` to {key} to cap it.")


def print_runner_warning(cfg: dict) -> None:
    w = parallel_runner_warning(cfg)
    if w:
        print(f"⚠ {w}")


def cmd_amend_config(args):
    require_human("amend-config")
    for label, v in (("--name", args.name), ("--reason", args.reason)):
        if not v.strip():
            die(f"{label} must not be empty")
        if re.search(r"[\r\n]|<!--|-->", v):
            die(f"{label} must be one line, without `<!--` or `-->`")
    slug = task_slug()
    ref = state_ref(slug)
    previous = ref_sha(ref)
    text = contract()
    st = get_status(text)
    if st == "Plan":
        die("status is Plan: the config can still be edited there. Edit config.json, then run `approve` again.")
    if st not in ("Build", "Review", "Rework"):
        die(f"status is {st}: amend-config works in Build, Review and Rework, after the plan is approved")
    ok, msg, _ = approval_state(text)
    if not ok:
        die(f"{msg}; amend-config needs a valid plan approval")
    if not CONFIG.exists():
        die(f"{LIVE}/config.json is missing")
    raw = CONFIG.read_text(encoding=UTF8)
    try:
        live = json.loads(raw)
    except ValueError:
        die(f"{LIVE}/config.json is not valid JSON")
    if not isinstance(live, dict):
        die(f"{LIVE}/config.json is not a JSON object")
    eff, appr = effective_approved_row(), latest("harness: plan-approved")
    approved = _config_at(eff[1])
    if approved is None:
        die("the approved snapshot has no config.json object to compare with; re-approve the plan")
    plan = _config_at(appr[1]) or {}
    if _same(approved, live):
        die("nothing to amend: config.json is the same as the approved one")
    res = classify_config_change(approved, plan, live)
    if not res["ok"]:
        die("can't amend; these changes need re-approval (set-status Plan, then approve):\n  - "
            + "\n  - ".join(res["refused"]))
    summary = "; ".join(res["changes"])
    print(f"Config changes since approval: {summary}")
    if res["raised"]:
        print("⚠ Raised timeouts (the reviewer is told): " + ", ".join(res["raised"]))
    if input(f'Type AMEND to record this as "{args.name}": ').strip() != "AMEND":
        die("not amended")
    if not CONFIG.exists() or CONFIG.read_text(encoding=UTF8) != raw:
        die(f"{LIVE}/config.json changed while waiting; run amend-config again")
    when = now()
    meta = {"name": args.name, "reason": args.reason, "when": when, "changes": res["changes"],
            "raised_timeouts": res["raised"]}
    audited = state_file(eff[1], "contract.md")
    plan_region = block_span(audited, "plan")
    note = block("approval", audited[plan_region.end():] if plan_region else audited).rstrip()
    note = f"{note}\n\n**Config amended** by {args.name} at {when}: {summary} — {args.reason}"

    def check_current() -> str:
        if task_slug() != slug or ref_sha(ref) != previous:
            die("the task audit trail changed; run amend-config again")
        current = contract()
        if get_status(current) != st or block("plan", current) != block("plan", text):
            die("the task stage or plan changed; run amend-config again")
        return current

    snapshot_text = _with_approval_note(check_current(), note)
    record(f"{AMEND_EVENT} by {args.name}: {summary} — {args.reason}",
           {"contract.md": snapshot_text, "config.json": raw, "config-amend.json": json.dumps(meta, indent=2) + "\n"},
           slug=slug, before_publish=check_current)
    TEL.update(changes=len(res["changes"]), raised=len(res["raised"]))
    print("✓ Config amended. The plan approval and the red gate still hold; run `verify`.")


TEST_CMD_FILES_PROBLEM = ("test_cmd_files must be a list of strings with a \"{files}\" argument, e.g. "
                         "[\"python3\", \"-m\", \"pytest\", \"-q\", \"{files}\"]")


def test_cmd_files_problem(cfg) -> str | None:
    """Why `test_cmd_files` is malformed, or None when it is absent or well formed (#31). The plan gate
    checks it, so a typo such as `--files={files}` is caught before approval, and the red gate again."""
    c = cfg.get("test_cmd_files")
    if c is None or (isinstance(c, list) and c and all(isinstance(a, str) for a in c) and "{files}" in c):
        return None
    return TEST_CMD_FILES_PROBLEM


def test_file_globs_problem(cfg) -> str | None:
    """Why `test_file_globs` is malformed, or None when it is absent or a non-empty list of strings (#56)."""
    g = cfg.get("test_file_globs")
    if g is None or (isinstance(g, list) and g and all(isinstance(x, str) and x for x in g)):
        return None
    return 'test_file_globs must be a non-empty list of glob strings, e.g. ["tests/*.test.mjs"]'


TEST_NAME_GLOBS = ["test_*", "*_test.*", "*.test.*", "*.spec.*", "*_spec.*", "*Test.*", "*Tests.*"]


def runnable_test_file(cfg: dict, path: str) -> bool:
    globs = cfg.get("test_file_globs")
    return Path(path).suffix.lower() in CODE_EXT and (not globs or matches(path, globs))


def regression_files(cfg: dict, paths) -> list[str]:
    """Validate and normalize the literal file arguments of a targeted run."""
    selected = set()
    tracked_tests = set(test_files(cfg))
    for raw in paths:
        path = Path(raw.replace("\\", "/"))
        if path.anchor or ".." in path.parts or ":" in raw or any(ord(c) < 32 for c in raw):
            raise ValueError(f"regression file must be a literal repo-relative path: {raw!r}")
        rel = path.as_posix()
        if rel.startswith("-") or rel not in tracked_tests or not runnable_test_file(cfg, rel):
            raise ValueError(f"regression file is not a runnable test file: {raw!r} (check test_file_globs)")
        target = ROOT / path
        if not target.is_file() or target.resolve() != ROOT / path:
            raise ValueError(f"regression file must be a regular file inside the worktree: {raw!r}")
        selected.add(rel)
    return sorted(selected)


def regression_plan(cfg: dict, text: str) -> tuple[str, list[str]]:
    """Read the plan's one top-level Regression entry from §8.4."""
    cmd = cfg.get("test_cmd_targeted")
    if (not isinstance(cmd, list) or not cmd or not all(isinstance(a, str) for a in cmd)
            or not cmd[0] or "{files}" in cmd[0] or cmd.count("{files}") != 1
            or any("{files}" in a and a != "{files}" for a in cmd)):
        raise ValueError('test_cmd_targeted must contain exactly one standalone "{files}" argument')
    if problem := test_file_globs_problem(cfg):
        raise ValueError(problem)
    strategy = block("test-strategy", text)
    headers = list(re.finditer(r"^- Regression:[ \t]*(.*)$", strategy, re.M))
    if len(headers) != 1 or headers[0][1].strip() not in ("scoped", "full"):
        raise ValueError("§8.4 needs exactly one `- Regression: scoped` or `- Regression: full` entry")
    header = headers[0]
    mode = header[1].strip()
    paths = []
    for line in strategy[header.end():].splitlines():
        if not line.strip():
            continue
        if not line[0].isspace():
            break
        item = re.fullmatch(r"[ \t]+- `([^`]+)`[ \t]*", line)
        if not item or mode == "full":
            raise ValueError("§8.4 scoped regression files must be indented bullets with backticked paths")
        paths.append(item[1])
    return mode, regression_files(cfg, paths)


def regression_report_files(cfg: dict, results: dict, where: dict) -> dict:
    """Resolve a JUnit file attribute or an unambiguous pytest classname to a test file."""
    files = [f for f in test_files(cfg) if runnable_test_file(cfg, f)]
    modules = {f: f.rsplit(".", 1)[0].replace("/", ".") for f in files}
    assigned = {}
    for name in results:
        classname = name.partition("::")[0]
        source = where.get(name)
        if not source and ("/" in classname or "\\" in classname) and Path(classname).suffix.lower() in CODE_EXT:
            source = classname
        if source:
            path = reported_test_path(source)
            if path in modules:
                assigned[name] = path
            continue
        matches_module = [f for f, module in modules.items()
                          if classname == module or classname.startswith(module + ".")]
        if not matches_module:
            matches_module = [f for f, module in modules.items()
                              if classname.split(".", 1)[0] == module.rsplit(".", 1)[-1]]
        if len(matches_module) == 1:
            assigned[name] = matches_module[0]
    return assigned


def targeted_report_problems(files: list[str], results: dict, where: dict) -> list[str]:
    missing = sorted(set(files) - {where.get(name) for name in results})
    return ([f"selected file reported no tests: {f}" for f in missing]
            + [f"test result has no selected source file: {n}" for n in sorted(results) if where.get(n) not in files])


def scoped_cmd(cfg) -> bool:
    """True when the config has `test_cmd_files` (#31): the red gate then runs only the task's test files.
    It must be a list of strings with a `{files}` argument, or the red gate refuses to run."""
    problem = test_cmd_files_problem(cfg) or test_file_globs_problem(cfg)
    if problem:
        die(problem)
    return cfg.get("test_cmd_files") is not None


def scoped_run_files(cfg, mine: list[str]) -> tuple[list[str], str | None]:
    """The task test files the scoped red gate passes to the runner (#31): its code files, not data files
    such as fixtures. An empty list means the full suite: always without `test_cmd_files` (reason None);
    with it, when no code file is left or a path still came back quoted by git (a safety net: such a name
    would be no file to the runner), with the reason to print."""
    if not scoped_cmd(cfg):
        return [], None
    if any(f.startswith('"') for f in mine):
        return [], "test_cmd_files is set, but a changed path came back quoted by git: running the full suite"
    # test_file_globs (optional, #56): the runner's own test-file pattern, so a helper module under test_globs
    # isn't run on its own (it would leave a file-level id the full test_cmd never reports).
    files = [f for f in mine if runnable_test_file(cfg, f)]
    if not files:
        return [], "test_cmd_files is set, but this task changed no test code files: running the full suite"
    return files, None


FULL_SUITE_FALLBACK = "\n".join([
    "⚠ ─────────────────────────────────────────────────────────────────────────────",
    "⚠ test_cmd_files is set, but no baseline recorded for this task: running the FULL",
    "⚠ suite, not only this task's test files (without a baseline the red gate can't",
    "⚠ tell existing tests from new ones). This can take much longer.",
    "⚠ The baseline is recorded only on entering Build, before this task's tests",
    "⚠ exist; once they are written it can't be recorded honestly, so it isn't",
    "⚠ re-recorded later (#46). For the next task, make sure the runner writes its",
    "⚠ junit report before entering Build. Existing tests that pass here need",
    "⚠ --allow-passing.",
    "⚠ ─────────────────────────────────────────────────────────────────────────────"])


def cmd_redgate(args):
    cfg = load_config()
    text = contract()
    if get_status(text) != "Build":
        die(f"status is {get_status(text)}; the red gate runs in Build")
    ok, msg, _ = approval_state(text)
    if not ok:
        die(msg)
    if redgate_state()[0]:
        die("red gate already passed for this plan. A human must run `unlock-tests` to redo it.")
    tests = test_files(cfg)
    if not tests:
        die(f"no test files found (see test_globs in {LIVE}/config.json)")
    base = task_base_row()
    mine = task_test_files(cfg, base)
    sweeps = task_sweep_files(cfg)
    if not mine:
        die("no test files were added or changed in this task; write this task's tests first"
            + (f" (sweeps in {SWEEPS}/ don't count: the ACs are traced to tracked tests)" if sweeps else ""))
    if sweeps and not cfg.get("test_cmd_files"):
        die(f"this task has sweep tests in {SWEEPS}/, but {LIVE}/config.json has no `test_cmd_files` to run "
            "them with: the test command with a `{files}` element, e.g. [\"python3\", \"-m\", \"pytest\", \"-q\", "
            "\"{files}\"]. It belongs in the plan's config: set it during /light-harness:task-plan, before approval.")
    snap = sweep_snapshot()
    sweep_texts = {}
    for f in snap:
        try:
            sweep_texts[f] = (ROOT / f).read_bytes().decode(UTF8)
        except UnicodeDecodeError:
            die(f"{f} isn't UTF-8 text; keep the sweep folder to text files")
    tracked = {f: (ROOT / f).read_text(encoding=UTF8, errors="ignore") for f in mine if (ROOT / f).is_file()}
    schedule = _staged_sweeps(text)
    if schedule:
        _, problems = _sweep_batches(schedule, {f: sweep_texts[f] for f in sweeps})
        if problems:
            die("Sweep plan: " + "\n".join(problems))
    elif snap and not any(sweep_entries(text, br) and br not in in_suite_rules(text) for br in rule_specs(text)):
        die("Sweep plan: task sweep files require an approved exploratory [sweep] entry in §8.4")
    alltests = "\n".join(list(tracked.values()) + [sweep_texts[f] for f in sweeps])
    missing = [a for a in acs(text) if not re.search(rf"\b{a}\b", "\n".join(tracked.values()))]
    if missing:
        die(f"this task's tests don't reference: {', '.join(missing)} (each AC needs at least one test; "
            f"a sweep in {SWEEPS}/ doesn't count for an AC)")
    tagged = tracked_sweep_tags(text, task_added_text(mine, base))
    if tagged:
        die("these tracked test files carry a `[sweep]` tag, but a task's sweeps live in its own sweep folder, "
            f"{SWEEPS}/ (never committed): "
            + ", ".join(f"{f} ({br} [sweep])" for f, br in tagged)
            + f". Move the sweep there; or, for a cheap sweep the plan keeps in the suite, mark its §8.4 entry "
            f"`BR-n [sweep] {IN_SUITE}` during /light-harness:task-plan (before approval).")
    specs = rule_specs(text)
    unswept = missing_sweeps(text, alltests, tracked_text="\n".join(tracked.values()))
    if unswept:
        die("these approved sweep rules have no generated sweep in this task's tests: "
            + ", ".join(f"{b} [{specs[b]['kind']}]" for b in unswept)
            + ". Write the sweep from the §8.4 entry and tag it with `BR-n [sweep]` in its docstring or title.")
    preserve = [b for b, s in specs.items() if s["kind"] == "Preservation" and sweep_entries(text, b)]
    # With test_cmd_files, only this task's test files run (#31): its code files, not data files such as
    # fixtures under tests/. Without a recorded baseline the red gate
    # can't tell existing tests from new ones in a changed file, so it runs the whole suite as before.
    run_files, why = scoped_run_files(cfg, mine)
    if why:
        print(why)
    baseline = baseline_tests()
    if run_files and baseline is None:
        print(FULL_SUITE_FALLBACK)
        run_files = []
    scoped = bool(run_files)
    baseline = baseline or set()
    unpassed = [f for f in mine if f not in run_files] if scoped else []
    if unpassed:
        print("Changed test files not passed to the runner (not code files"
              + (", or not matching test_file_globs" if cfg.get("test_file_globs") else "") + "): "
              + ", ".join(unpassed)
              + ". Tests that read them get no passes-on-stubs check here; verify runs the full suite.")
    print_runner_warning(cfg)
    rc, out, results = (run_suite(cfg, "redgate", files=run_files, scope="targeted") if scoped
                        else run_suite(cfg, "redgate"))
    leaked = suite_ran_sweeps(results)
    if leaked:
        die("Sweep isolation: " + sweep_leak_message(leaked))
    sresults = {}
    if sweeps and not schedule:  # existing approvals keep the red-gate sweep pass
        src, sout, sresults = run_sweeps(cfg, "redgate", sweeps)
        if not sresults and (src == 0 or src in cfg["red_exit_codes"]):
            die(f"the sweep pass (exit {src}) wrote no junit results for its {len(sweeps)} file(s), so its tests "
                "can't be checked one by one. `test_cmd_files` must write the junit report the harness reads: "
                f"with pytest, `junit_arg` (now {json.dumps(cfg.get('junit_arg') or '')}) is appended to it; "
                "with `node --test`, put `--test-reporter=junit` and `--test-reporter-destination=<junit_path>` "
                "in `test_cmd_files` itself; with jest, the jest-junit reporter. Fix the config during "
                f"/light-harness:task-plan.\n{tail(sout)}")
        rc, out = combined_rc(cfg, rc, src), (out + "\n" + sout).strip()
    if rc == 0:
        die("tests PASS before implementation — they don't prove anything yet. "
            "The test-author must write tests that fail against the stubs.")
    if rc not in cfg["red_exit_codes"]:
        die(f"test run exited {rc} (collection/usage error, not test failures). Make sure stubs "
            f"exist so tests import and fail on assertions.\n{tail(out)}")
    # Tests that passed before this task (earlier tasks, existing code) are expected to pass;
    # only this task's new tests must fail against the stubs.
    # A sweep is never an existing test: only the tracked suite's results meet the baseline
    existing = baseline & set(results)
    passing = sorted([n for n, o in results.items() if o == "passed" and n not in existing]
                     + [n for n, o in sresults.items() if o == "passed"])
    # A Preservation sweep compares the new code with the base outcomes, so it passes on stubs that keep
    # the base code. It is recognised by its tag (`BR-n [sweep]` for a Preservation rule, on that test in
    # that module) and its own name (`…sweep…`); listed for the reviewer instead of refused.
    names = sweep_test_names({f: (ROOT / f).read_text(encoding=UTF8, errors="ignore") for f in mine
                              if (ROOT / f).is_file()} | {f: sweep_texts[f] for f in sweeps}, preserve) \
        if preserve else set()
    passing_sweeps = [n for n in passing if is_tagged_sweep(n, names)]
    passing = [n for n in passing if n not in passing_sweeps]
    broken = sorted(n for n in existing if results[n] != "passed")
    # An existing test that already skipped before this task (a platform skip, #56) may skip here too;
    # only this task's own tests must not. A baseline without a list of skips lets none through.
    skipped_before = baseline_skipped() or set()
    existing_skipped = sorted(n for n, o in results.items() if o == "skipped" and n in skipped_before)
    skipped = sorted([n for n, o in results.items() if o == "skipped" and n not in skipped_before]
                     + [n for n, o in sresults.items() if o == "skipped"])
    errors = sorted(n for r in (results, sresults) for n, o in r.items() if o == "error")
    TEL.update(new_tests=len(set(results) - existing) + len(sresults), passing_new=len(passing), passing_sweeps=len(passing_sweeps),
               skipped=len(skipped), errored=len(errors), existing_broken=len(broken))
    if skipped:
        die("skipped tests at red gate: " + ", ".join(skipped))
    if passing and not args.allow_passing:
        die("these new tests already pass against the stubs (they may be vacuous):\n  " + "\n  ".join(passing) +
            "\nFix them, or re-run with --allow-passing \"<reason>\" (recorded in the contract)."
            + ("\nA Preservation sweep that passes on stubs keeping the base code is accepted without it when "
               "the test's own name contains `sweep` and its docstring or title holds `BR-n [sweep]` for a "
               "[Preservation] rule." if preserve else ""))
    # A scoped run sees only this task's files, so the ids verify requires are the baseline's plus its own.
    # The task's sweeps are never among them: their ids go to `sweep_tests` (never `tests`, `existing` or a baseline).
    meta = {"tests": sorted(baseline | set(results)) if scoped else sorted(results), "existing": sorted(existing),
            "passing_at_red": passing, "passing_sweeps": passing_sweeps, "allow_passing": args.allow_passing,
            "base": snap_of(base[1]) if base else None, "plan_hash": plan_hash(text), "when": now()}
    if scoped:
        meta.update(mode="scoped", files=run_files)
    if "test_cmd_targeted" in cfg:
        reported = regression_report_files(cfg, results, LAST_FILES)
        story_files = [f for f in mine if runnable_test_file(cfg, f)
                       and (cfg.get("test_file_globs") or f in reported.values()
                            or matches(Path(f).name, TEST_NAME_GLOBS))]
        unattributed = [n for n in results if n not in reported or (scoped and reported[n] not in run_files)]
        meta.update(story_files=sorted(story_files),
                    story_tests={n: f for n, f in reported.items() if f in story_files},
                    story_unattributed=sorted(unattributed),
                    red_reported=sorted(results))
    if snap:
        meta["sweeps"] = snap
    if sresults:  # checked one by one at verify, apart from `tests`
        meta["sweep_tests"] = sorted(sresults)
    if existing_skipped:  # verify lets them keep skipping
        meta["existing_skipped"] = existing_skipped
    new_count = len(results) - len(existing) - len(existing_skipped) + len(sresults)
    lines = [f"**Passed** {now()} — {new_count if results else '?'} new tests, all failing against stubs"
             + (f" apart from {len(passing_sweeps)} Preservation sweep(s)." if passing_sweeps else "."),
             "- Mode: " + (f"scoped to {len(run_files)} task test file{'' if len(run_files) == 1 else 's'}" if scoped
                           else "full suite"),
             f"- Test files locked: {', '.join(tests)}",
             f"- ACs covered: {', '.join(acs(text))}"]
    if existing:
        lines.append(f"- Existing tests (passed before this task; must keep passing): {len(existing)}")
    if existing_skipped:
        lines.append(f"- Existing tests skipped before this task, allowed to skip: {', '.join(existing_skipped)}")
    if broken:
        lines.append(f"- ⚠ Existing tests failing against the stubs (must pass again at verify): {', '.join(broken)}")
    if errors:
        lines.append(f"- ⚠ {len(errors)} tests errored (not failed) at red gate: {', '.join(errors)}")
    if snap:
        lines.append(f"- Task sweeps locked ({SWEEPS}/, never committed): {', '.join(snap)}")
    if passing_sweeps:
        lines.append(f"- Preservation sweeps passing on stubs that keep the base code (expected; "
                     f"{', '.join(preserve)}): {', '.join(passing_sweeps)}")
    if passing:
        lines.append(f"- ⚠ Allowed passing at red gate ({args.allow_passing}): {', '.join(passing)}")
    set_block("redgate", "\n".join(lines))
    extra = {"redgate.json": json.dumps(meta, indent=2) + "\n"}
    if snap:
        extra[SWEEPS_RECORD] = json.dumps(sweep_texts, indent=2) + "\n"
    record(f"harness: red-gate [plan:{plan_hash(text)}]", extra)
    print("✓ Red gate passed; tests are locked. Implement until green, then run `verify`.")


def cmd_verify(args):
    st = get_status()
    if st not in ("Build", "Review") and not (st == "Rework" and "test_cmd_targeted" in load_config()):
        die(f"status is {st}; verify runs in Build/Review")
    sys.exit(0 if verify(fresh=args.fresh, full=args.full, additional=args.test_file) else 1)


def verification_rework(round_: int, reason: str) -> None:
    """Record the attempted verdict and leave the candidate for another review round."""
    set_block("verdict", f"**Verdict: FAIL** — {now()}  \n{reason}  \nReview round: {round_}")
    write_status("Rework", reason)
    record("harness: verdict fail by verification")
    TEL.update(review_round=round_)
    die(f"PASS refused: {reason}. Status → Rework")


def cmd_verdict(args):
    if args.fresh and args.result != "pass":
        die("--fresh only applies to verdict pass")
    text = contract()
    if get_status(text) != "Review":
        die(f"status is {get_status(text)}; verdicts are recorded in Review")
    rows = issue_rows(text)
    round_ = review_round(text)
    approval_sha, approved = review_approval()
    rules, approved_acs = rule_specs(approved), set(acs(approved))
    scope_approved = finding_schema_approved(approved)
    audit = harness_log()
    previously_blocking = prior_blocking_findings(audit)
    accepted = accepted_follow_ups(audit) if follow_ups(rows) else {}
    unresolved, blocking, protected, illegal, fus, pending = [], [], [], [], [], []
    seen = set()
    for r in rows:
        iid, severity, status = r["id"], r["severity"], r["status"]
        sev, st = severity.lower(), status.lower()
        fu = is_follow_up(st)
        fields = finding_fields(r)
        scope_blocking = finding_blocks(fields)
        if iid.upper() in seen:
            illegal.append(f"{iid}: duplicate finding ID")
        seen.add(iid.upper())
        if sev not in ("critical", "high", "medium", "low"):
            illegal.append(f"{iid}: unknown severity '{severity}'")
        if st not in ("open", "fixed", "resolved", "won't fix", "wont fix") and not fu:
            illegal.append(f"{iid}: unknown status '{status}'")
        if st.startswith("won") and sev != "low":
            illegal.append(f"{iid}: Won't fix is only allowed for Low severity")
        if fu and round_ < FOLLOW_UP_ROUND:
            illegal.append(f"{iid}: Follow-up is allowed from review round {FOLLOW_UP_ROUND} (this is round {round_})")
        illegal.extend(f"{iid}: {p}" for p in finding_problems(r, fields, rules, approved_acs,
                                                              require_evidence=scope_approved))
        if iid.upper() in previously_blocking and not scope_blocking:
            illegal.append(f"{iid}: retain the earlier blocking scope or impact when recording its resolution")
        if scope_blocking and (fu or st.startswith("won")):
            illegal.append(f"{iid}: blocking scope or impact must be resolved in Review")
        if sev in BLOCKING_SEVERITIES:  # #22: severity follows the failure direction
            d = issue_direction(r)
            if d == "more work":
                illegal.append(f"{iid}: a {severity} issue with Direction: more work must be Low")
            elif d is None:
                illegal.append(f"{iid}: a {severity} issue must state its failure direction (Direction: wrong result, "
                               "or Direction: more work and Low)")
        if fu:
            if approval_sha and accepted.get(iid) == follow_up_key(approval_sha, round_, r):
                fus.append(iid)
            else:
                pending.append(iid)
        elif st != "resolved" and not st.startswith("won"):
            unresolved.append(iid)
            if sev in BLOCKING_SEVERITIES:
                blocking.append(f"{iid} ({severity}, {status})")
            elif scope_blocking:
                protected.append(iid)
    illegal.extend(f"{iid}: earlier blocking finding is missing from §11.2" for iid in sorted(previously_blocking - seen))
    TEL.update(issues=dict(collections.Counter(r["severity"].lower() or "?" for r in rows)),
               unresolved=len(unresolved), blocking=len(blocking) + len(protected),
               same_class_reopened=same_class_reopened(issue_rounds(task_slug()) + [rows]))
    if illegal:
        die("issues table invalid:\n  - " + "\n  - ".join(illegal))

    extra = None
    if args.result == "pass":
        cfg = load_config()
        targeting = "test_cmd_targeted" in cfg
        problems = []
        if blocking:
            problems.append("unresolved Critical/High/Medium issues: " + ", ".join(blocking))
        if protected:
            problems.append("unresolved findings with blocking scope or impact: " + ", ".join(protected))
        if pending:
            problems.append("follow-ups need human acceptance for this approval, round and finding: " + ", ".join(pending))
        checked = set(re.findall(r"-\s*\[[xX]\]\s*(AC-\d+)", block("ac-check", text)))
        unchecked = [a for a in acs(text) if a not in checked]
        if unchecked:
            problems.append("ACs not ticked in §11.1: " + ", ".join(unchecked))
        unkept = unkept_probes(probes(), cfg, check=True)
        if unkept:
            problems.append("saved probes not promoted or waived: " + ", ".join(unkept) + "; " + KEEP_HINT)
        if problems:
            die("PASS refused:\n  - " + "\n  - ".join(problems))
        # #22: a reviewer or sweeper must not change the work (a Bash write can get past the guard)
        changed, how = review_tree_changes()
        if changed:
            more = f" and {len(changed) - 20} more" if len(changed) > 20 else ""
            if targeting and how != "error":
                verification_rework(round_, f"candidate changed since Review began: {', '.join(changed[:20])}{more}")
            die(f"PASS refused: tracked files changed since Review began: {', '.join(changed[:20])}{more}. A reviewer "
                "or sweeper must not change the work: restore them, or record FAIL so the implementer handles them "
                "in Rework." + (" (compared by git tree: line endings and the exec bit were not checked)"
                                if how == "git tree" else ""))
        # Legacy tasks still need their full verify pass before recording the verdict.
        if not targeting and not args.fresh and anchored_hit() is None:
            why = LAST_REUSE_FAILURE or reuse_report(load_config())
            die("PASS refused: there is no passing `light-harness verify` on exactly this tree and configuration "
                f"({why}), so the review didn't see what would be passed. Nothing was run. Re-run "
                "`light-harness verify`, have the reviewer review again, then record the verdict "
                "(`verdict pass --fresh` runs the suite here instead).")
        # The final gate reuses the stored pass only if nothing in its key changed and the pass is anchored
        # in the audit trail (so a cache file written by other means runs fresh); `--fresh` always runs
        verified = verify(fresh=args.fresh, require_anchor=True, final=targeting)
        if not targeting and not verified:
            die("PASS refused: verification fails on the current tree")
        current = contract()
        if (get_status(current) != "Review" or review_round(current) != round_ or issue_rows(current) != rows
                or plan_hash(current) != plan_hash(text) or (fus and review_approval()[0] != approval_sha)):
            die("PASS refused: the reviewed findings or approval changed; run verdict again")
        if targeting:
            changed, how = review_tree_changes()
            if changed and how == "error":
                die("PASS refused: the reviewed revision could not be checked")
            if changed:
                verification_rework(round_, f"candidate changed during verification: {', '.join(changed[:20])}")
            if not verified and LAST_VERIFY.get("product_failure"):
                verification_rework(round_, "approved regression verification failed (see §10 and suite output)")
        if not verified:
            die("PASS refused: verification fails on the current tree")
        # Everything passing now is the baseline for the next task built on this one
        extra = {"baseline.json": baseline_json(f"verdict pass ({task_slug()})",
                                                scoped=LAST_VERIFY.get("scope") == "scoped")[0]}
        if targeting:
            extra["verdict-verification.json"] = json.dumps(LAST_VERIFY, indent=2) + "\n"
    elif not unresolved:
        die("FAIL needs at least one unresolved issue in §11.2 so the implementer knows what to fix")

    new = "Done" if args.result == "pass" else "Rework"
    open_low = [i for i in unresolved if i not in " ".join(blocking)]
    body = (f"**Verdict: {args.result.upper()}** by {args.by} — {now()}  \n"
            f"Issues: {len(rows)} logged, {len(unresolved)} unresolved"
            + (f" (blocking: {', '.join(blocking)})" if blocking else "")
            + (f"; open Low: {', '.join(open_low)}" if open_low and args.result == "pass" else "")
            + (f"; follow-ups: {', '.join(fus)}" if fus else "")
            + (f"  \nSuite and probes: {verdict_source(LAST_VERIFY)}" if args.result == "pass" else "")
            + f"  \nReview round: {round_}")
    if args.result == "fail":
        changed, _ = review_tree_changes()
        if changed:
            body += f"  \nChanged since Review began: {', '.join(changed)}"
    follow = ""
    if fus and args.result == "pass":
        slug = task_slug()
        items = []
        for fr in follow_ups(rows):
            items.append(f"- {fr['id']} ({fr.get('severity', '')}, {issue_direction(fr) or '-'}, {fr.get('area', '')}): "
                         f"{fr.get('description', '')}\n```sh\n{gh_issue_command(slug, round_, fr)}\n```")
        follow = ("**Follow-ups** (not blocking; create each with the command below)\n" + "\n".join(items))
        body += "\n\n" + follow
    set_block("verdict", body)
    write_status(new, f"verdict {args.result} by {args.by}")
    earlier = trail()
    record(f"harness: verdict {args.result} by {args.by}", extra)
    rounds = sum(s.startswith("harness: verdict") for _, s in earlier)
    TEL.update(review_round=rounds + 1)
    if args.result == "pass":  # the task is done: its lead time and first-pass result, for OTel dashboards
        start = next((t for t, s in earlier if s.startswith("harness: task-start")), earlier[0][0] if earlier else None)
        TEL.update(lead_time_s=round(time.time() - start, 3) if start else None, first_pass=rounds == 0)
    print(f"✓ Verdict {args.result.upper()} → Status {new}"
          + (". Next: commit the reviewed work on the task branch, then `finish-task`." if new == "Done"
             else ". Next: /task-implement to fix the issues, then /task-review."))
    if follow:
        print("\n" + follow)


def trail(slug: str | None = None) -> list:
    """A task's audit trail as [(epoch, subject)], oldest first (harness events only)."""
    rows = git("log", "--first-parent", "--reverse", "--format=%ct%x09%s", state_ref(slug), check=False).splitlines()
    return [(int(t), s) for t, _, s in (r.partition("\t") for r in rows) if t.isdigit() and s.startswith("harness:")]


def plan_wait():
    """Seconds since this task's plan was put up for approval (its last successful
    `set-status Plan`), or None if the event log doesn't say."""
    try:
        slug = task_slug()
        asked = [e["_t"] for e in telemetry.read_events(common_dir()) if e["event"] == "command"
                 and e.get("command") == "set-status" and e.get("target") == "Plan" and e.get("ok")
                 and e.get("task") == slug]
    except (OSError, ValueError, SystemExit):
        return None
    return round(time.time() - asked[-1], 3) if asked else None


def cmd_metrics(args):
    common = common_dir()
    trails = {}
    for ref in git("for-each-ref", "--format=%(refname)", REF_TASKS).split():
        trails[ref[len(REF_TASKS):]] = trail(ref[len(REF_TASKS):])
    finished = {r[len(REF_DONE):] for r in git("for-each-ref", "--format=%(refname)", REF_DONE).split()}
    name = args.name or args.task
    slug = slugify(name) if name else None
    if slug and slug not in trails:
        die(f"no task {slug!r} (see `light-harness tasks`)")
    data = telemetry.kpis(trails, finished, telemetry.read_events(common),
                          issue_rounds={s: issue_rounds(s) for s in trails}, levels=task_levels(trails))
    if args.json:
        print(json.dumps(data["tasks"][slug] if slug else data, indent=2, default=str))
    else:
        print(telemetry.render(data, slug))


def cmd_telemetry(args):
    cwd = main_checkout()
    if args.action == "status":
        common = common_dir()
        on = telemetry.enabled(cwd)
        log = telemetry.log_path(common)
        nick, scope = telemetry.engineer(cwd), telemetry.engineer_scope(cwd)
        url = telemetry.otlp_endpoint(cwd)
        n = len(log.read_text(encoding=UTF8).splitlines()) if log.is_file() else 0
        print(f"Telemetry: {'on' if on else 'off (LIGHT_HARNESS_TELEMETRY or git config lightharness.telemetry)'}\n"
              f"Event log: {log} ({n} events; local, inside .git, never committed or pushed)\n"
              f"Export:    {url or 'none (set LIGHT_HARNESS_OTLP_ENDPOINT to send events to an OTLP collector)'}\n"
              f"Engineer:  " + (f"opted in as {nick!r} ({scope})" if nick else
                                "not opted in: events carry no engineer identity"))
        return
    require_human(f"telemetry {args.action}")
    if args.action == "opt-in":
        if not args.nickname:
            die("pick the name your events carry: telemetry opt-in --as <nickname>")
        err = telemetry.set_engineer(cwd, args.nickname.strip(), args.repo)
        if err:
            die(err)
        real = git("config", "user.name", check=False, cwd=cwd).strip()
        print(f"✓ Opted in as {args.nickname.strip()!r} for {'this repo' if args.repo else 'all your repos'}. "
              "Your harness events now carry this nickname and nothing else about you.")
        if real and real.casefold() == args.nickname.strip().casefold():
            print("  Note: this is your git user name. Pick a nickname instead if you'd rather stay pseudonymous.")
        print("  Opt out at any time with `telemetry opt-out`" + (" --repo" if args.repo else "") + ".")
    else:
        err = telemetry.set_engineer(cwd, None, args.repo)
        if err:
            die(err)
        print(f"✓ Opted out ({'this repo' if args.repo else 'all your repos'}). New events carry no engineer identity.")
        if telemetry.engineer(cwd):
            print(f"  Still opted in as {telemetry.engineer(cwd)!r} through {telemetry.engineer_scope(cwd)}; "
                  "run opt-out " + ("without --repo" if args.repo else "with --repo") + " too.")


# Commands whose outcome is a telemetry event: gates, stage moves and task lifecycle
TRACKED = {"check", "set-status", "approve", "unlock-tests", "amend-config", "redgate", "verify", "verdict",
           "start-task", "finish-task", "telemetry", "probe", "accept-follow-up"}
HUMAN_ONLY = {"approve", "unlock-tests", "amend-config", "telemetry", "accept-follow-up"}


def run_tracked(args):
    """Run a command and record its outcome (ok or refused, why, how long) as a `command` event."""
    common, slug, t0, code = quiet_common(), quiet_slug(), time.monotonic(), 0
    try:
        args.f(args)
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        raise
    except SuiteTimeout:
        code = 124
        raise
    except BaseException:
        code = 1
        raise
    finally:
        # read-only views and diagnostics aren't gate outcomes (a failing `probe run` isn't a refusal)
        if not (args.cmd == "telemetry" and args.action == "status") and \
                not (args.cmd == "probe" and args.action in ("list", "run")):
            target = {"set-status": "status", "check": "stage", "verdict": "result",
                      "telemetry": "action", "probe": "action"}.get(args.cmd)
            attrs = {k: v for k, v in TEL.items() if k not in ("task", "action")}
            attrs.update(ok=code == 0, exit=code, ms=int((time.monotonic() - t0) * 1000))
            if code == 0:
                attrs.pop("reason", None)
            human = args.cmd in HUMAN_ONLY or (args.cmd == "probe" and args.action in ("drop", "waive"))
            emit("command", common, TEL.get("task") or slug, command=args.cmd,
                 target=getattr(args, target) if target else None, actor="human" if human else None, **attrs)


def main():
    ap = argparse.ArgumentParser(prog="light-harness", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    task_opt = argparse.ArgumentParser(add_help=False)
    task_opt.add_argument("--task", metavar="NAME", help="act on this task's folder (run from the main checkout)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    _add = sub.add_parser
    sub.add_parser = lambda *a, **k: _add(*a, parents=[task_opt], **k)
    s = sub.add_parser("status", help="show stage, gates and next step"); s.set_defaults(f=cmd_status)
    s = sub.add_parser("check", help="check the contract against a gate")
    s.add_argument("stage", choices=["init", "plan"]); s.set_defaults(f=cmd_check)
    s = sub.add_parser("set-status", help="move to a stage (gates enforced)")
    s.add_argument("status", choices=["Initialize", "Plan", "Build", "Review", "Done", "Rework"])
    s.add_argument("--note"); s.set_defaults(f=cmd_set_status)
    s = sub.add_parser("approve", help="HUMAN ONLY: approve the plan")
    s.add_argument("--name", required=True); s.set_defaults(f=cmd_approve)
    s = sub.add_parser("unlock-tests", help="HUMAN ONLY: unlock red-gate tests for revision")
    s.add_argument("--name", required=True); s.add_argument("--reason", required=True); s.set_defaults(f=cmd_unlock_tests)
    s = sub.add_parser("amend-config", help="HUMAN ONLY: record a concurrency/timeout change to the approved config")
    s.add_argument("--name", required=True); s.add_argument("--reason", required=True); s.set_defaults(f=cmd_amend_config)
    s = sub.add_parser("redgate", help="run the red gate and lock the tests")
    s.add_argument("--allow-passing", metavar="REASON", default=""); s.set_defaults(f=cmd_redgate)
    s = sub.add_parser("verify", help="green gate + anti-gaming + anti-drift + traceability")
    s.add_argument("--full", action="store_true", help="verify the full configured suite")
    s.add_argument("--test-file", action="append", default=[], help="add a test file to this targeted check")
    s.add_argument("--fresh", action="store_true", help="run the full suite and the probes even if a passing run on "
                                                        "the same code can be reused")
    s.set_defaults(f=cmd_verify)
    s = sub.add_parser("verdict", help="record the review verdict (pass is gated)")
    s.add_argument("result", choices=["pass", "fail"]); s.add_argument("--by", default="reviewer")
    s.add_argument("--fresh", action="store_true",
                   help="run the suite and the probes even if the stored verify pass can be reused")
    s.set_defaults(f=cmd_verdict)
    s = sub.add_parser("accept-follow-up", help="HUMAN ONLY: accept a benign out-of-scope review finding")
    s.add_argument("id", metavar="RV-n")
    s.add_argument("--name", required=True); s.add_argument("--reason", required=True)
    s.set_defaults(f=cmd_accept_follow_up)
    s = sub.add_parser("start-task", help="start a task in its own worktree and branch (run in the main checkout)")
    s.add_argument("name"); s.add_argument("--from", dest="from_ref", metavar="REF",
                                           help="build on a finished task (its name or done/<name>), a branch or a commit")
    s.set_defaults(f=cmd_start_task)
    s = sub.add_parser("finish-task", help="finish a Done task: remove its folder, keep its work on its branch")
    s.add_argument("name", nargs="?")
    s.add_argument("--branch", metavar="NAME", help="rename the task branch, e.g. feature/invoice-dedupe")
    s.set_defaults(f=cmd_finish_task)
    s = sub.add_parser("tasks", help="list tasks in progress and finished")
    s.add_argument("--limit", type=int, default=20); s.set_defaults(f=cmd_tasks)
    s = sub.add_parser("show", help="print a task's contract (in progress or finished)")
    s.add_argument("name", nargs="?"); s.set_defaults(f=cmd_show)
    s = sub.add_parser("log", help="print a task's audit trail")
    s.add_argument("name", nargs="?"); s.set_defaults(f=cmd_log)
    s = sub.add_parser("forget", help="HUMAN ONLY: delete a finished task's contract and audit trail")
    s.add_argument("name"); s.set_defaults(f=cmd_forget)
    s = sub.add_parser("uninstall", help="HUMAN ONLY: remove every trace of Light Harness from this repo "
                                         "(including files 1.x copied into it)")
    s.add_argument("--dry-run", action="store_true", help="only list what would be removed")
    s.add_argument("--force", action="store_true", help="also drop unfinished task folders (their branches are "
                                                       "kept), and finished tasks whose work is on no branch")
    s.set_defaults(f=cmd_uninstall)
    s = sub.add_parser("metrics", help="KPIs for tasks, agents and opted-in engineers")
    s.add_argument("name", nargs="?", help="one task (default: the repo summary and every task)")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.set_defaults(f=cmd_metrics)
    s = sub.add_parser("telemetry", help="telemetry status; engineer opt-in/opt-out (HUMAN ONLY)")
    s.add_argument("action", choices=["status", "opt-in", "opt-out"])
    s.add_argument("--as", dest="nickname", metavar="NICKNAME",
                   help="opt-in: the pseudonym your events carry (any nickname you like)")
    s.add_argument("--repo", action="store_true", help="this repo only (default: all your repos)")
    s.set_defaults(f=cmd_telemetry)
    s = sub.add_parser("baseline", help="write base-commit copies of files (with their local imports) to "
                                        f"{BASE_DIR}/ in the task folder, to run old and new side by side")
    s.add_argument("paths", nargs="+", metavar="PATH", help="files, folders or globs, relative to the task folder")
    s.add_argument("--out", metavar="DIR", help="write the copies to DIR instead, outside the task folder, the "
                                                "main checkout and .git (one per sweeper)")
    s.set_defaults(f=cmd_baseline)
    s = sub.add_parser("probe", help="saved probes: add (a sweep that found a defect), list, run, promote (to a "
                                     "tracked regression test); drop and waive are HUMAN ONLY")
    s.add_argument("action", choices=["add", "list", "run", "promote", "drop", "waive"])
    s.add_argument("target", nargs="?", metavar="SCRIPT_OR_ID",
                   help="add: the probe script; promote, drop, waive: the probe id")
    s.add_argument("--test", metavar="PATH", help="promote: the tracked regression test that keeps the probe")
    s.add_argument("--issue", metavar="RV-n", help="add: the §11.2 issue whose defect class the probe checks")
    s.add_argument("--run", metavar="CMD", help="add: how to run it, e.g. \"deno run {file} {base}\" ({base} is the base copies' folder; default by extension: "
                                                ".py, .sh, .js/.mjs/.cjs)")
    s.add_argument("--name", help="drop, waive: your full name"); s.add_argument("--reason", help="drop, waive: why")
    s.set_defaults(f=cmd_probe)
    s = sub.add_parser("sweep-run", help="run a sweep command under the machine-wide sweep lock (one sweep at a "
                                         "time on this machine): sweep-run -- <command> [args...]")
    s.add_argument("command", nargs=argparse.REMAINDER, help="the command, after --")
    s.set_defaults(f=cmd_sweep_run)
    s = sub.add_parser("version", help="print the harness version")
    s.set_defaults(f=lambda a: print(__version__))
    args = ap.parse_args()
    if args.cmd not in ("version", "sweep-run") and not _toplevel(ROOT):
        die(f"{ROOT} isn't inside a git repository. Light Harness runs tasks in git worktrees; "
            "run `git init` and make a first commit, then retry.")
    if args.task and args.cmd not in ("start-task", "finish-task", "tasks", "show", "log", "forget", "uninstall",
                                      "metrics", "telemetry"):
        wt = task_worktree(slugify(args.task))
        if not wt:
            die(f"no task {args.task!r} in progress (see `light-harness tasks`)")
        set_root(wt)
    try:
        if args.cmd in TRACKED:
            run_tracked(args)
        else:
            args.f(args)
    except SuiteTimeout as e:  # the run's tree was killed and its lock, slot and folder released
        die(f"suite timed out after {e.seconds} s", 124)


if __name__ == "__main__":
    main()
