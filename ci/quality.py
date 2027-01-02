"""The quality gates, as stacks beside the tests: lint, coverage, seeded defects, supply chain. The items and how one item is judged.

Reused from cic-primitive-forms at its pinned commit: the seeded defects of the canonical bytes, the branch coverage tools (gobranch,
rustbranch), their adapter and coverage gate. The thresholds and baselines are those of the CI that judges (HERE), never of the tree
under test. Coverage baselines only warn; the gate is the 90 % threshold.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from fractions import Fraction

import project

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STACKS = ("lint", "coverage", "seeded", "supply", "mutesting", "checks")
LINTS = project.CONF["lints"]                  # name: cwd, cmd, and whether any output is a finding
SEEDED_FILES = project.CONF["seeded_files"]    # the files whose Forms defects apply here (null: all); one that no longer does fails
GOBRANCH_TOOLCHAIN = "go1.27.2"
RUSTBRANCH_TOOLCHAIN = "nightly-2026-10-17"
MANIFEST_FILES = project.CONF["manifests"]


def lint():
    """One item per declared linter."""
    return [{"id": "lint:" + name, "weight": 10, "tool": name} for name in LINTS]


def coverage():
    """One item per measured coverage figure of each language."""
    return [{"id": "coverage:" + what, "weight": 20, "what": what} for what in ("line-go", "line-rust", "branch")]


def defects():
    """[(language, name, file, [(old, new)])] of the Forms seeded defects that belong to SEEDED_FILES."""
    sys.path.insert(0, os.path.join(os.environ["FORMS"], "tools"))
    import seeded_defects

    rows = [(d[0], d[1], "%s/%s" % (d[0], d[2]), d[3]) for d in seeded_defects.DEFECTS]
    return [r for r in rows if SEEDED_FILES is None or r[2] in SEEDED_FILES]


def seeded(found, changed_files, everything):
    """The defects of the changed files; all of them when everything is affected."""
    return [{"id": "seeded:%s:%s" % (lang, name), "weight": 3, "lang": lang, "file": path, "edits": edits}
            for lang, name, path, edits in found if everything or path in changed_files]


def supply(changed_files, everything):
    """The dependency checks, when a manifest changed or everything runs."""
    if not everything and not set(MANIFEST_FILES) & set(changed_files):
        return []
    return [{"id": "supply:" + tool, "weight": 10, "tool": tool} for tool in ("govulncheck", "cargo-deny")]


def mutesting(mode):
    """The second mutation engine, on the nightly only: it mutates what the first one does not."""
    return [{"id": "mutesting:go", "weight": 60, "lang": "go"}] if mode == "nightly" and project.CONF.get("second_engine", True) else []


def checks(changed_files, everything, affected=()):
    """The declared commands of the project. All of them when everything runs; else those whose `paths` changed or whose `reaches`
    names an affected object of the DAG. A check that declares neither always runs. The evaluator has no DAG and asks without
    `affected`: what it requires is what the paths say.
    """
    def wanted(c):
        paths, reaches = c.get("paths", []), c.get("reaches", [])
        return (everything or not (paths or reaches) or any(f.startswith(tuple(paths)) for f in changed_files)
                or any(re.search(r, o) for r in reaches for o in affected))

    return [{"id": "check:" + c["id"], "weight": c.get("weight", 30), "run": c["run"], "cwd": c.get("cwd", ".")}
            for c in project.CONF["checks"] if wanted(c)]


def check_reaches(objects):
    """A `reaches` that names no object would leave its check out of every narrowed run."""
    gone = ["%s: %s" % (c["id"], r) for c in project.CONF["checks"] for r in c.get("reaches", []) if not any(re.search(r, o) for o in objects)]
    if gone:
        raise RuntimeError("checks reach objects that are not in the graph: %s" % gone)


def run_check(item, root):
    """Run one declared command in the tree under test."""
    pinned, there = os.path.join(HERE, "upstream"), os.path.join(root, "upstream")
    if os.path.isdir(pinned) and not os.path.exists(there):   # a gate: the checkouts of the CI, seen from the tree under test
        os.symlink(pinned, there)
    code, out = command(["bash", "-eo", "pipefail", "-c", item["run"]], os.path.join(root, item["cwd"]))
    return code == 0, "" if code == 0 else out[-2000:]


def command(cmd, cwd, env=None):
    """(returncode, output); a missing tool is a failure, never a pass."""
    try:
        p = subprocess.run(cmd, cwd=cwd, env=dict(os.environ, **(env or {})), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    except FileNotFoundError:
        return 127, "not installed: " + cmd[0]
    return p.returncode, p.stdout


def run_lint(item, root):
    """Run one linter; any output is a finding where it says so."""
    lint = LINTS[item["tool"]]
    code, out = command(lint["cmd"], os.path.join(root, lint["cwd"]))
    ok = code == 0 and not (lint.get("silent") and out.strip())
    return ok, "" if ok else out[-2000:]


def run_supply(item, root):
    """Run one supply-chain scanner."""
    cmd = (["govulncheck", "./..."] if item["tool"] == "govulncheck" else
           ["cargo", "deny", "--manifest-path", "rust/Cargo.toml", "--config", os.path.join(HERE, "ci", "deny.toml"), "check",
            "advisories", "bans", "sources"])
    code, out = command(cmd, project.go_dir(root) if item["tool"] == "govulncheck" else root)
    return code == 0, "" if code == 0 else out[-2000:]


def judge(name, covered, total, baseline):
    """(ok, what to say): the gate is strictly above 90 %. Falling below the recorded share is a warning, never a failure."""
    got = "%s %d/%d" % (name, covered, total)
    if total <= 0 or covered * 10 <= total * 9:
        return False, "coverage below 90 %%: %s" % got
    if name not in baseline:
        return True, "warning: %s has no recorded baseline" % got
    if Fraction(covered, total) < Fraction(baseline[name]):
        return True, "warning: %s is below the recorded %s" % (got, baseline[name])
    return True, got


def go_statements(profile):
    """(covered, total) statements of a Go cover profile."""
    rows = [line.split(" ")[-2:] for line in profile.splitlines()[1:]]
    return sum(int(n) for n, count in rows if int(count)), sum(int(n) for n, _ in rows)


def baseline():
    """The recorded coverage figures of the repository."""
    with open(os.path.join(HERE, "ci", "coverage-baseline.json"), encoding="utf-8") as f:
        return json.load(f)


def run_coverage(item, root, tmp):
    """Measure one coverage figure and judge it."""
    what, out = item["what"], os.path.join(tmp, item["what"] + ".out")
    if what == "line-go":
        code, output = command(["go", "test", "-count=1", "-coverprofile=" + out, project.GO_PACKAGE], project.go_dir(root))
        if code:
            return False, output[-2000:]
        with open(out, encoding="utf-8") as f:
            return judge(what, *go_statements(f.read()), baseline())
    if what == "line-rust":
        code, output = command(["cargo", "llvm-cov", "--locked", "--json", "--summary-only", "--output-path", out], os.path.join(root, "rust"))
        if code:
            return False, output[-2000:]
        with open(out, encoding="utf-8") as f:
            lines = json.load(f)["data"][0]["totals"]["lines"]
        return judge(what, lines["covered"], lines["count"], baseline())
    return branch_coverage(root, tmp)


def branch_coverage(root, tmp):
    """The branch coverage of both languages with the Forms tools and gate, then the baseline."""
    forms = os.environ["FORMS"]
    commit = command(["git", "rev-parse", "HEAD"], root)[1].strip()
    scope, tools = (os.path.join(forms, "coverage", n) for n in ("scope.yaml", "tools.yaml"))
    runs = {"go": ([os.environ.get("GOBRANCH", "gobranch"), "run", "-C", "."], "go", {"GOTOOLCHAIN": GOBRANCH_TOOLCHAIN}, "-o"),
            "rust": ([os.environ.get("RUSTBRANCH", "rustbranch"), "run", "--dir", "rust"], ".",
                     {"RUSTUP_TOOLCHAIN": RUSTBRANCH_TOOLCHAIN, "CARGO_TARGET_DIR": os.path.join(tmp, "branch"),
                      "CIC_FORMS_ROOT": root}, "--out")}   # the crate is copied alone: testdata through CIC_FORMS_ROOT
    reports = {}
    for lang, (cmd, where, env, flag) in runs.items():
        raw, reports[lang] = (os.path.join(tmp, "%s-%s.json" % (lang, n)) for n in ("run", "report"))
        for step, cwd, extra in (
                ([*cmd, flag, raw], os.path.join(root, where), env),
                ([sys.executable, os.path.join(forms, "tools", "branchcov", "adapter.py"), lang, "--run", raw, "--root", root,
                  "--module-dir", lang, "--scope", scope, "--commit", commit, "--out", reports[lang]], root, None)):
            code, output = command(step, cwd, extra)
            if code:
                return False, "%s branch measurement: %s" % (lang, output[-1500:])
    code, output = command([sys.executable, os.path.join(forms, "tools", "coverage_gate.py"), "check", "--root", root, "--scope", scope,
                            "--tools", tools, "--commit", commit, "--report", "rust=" + reports["rust"], "--report", "go=" + reports["go"]], root)
    if code:
        return False, "coverage gate: " + output[-1500:]
    verdicts = []
    for lang, path in reports.items():
        with open(path, encoding="utf-8") as f:
            totals = json.load(f)["totals"]
        verdicts.append(judge("branch-" + lang, totals["covered"], totals["total"], baseline()))
    return all(ok for ok, _ in verdicts), "; ".join(why for _, why in verdicts)


def changed(diff):
    """(removed, added) line of a one-line mutant, stripped."""
    rows = diff.split("\n")
    return tuple(" ".join(r[1:].strip() for r in rows if r.startswith(sign) and not r.startswith(sign * 3)) for sign in "-+")


def survivors(report, reviewed):
    """(ok, detail) of a go-mutesting report: no mutant escapes, except the reviewed equivalent ones; no error and no empty run."""
    stats = report["stats"]
    if not stats["totalMutantsCount"] or stats["errorCount"]:
        return False, "go-mutesting measured %d mutants with %d errors" % (stats["totalMutantsCount"], stats["errorCount"])
    known = {(e["file"], e["original"], e["mutated"]) for e in reviewed}
    left = []
    for mutant in report["escaped"] or []:
        key = (os.path.basename(mutant["mutator"]["originalFilePath"]), *changed(mutant["diff"]))
        if key not in known:
            left.append("%s: %s -> %s" % key)
    if left:
        return False, "%d mutants survived: %s" % (len(left), "; ".join(left))[:2000]
    return True, ""


def run_mutesting(root, tmp):
    """go-mutesting rewrites the sources in place, so it runs in a copy."""
    tree = os.path.join(tmp, "mutesting")
    shutil.copytree(root, tree, ignore=shutil.ignore_patterns(".git", "target"))
    code, out = command(["go", "test", "-count=1", project.GO_PACKAGE], project.go_dir(tree))
    if code:
        return False, "the tests do not pass without a mutant: " + out[-1500:]
    where = os.path.join(tree, "go")
    code, out = command(["go-mutesting", "."], where, {"GOTOOLCHAIN": GOBRANCH_TOOLCHAIN})
    report = os.path.join(where, "report.json")
    if code or not os.path.exists(report):
        return False, "go-mutesting failed (%d): %s" % (code, out[-1500:])
    with open(report, encoding="utf-8") as f:
        data = json.load(f)
    with open(os.path.join(HERE, "ci", "equivalent-mutants.json"), encoding="utf-8") as f:
        return survivors(data, json.load(f))


class Seeded:
    """A copy of the tree into which one defect at a time is put: the tests must build and fail."""

    def __init__(self, root, tmp):
        self.tree = os.path.join(tmp, "seeded")
        shutil.copytree(root, self.tree, ignore=shutil.ignore_patterns(".git", "target"))
        self.env = {"CARGO_TARGET_DIR": os.path.join(tmp, "seeded-target")}
        self.clean = {}

    def tests(self, lang, build_only=False):
        """Whether the tests of a language pass on a tree."""
        cmd, where = ((["go", "test", "-count=1", *(["-run", "^$"] if build_only else []), project.GO_PACKAGE], project.GO_MODULE) if lang == "go" else
                      (["cargo", "test", "--locked", *(["--no-run"] if build_only else [])], "rust"))
        return command(cmd, os.path.join(self.tree, where), self.env)

    def __call__(self, item):
        lang, path = item["lang"], os.path.join(self.tree, item["file"])
        if lang not in self.clean:
            self.clean[lang] = self.tests(lang)
        if self.clean[lang][0]:
            return False, "the tests do not pass without a defect: " + self.clean[lang][1][-1500:]
        with open(path, encoding="utf-8") as f:
            original = f.read()
        text = original
        for old, new in item["edits"]:
            if text.count(old) != 1:
                return False, "the defect no longer applies to %s" % item["file"]
            text = text.replace(old, new)
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            code, out = self.tests(lang, build_only=True)
            if code:
                return False, "the defect does not build: " + out[-1500:]
            return (True, "") if self.tests(lang)[0] else (False, "the defect survived the tests")
        finally:
            with open(path, "w", encoding="utf-8") as f:
                f.write(original)
