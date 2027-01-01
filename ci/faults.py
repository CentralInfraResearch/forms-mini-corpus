"""Negative tests of the pipeline: a fault put into a copy of the tree must turn the right stack false.

Each case names the stacks to run, the verdict expected of each and a text the failure must show, so that a broken toolchain does not
pass for a caught fault. A case is one item of the `faults` stack.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

from faults_cases import CASES, NIGHTLY_CASES

CI = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.environ.get("SUBJECT") or os.path.dirname(CI))   # the tree the faults are put into
def apply(tree, edits):
    """Put the edits into `tree`; an anchor that is gone is an error, never a fault silently not injected."""
    for path, old, new in edits:
        with open(os.path.join(tree, path), encoding="utf-8") as f:
            text = f.read()
        if old not in text:
            raise RuntimeError("%s: anchor not found: %r" % (path, old))
        with open(os.path.join(tree, path), "w", encoding="utf-8") as f:
            f.write(text.replace(old, new, 1))


class Copy:
    """A worktree of HEAD with one fault committed, and the pipeline run inside it."""

    def __init__(self, tmp, edits, mode="full"):
        self.tmp, self.tree = tmp, os.path.join(tmp, "tree")
        self.env = {k: v for k, v in os.environ.items() if k not in ("CARGO_TARGET_DIR", "GITHUB_OUTPUT", "QUEUE_TOKEN", "SUBJECT")}
        self.git("worktree", "add", "-q", "--detach", self.tree, "HEAD", cwd=ROOT)
        apply(self.tree, edits)
        self.git("-c", "user.name=fault", "-c", "user.email=fault@invalid", "-c", "core.hooksPath=/dev/null",
                 "-c", "commit.gpgsign=false", "commit", "-qam", "injected fault", "--allow-empty")
        self.stacks, self.results, self.remote = (os.path.join(tmp, n) for n in ("stacks", "results", "queue.git"))
        self.git("init", "-q", "--bare", self.remote)
        plan = self.pipeline("plan", "--mode", mode, "--out", self.stacks)
        if plan.returncode:
            raise RuntimeError("plan failed: " + plan.stderr[-1500:])

    def git(self, *args, cwd=None):
        """git in the copy; a failure raises."""
        subprocess.run(["git", *args], cwd=cwd or self.tree, check=True, capture_output=True, text=True)

    def pipeline(self, *args):
        """The copy's own pipeline.py."""
        return subprocess.run([sys.executable, os.path.join(self.tree, "ci", "pipeline.py"), *args], cwd=self.tree, env=self.env,
                              capture_output=True, text=True)

    def header(self, stack):
        """The closed stack `stack`."""
        with open(os.path.join(self.stacks, stack + ".json"), encoding="utf-8") as f:
            return json.load(f)

    def run_stack(self, stack):
        """(ok, why, output): every runner of a stack, then the evaluator's verdict."""
        doc, output = self.header(stack), ""
        for r in range(doc["header"]["runners"]):
            p = self.pipeline("run", "--stacks", self.stacks, "--stack", stack, "--runner", str(r), "--remote", self.remote,
                              "--namespace", "pq/fault", "--out", self.results)
            output += p.stdout + p.stderr
        results = []
        for r in range(doc["header"]["runners"]):
            path = os.path.join(self.results, "%s-%d.json" % (stack, r))
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    results += json.load(f)["results"]
        sys.path.insert(0, CI)
        import pipeline

        ok, why = pipeline.verdict(doc, results)
        return ok, why, output

    def close(self):
        """Remove the worktree."""
        subprocess.run(["git", "worktree", "remove", "--force", self.tree], cwd=ROOT, capture_output=True)


def tampering(copy):
    """[what went undetected] when results, the bundle and a stack are altered."""
    ok, why, output = copy.run_stack("unit-go")
    if not ok:
        return ["the clean unit-go stack is not true: %s %s" % (why, output[-500:])]
    missed = []
    empty, out = os.path.join(copy.tmp, "empty"), os.path.join(copy.tmp, "root")
    os.makedirs(empty)
    p = copy.pipeline("root", "--stacks", copy.stacks, "--results", empty, "--out", out)
    row = "| unit-go | %d | false" % copy.header("unit-go")["header"]["item_count"]
    if p.returncode == 0 or row not in p.stdout:
        missed.append("missing results")
    bundle = os.path.join(out, "bundle.json")
    with open(bundle, encoding="utf-8") as f:
        text = f.read()
    with open(bundle, "w", encoding="utf-8") as f:
        f.write(text.replace('"failure"', '"success"', 1))
    if '"failure"' not in text or subprocess.run([os.environ["CIDAG"], "verify", bundle], capture_output=True).returncode == 0:
        missed.append("altered bundle")
    doc = copy.header("unit-go")
    doc["chunks"][0].pop()
    with open(os.path.join(copy.stacks, "unit-go.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f)
    p = copy.pipeline("run", "--stacks", copy.stacks, "--stack", "unit-go", "--runner", "0", "--remote", copy.remote,
                      "--namespace", "pq/tamper", "--out", os.path.join(copy.tmp, "t"))
    if p.returncode == 0 or "does not match its header" not in p.stderr:
        missed.append("altered stack")
    sys.path.insert(0, CI)
    import stacks

    doc["header"].update(item_count=len(sum(doc["chunks"], [])), items_digest=stacks.digest(doc["chunks"]))
    with open(os.path.join(copy.stacks, "unit-go.json"), "w", encoding="utf-8") as f:
        json.dump(doc, f)
    p = copy.pipeline("root", "--stacks", copy.stacks, "--results", empty, "--out", os.path.join(copy.tmp, "thin"))
    if p.returncode == 0 or "unit-go: Test" not in p.stdout:
        missed.append("an item taken out of a stack, header and all")
    return missed


def blind(copy):
    """(ok, detail): with the impl edges left out of the Rust index, a diff must not narrow."""
    copy.env["SCIPDEPS_PLANTED_NO_IMPL"] = "1"
    out = os.path.join(copy.tmp, "narrow")
    p = copy.pipeline("plan", "--mode", "commit", "--base", "HEAD^", "--base-is-final", "--out", out)
    if p.returncode:
        return False, "plan failed: " + p.stderr[-1200:]
    with open(os.path.join(out, "unit-go.json"), encoding="utf-8") as f:
        reason = json.load(f)["header"]["reason"]
    return reason == "the Rust extractor is not qualified", "reason of the plan: %s" % reason


def run_case(name):
    """(ok, detail): ok means every stack of the case answered as expected."""
    edits, expected = CASES[name]
    tmp = tempfile.mkdtemp(prefix="fault-")
    copy = None
    try:
        copy = Copy(tmp, edits, "nightly" if name in NIGHTLY_CASES else "full")
        if name == "blind-extractor":
            return blind(copy)
        if name == "tampering":
            missed = tampering(copy)
            return not missed, "detected: missing results, altered bundle, altered stack, thinned stack" if not missed else "undetected: %s" % missed
        wrong, seen = [], []
        for stack, marker in expected.items():
            ok, why, output = copy.run_stack(stack)
            good = ok if marker is None else (not ok and why.startswith("failed") and marker in output)
            seen.append("%s=%s" % (stack, str(ok).lower()))
            if not good:
                wrong.append("%s: expected %s, got %s %s\n%s" % (stack, marker is None, ok, why, output[-1200:]))
        return not wrong, ", ".join(seen) if not wrong else "\n".join(wrong)
    finally:
        if copy:
            copy.close()
        shutil.rmtree(tmp, ignore_errors=True)
