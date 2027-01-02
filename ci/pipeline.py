#!/usr/bin/env python3
"""plan -> stacks -> runners -> evaluator -> CI root. See ci/README.md."""
import argparse
import base64
import concurrent.futures as cf
import hashlib
import itertools
import json
import os
import random
import re
import resource
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
import completeness  # noqa: E402
import faults  # noqa: E402
import planner  # noqa: E402
import project  # noqa: E402
import quality  # noqa: E402
import stacks  # noqa: E402
from planner import run  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # the CI that decides
ROOT = os.path.abspath(os.environ.get("SUBJECT") or HERE)            # the tree under test; a pull request gate keeps them apart
DUMPERS = (project.CONF["differential"] or {}).get("dumpers", [])      # harness of the CI, not of the tree under test
CI_PATHS = (".github", "ci")
DATA_PATHS = tuple(project.CONF["data_paths"])
MANIFESTS = tuple(project.CONF["manifests"])
FUZZ_NIGHTLY = "nightly-2026-10-17"


def tree_digest(commit, paths):
    """Digest of the committed content of `paths` at `commit`."""
    return stacks.digest(run("git", "ls-tree", "-r", commit, "--", *paths, cwd=ROOT))


def find_base(candidate, repo, workflows=("pipeline.yml",)):
    """The nearest first-parent ancestor of `candidate` (itself included) with a successful run of one of `workflows`, else None.
    Only pipeline.yml is evidence; a commit run may build on an earlier commit run too.
    """
    for sha in run("git", "rev-list", "--first-parent", "-n", "30", candidate, cwd=ROOT).split():
        for workflow in workflows:
            p = subprocess.run(["gh", "api", "repos/%s/actions/workflows/%s/runs?head_sha=%s&status=success" % (repo, workflow, sha),
                                "--jq", ".total_count"], capture_output=True, text=True)
            if p.returncode == 0 and int(p.stdout.strip() or 0) > 0:
                return sha
    return None


def read_weights(path):
    """The measured weights of earlier runs; none is a normal start."""
    if not path or not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def scope(mode, candidate, final, repo):
    """(head, base, why the run is full or None, changed files). The planner and the evaluator each ask this, the evaluator in a job
    where no code of the tree under test runs.
    """
    head = run("git", "rev-parse", "HEAD", cwd=ROOT).strip()
    base = None
    if mode != "full":
        workflows = ("pipeline.yml", "commit.yml") if mode == "commit" else ("pipeline.yml",)
        base = candidate if final else (find_base(candidate, repo, workflows) if candidate else None)
    reason = "manual full run" if mode == "full" else (None if base else "no ancestor with a successful root")
    if base and tree_digest(base, CI_PATHS) != tree_digest(head, CI_PATHS):
        reason = "the CI itself changed"
    changed_files = set()
    if base and reason is None:
        changed_files = set(run("git", "diff", "--name-only", "--no-renames", base, head, cwd=ROOT).splitlines())
        foreign = planner.outside(changed_files, DATA_PATHS + MANIFESTS)
        if foreign:
            reason = "outside the graph: " + ", ".join(foreign[:3])
    return head, base, reason, changed_files


def changed_environment(base, head):
    """True when the test data or a manifest differs: every object is affected then."""
    return bool(base) and any(tree_digest(base, p) != tree_digest(head, p) for p in (DATA_PATHS, MANIFESTS))


def plan(a):
    """Planner, then every stack preprocessor, always all of them."""
    head, base, reason, changed_files = scope(a.mode, a.base, a.base_is_final, a.repo)
    if reason is None and not a.trust_extractor:   # only a run that would narrow depends on the extractors
        reason = planner.unqualified(os.environ.get("RUST_TOOLCHAIN", "1.99.1"))
    full = reason is not None
    changed_env = changed_environment(base, head)

    head_graph = planner.graph(ROOT)
    stacks.check_ops(head_graph)
    quality.check_reaches(head_graph)
    base_graph = None
    if not full and not changed_env:
        with tempfile.TemporaryDirectory() as d:
            tree = os.path.join(d, "base")
            run("git", "worktree", "add", "-q", "--detach", tree, base, cwd=ROOT)
            try:
                base_graph = planner.graph(tree)
            finally:
                run("git", "worktree", "remove", "--force", tree, cwd=ROOT)
    everything = full or changed_env
    hit = planner.affected(head_graph, base_graph, everything)
    # a commit run fuzzes what the change reaches; the others fuzz everything or nothing
    nightly = a.mode == "nightly"   # the slow checks run whole there, whatever changed
    fuzzed = (hit, everything) if a.mode == "commit" else ((), full or a.fuzz or nightly,
                                                           stacks.NIGHTLY_FUZZ_SECONDS if nightly else stacks.FUZZ_SECONDS,
                                                           stacks.NIGHTLY_FUZZ_SHARDS if nightly else 1)

    os.makedirs(a.out, exist_ok=True)
    meta = {"commit": head, "base": base or "", "mode": "full" if full else a.mode, "reason": reason or "",
            "preprocessor_digest": tree_digest(head, ("ci",)),
            "ci_commit": run("git", "rev-parse", "HEAD", cwd=HERE).strip()}
    builders = {
        "unit-go": lambda: stacks.unit("go", head_graph, hit),
        "unit-rust": lambda: stacks.unit("rust", head_graph, hit),
        "mutation-go": lambda: stacks.mutation("go", stacks.catalogue("go", ROOT), head_graph, hit, changed_files, everything),
        "mutation-rust": lambda: stacks.mutation("rust", stacks.catalogue("rust", ROOT), head_graph, hit, changed_files, everything),
        "differential": lambda: stacks.differential(hit, everything),
        "fuzz-go": lambda: stacks.fuzz("go", *fuzzed),
        "fuzz-rust": lambda: stacks.fuzz("rust", *fuzzed),
        "faults": lambda: stacks.faults((full or nightly) and a.mode != "commit"),   # the pipeline's own tests are the gate's business
        "lint": quality.lint,
        "coverage": quality.coverage,
        "seeded": lambda: quality.seeded(quality.defects(), changed_files, everything or nightly),
        "supply": lambda: quality.supply(changed_files, everything or nightly),
        "mutesting": lambda: quality.mutesting(a.mode),
        "checks": lambda: quality.checks(changed_files, everything or nightly, hit),
    }
    known = read_weights(a.weights)
    with open(os.path.join(a.out, "known-weights.json"), "w", encoding="utf-8") as f:
        json.dump(known, f)
    matrix = {kind: [] for kind in stacks.KINDS}   # one group per test kind in the Actions sidebar
    print("### Plan: %s (%s), %d of %d objects affected, base %s" % (meta["mode"], meta["reason"] or "diff", len(hit), len(head_graph), base or "-"))
    print("\n| stack | items | measured | weight | runners | take |\n|---|---|---|---|---|---|")
    for name in stacks.STACKS:
        items = [] if name in a.skip else builders[name]()
        h = stacks.close(name, items, meta, a.out, known, a.static)
        print("| %s | %d | %d | %s | %d | %s |" % (name, h["item_count"], h["measured_weights"], h["total_weight"], h["runners"], h["take_mode"]))
        kind, _, lang = name.partition("-")
        matrix[kind] += [{"stack": name, "name": (lang or {"faults": "cases", "differential": "go-rust", "seeded": "canonical"}.get(kind, "all")) + (" %d" % (r + 1) if h["runners"] > 1 else ""),
                         "runner": r} for r in range(h["runners"])]
    with open(os.path.join(a.out, "hit.json"), "w", encoding="utf-8") as f:
        json.dump(hit, f)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("".join("%s=%s\n" % (kind, json.dumps(entries)) for kind, entries in matrix.items()))


CLAIM_ATTEMPTS = 8
GROUP_MUTANTS_PER_CPU = 8   # mutants a Go mutation task holds per thread: fewer leave threads idle at its end
RUST_MUTANT_MEMORY = 6 << 30   # address space of the Rust mutation runner and of all it starts


class Claims:
    """Create-only refs on the git remote: of the runners that push one ref, exactly one succeeds."""

    def __init__(self, remote, namespace, token):
        self.remote, self.namespace = remote, namespace
        self.auth = []
        if token:
            basic = base64.b64encode(("x-access-token:" + token).encode()).decode()
            self.auth = ["-c", "http.https://github.com/.extraheader=AUTHORIZATION: basic " + basic]

    def take(self, key):
        """True if this runner got `key`. The pushed blob is unique, so a second push of the ref cannot look successful."""
        ref = "refs/%s/%s" % (self.namespace, key)
        blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], input=uuid.uuid4().hex, capture_output=True, text=True,
                              check=True, cwd=ROOT).stdout.strip()
        for attempt in range(CLAIM_ATTEMPTS):
            p = subprocess.run(["git", *self.auth, "push", "-q", "--force-with-lease=%s:" % ref, self.remote, "%s:%s" % (blob, ref)],
                               capture_output=True, text=True, cwd=ROOT)
            if p.returncode == 0:
                return True
            seen = subprocess.run(["git", *self.auth, "ls-remote", self.remote, ref], capture_output=True, text=True, cwd=ROOT)
            if seen.returncode == 0 and seen.stdout.strip():
                return seen.stdout.split()[0] == blob   # ours when the answer of the push was lost
            time.sleep(min(60, 2 ** attempt) * (0.5 + random.random()))   # the remote refused to serve: wait, runners apart
        raise RuntimeError("claim push failed: " + p.stderr[-500:])


def grouped(parts, least):
    """The claimed items in groups of at least `least` mutants (the last one may be smaller); claiming goes on only as far as needed."""
    group, size = [], 0
    for part in parts:
        for item in part:
            group.append(item)
            size += len(item["mutants"])
        if size >= least:
            yield group
            group, size = [], 0
    if group:
        yield group


def depth(take_mode, slots):
    """How many claimed items a runner holds. Batches are fetched ahead so that no slot idles; single takes are for long items,
    and holding a second one would keep it from an idle runner.
    """
    return slots if take_mode == "single" else 2 * slots


def check(cmd, cwd=ROOT, env=None, want=None):
    """(ok, detail) of a test command; `want` (or one of them) must appear in the output, so that running nothing is not a pass."""
    p = subprocess.run(cmd, cwd=cwd, env=dict(os.environ, **(env or {})), capture_output=True, text=True)
    out = p.stdout + p.stderr
    wanted = (want,) if isinstance(want, str) else want
    ok = p.returncode == 0 and (wanted is None or any(w in out for w in wanted))
    return ok, "" if ok else out[-2000:]


def inputs(op, batch, count):
    """The generated inputs of a differential batch: a function of (op, batch, count) only."""
    r = random.Random("%s/%d" % (op, batch))

    def value(depth):
        k = r.randrange(6 if depth < 3 else 4)
        if k == 0:
            return None
        if k == 1:
            return r.random() < 0.5
        if k == 2:
            return r.choice([0, -1, 2**53, -2**63, 2**63 - 1, r.randrange(-10**6, 10**6)])
        if k == 3:
            return "".join(r.choice('ab"\\<>&\b\t\n\f\r\x00\x1f \x7f/é\u2028\u2029\ue000\U0001f600') for _ in range(r.randrange(8)))
        if k == 4:
            return [value(depth + 1) for _ in range(r.randrange(4))]
        return {str(value(3)): value(depth + 1) for _ in range(r.randrange(4))}

    if op == "canonical":
        return [json.dumps(value(0)) for _ in range(count)]
    return ["".join(r.choice("-+0123456789" * 3 + ".e_ x") for _ in range(r.randrange(20))) for _ in range(count)]


def selection(tests):
    """The cargo-mutants arguments that run the Rust tests with nextest: exactly these ones; every test for an empty list.
    A filter that matches nothing must pass, so that the mutant survives: nextest's own default would count it as caught.
    """
    args = ["--test-tool=nextest", "--", "--no-tests=pass"]
    if not tests:
        return args
    targets = sorted({t["target"] or "" for t in tests})
    args += [a for t in targets for a in (["--test", t] if t else ["--lib"])]
    return [*args, "-E", " | ".join("test(=%s)" % name for name in sorted({t["test"] for t in tests}))]


class Executor:
    """The runner side of one stack kind: prepare once, then run items."""

    def __init__(self, stack, tmp, items):
        self.stack, self.tmp = stack, tmp
        self.cpu = os.cpu_count() or 2
        self.slots = self.cpu if stack in ("unit-go", "differential") else 1
        self.session = None
        self.lock = threading.Lock()
        rust = os.path.join(ROOT, "rust")
        if stack == "unit-rust":
            ok, detail = check(["cargo", "test", "--locked", "--no-run"], cwd=rust)
            if not ok:
                raise RuntimeError(detail)
        if stack == "differential":
            if ROOT != HERE:
                for path in DUMPERS:
                    os.makedirs(os.path.dirname(os.path.join(ROOT, path)), exist_ok=True)
                    shutil.copy(os.path.join(HERE, path), os.path.join(ROOT, path))
            self.go_dump = os.path.join(tmp, "diffdump")
            run("go", "build", "-o", self.go_dump, "./ci/diffdump", cwd=ROOT)
            run("cargo", "build", "--locked", "--release", "--example", "diffdump", cwd=rust)
            target = os.environ.get("CARGO_TARGET_DIR", os.path.join(rust, "target"))
            self.rust_dump = os.path.join(target, "release", "examples", "diffdump")
        if stack == "seeded":
            self.seeded = quality.Seeded(ROOT, tmp)
        if stack == "mutation-go":
            self._go_session(items)
        if stack == "mutation-rust":
            self._rust_session()

    def _go_session(self, items):
        """The Relay executor, given the teams of tests from the DAG instead of its own coverage measurement."""
        cmd = [os.environ["OBJMUTEXEC"], "serve", "--root", ".", "--jobs", str(self.cpu), "--tests", "covering", "--include", project.GO_INCLUDE]
        self.mutated = project.mutation_root(ROOT)   # held for the life of the executor, which reads it for every mutant
        self.session = subprocess.Popen(cmd, cwd=self.mutated.__enter__(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        prepared = self._answer()
        package = {m["id"]: m["package"] for m in prepared["mutants"]}
        everything = sorted({t["test"] for item in items for t in item["tests"]} |
                            set(run("go", "test", "-list", "^Test", project.GO_PACKAGE, cwd=project.go_dir(ROOT)).split("\n")[:-2]))
        tests, covering = [], {}
        for item in items:
            names = [t["test"] for t in item["tests"]] or everything
            for mutant in item["mutants"]:
                for name in names:
                    key = [package[mutant], name]
                    if key not in tests:
                        tests.append(key)
                    covering.setdefault(mutant, []).append(tests.index(key))
        slowest = 0
        for name in sorted(set(package.values())):
            self._send({"control": name})
            control = self._answer()
            if not control["passed"]:
                raise RuntimeError("the tests of %s do not pass unmutated" % name)
            slowest = max(slowest, control["second_ns"])
        timeout_ms = max(10_000, 5 * slowest // 1_000_000)   # go-mutants' rule
        self._send({"shared": {"prepared_digest": prepared["prepared_digest"], "tests": tests, "covering": covering,
                               "timeout_ms": timeout_ms}})
        self._answer()

    def _rust_session(self):
        """The Relay cargo-mutants session in this process, with a test filter appended to its mutant runs."""
        sys.path.insert(0, os.path.join(os.environ["RELAY"], "scripts"))
        import objmutexec_rust as relay

        class Selected(relay.Session):
            selection = selection([])   # the global: every test

            def _run(self, args, what):
                return super()._run(args + self.selection if "-F" in args else args, what)

        os.environ["CIC_FORMS_ROOT"] = ROOT
        # a mutant that moves a reader backwards grows until the machine dies; capped, its allocation fails and it counts as caught
        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        resource.setrlimit(resource.RLIMIT_AS, (RUST_MUTANT_MEMORY, hard))
        self.rust = Selected(os.path.join(ROOT, "rust"))
        self.rust.prepare()
        self.rust.compute()

    def _send(self, obj):
        """Write one request line to the Go executor."""
        self.session.stdin.write(json.dumps(obj) + "\n")
        self.session.stdin.flush()

    def _answer(self):
        """Read one answer line of the Go executor."""
        line = self.session.stdout.readline()
        if not line:
            raise RuntimeError("the mutation executor ended without an answer (do the tests pass unmutated?)")
        return json.loads(line)

    def _mutate_go(self, item):
        """Measure the mutants of one Go item."""
        self._send({"task": item["id"], "mutants": item["mutants"]})
        return self._answer()

    def _mutate_rust(self, item):
        """The selected tests first; a survivor is measured again with every test."""
        self.rust.selection = selection(item["tests"])
        answer = self.rust.measure(item["id"], item["mutants"])
        lived = [v["id"] for v in answer.get("mutants", []) if v["status"] == "LIVED"]
        if lived and item["tests"]:
            self.rust.selection = selection([])
            again = self.rust.measure(item["id"], lived)
            if again.get("error"):
                return again
            wide = {v["id"]: dict(v, widened=True) for v in again["mutants"]}
            answer["mutants"] = [wide.get(v["id"], v) for v in answer["mutants"]]
        return answer

    def __call__(self, item):
        """(ok, detail) of one item."""
        if self.stack == "faults":
            return faults.run_case(item["case"])
        if self.stack == "lint":
            return quality.run_lint(item, ROOT)
        if self.stack == "supply":
            return quality.run_supply(item, ROOT)
        if self.stack == "mutesting":
            return quality.run_mutesting(ROOT, self.tmp)
        if self.stack == "checks":
            return quality.run_check(item, ROOT)
        if self.stack == "coverage":
            return quality.run_coverage(item, ROOT, self.tmp)
        if self.stack == "seeded":
            return self.seeded(item)
        rust = os.path.join(ROOT, "rust")
        if self.stack == "unit-go":
            skips = any(re.search(p, item["test"]) for p in project.MAY_SKIP)
            wanted = tuple("--- %s: %s " % (state, item["test"]) for state in (("PASS", "SKIP") if skips else ("PASS",)))
            return check(["go", "test", "-count=1", "-v", "-run", "^%s$" % item["test"], project.GO_PACKAGE], cwd=project.go_dir(ROOT),
                         want=wanted)
        if self.stack == "unit-rust":
            target = ["--test", item["target"]] if item["target"] else ["--lib"]
            return check(["cargo", "test", "--locked", *target, "--", "--exact", item["test"]], cwd=rust, want="1 passed")
        if self.stack == "differential":
            text = "".join(x + "\n" for x in inputs(item["op"], item["batch"], item["count"]))
            out = [subprocess.run([binary, item["op"]], input=text, capture_output=True, text=True, check=True).stdout.split("\n")[:-1]
                   for binary in (self.go_dump, self.rust_dump)]
            if len(out[0]) != item["count"] or len(out[1]) != item["count"]:
                return False, "answers: go %d, rust %d, inputs %d" % (len(out[0]), len(out[1]), item["count"])
            for line, g, r in zip(text.split("\n"), *out):
                if g != r:
                    return False, "input %r: go %r, rust %r" % (line, g, r)
            return True, ""
        if self.stack == "fuzz-go":
            name = project.CONF["fuzz"]["go"][item["target"]]
            return check(["go", "test", "-run", "^$", "-fuzz", "^%s$" % name, "-fuzztime", "%ds" % item["seconds"], project.GO_PACKAGE],
                         cwd=project.go_dir(ROOT))
        if self.stack == "fuzz-rust":
            return check(["cargo", "+" + FUZZ_NIGHTLY, "fuzz", "run", "--target", "x86_64-unknown-linux-gnu", project.CONF["fuzz"]["rust"][item["target"]], "--", "-max_total_time=%d" % item["seconds"]], cwd=rust)
        with self.lock:
            answer = self._mutate_go(item) if self.stack == "mutation-go" else self._mutate_rust(item)
        return judged(item, answer)

    def many(self, items):
        """The answers of several Go items measured as one task, so that no thread waits for the slowest mutant of a small item."""
        with self.lock:
            answer = self._mutate_go({"id": items[0]["id"], "mutants": [m for i in items for m in i["mutants"]]})
        return [judged(i, answer) for i in items]


def judged(item, answer):
    """(ok, detail, counted) of one mutation item from an executor's answer, which may cover more than this item."""
    if answer.get("error"):
        return False, answer["error"]
    got = {v["id"]: v["status"] for v in answer["mutants"] if v["id"] in item["mutants"]}
    bad = {"%s %s" % (item["where"].get(i, "?"), i[:12]): got.get(i, "MISSING")
           for i in item["mutants"] if got.get(i) not in ("KILLED", "TIMED OUT", "NOT VIABLE")}
    how = "%d mutants, %s selected tests, %d widened" % (
        len(item["mutants"]), len(item["tests"]) or "no", sum(bool(v.get("widened")) for v in answer["mutants"] if v["id"] in got))
    counted = {"total": len(item["mutants"]), "bad": len(bad)}
    said = how if not bad else "%s, not killed: %s" % (how, bad)
    # with a threshold the survivors are judged over the whole stack, by the evaluator
    return (True if project.CONF["mutation"] else not bad), said, counted


def prepare(stack, tmp, items):
    """The executor of a stack. One that cannot be prepared (the tree does not pass unmutated) fails every item with the reason,
    so that the evaluator can say it.
    """
    try:
        return Executor(stack, tmp, items)
    except Exception as exc:
        reason = "prepare failed: %r" % exc

        def failing(item):
            return False, reason

        failing.slots = 1
        return failing


def runner(a):
    """Claim ahead of the work: the local queue is refilled while earlier items still run."""
    with open(os.path.join(a.stacks, a.stack + ".json"), encoding="utf-8") as f:
        doc = json.load(f)
    header, chunks = doc["header"], doc["chunks"]
    if stacks.digest(chunks) != header["items_digest"]:
        raise SystemExit("the stack does not match its header")
    claims = Claims(a.remote, a.namespace, os.environ.pop("QUEUE_TOKEN", None))
    tmp = tempfile.mkdtemp()

    def taken():
        for n, part in enumerate(chunks):
            if header["take_mode"] == "fixed":
                if n % header["runners"] == a.runner:
                    yield part
            elif claims.take("%s/%d" % (a.stack, n)):
                yield part

    def work(items):
        """The results of the items of one submission: one item, or a group the Go mutation executor measures together."""
        start = time.time()
        try:
            answers = execute.many(items) if together else [execute(i) for i in items]
        except Exception as exc:   # a broken item is a failed item, never a missing one
            answers = [(False, repr(exc))] * len(items)
        took, sizes = time.time() - start, [len(i.get("mutants", [0])) for i in items]
        out = []
        for item, (ok, detail, *rest), size in zip(items, answers, sizes):
            seconds = took * size / max(sum(sizes), 1)   # a group's time, shared by the mutants
            print("%s %s %.1fs %s" % ("ok  " if ok else "FAIL", item["id"], seconds, detail), flush=True)
            result = {"id": item["id"], "ok": ok, "seconds": round(seconds, 2), "runner": a.runner, "detail": detail[-2000:]}
            out.append(dict(result, mutants=rest[0]) if rest else result)
        return out

    source, running, results = taken(), set(), []
    # the work is asked for first: a runner that starts after the stack is empty must not spend minutes getting ready for it
    first = next(source, None)
    execute = prepare(a.stack, tmp, [i for part in chunks for i in part]) if first is not None else None
    source, more = itertools.chain([first] if first is not None else [], source), first is not None
    together = a.stack == "mutation-go" and hasattr(execute, "many")   # a failed preparation has no `many`
    if together:
        source = grouped(source, GROUP_MUTANTS_PER_CPU * execute.cpu)
    else:
        source = ([item] for part in source for item in part)
    with cf.ThreadPoolExecutor(execute.slots if execute else 1) as pool:
        while more or running:
            while more and len(running) < depth(header["take_mode"], execute.slots if execute else 1):
                items = next(source, None)
                if items is None:
                    more = False
                else:
                    running.add(pool.submit(work, items))
            if running:
                done, running = cf.wait(running, return_when=cf.FIRST_COMPLETED)
                results += [r for d in done for r in d.result()]
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "%s-%d.json" % (a.stack, a.runner)), "w", encoding="utf-8") as f:
        json.dump({"stack": a.stack, "results": results}, f, indent=1)


def verdict(doc, results):
    """(ok, why): every item of a closed stack succeeded exactly once. An empty stack is true."""
    header = doc["header"]
    if stacks.digest(doc["chunks"]) != header["items_digest"]:
        return False, "the stack does not match its header"
    want = sorted(i["id"] for part in doc["chunks"] for i in part)
    if len(want) != header["item_count"]:
        return False, "item_count differs from the items"
    if sorted(r["id"] for r in results) != want:
        return False, "results %d, items %d: not every item exactly once" % (len(results), len(want))
    failed = [r["id"] for r in results if not r["ok"]]
    if failed:
        return False, "failed: %s" % failed[:5]
    if header.get("stack", "").startswith("mutation-") and project.CONF["mutation"]:
        return score(results, project.CONF["mutation"])
    return True, ""


def score(results, rule):
    """(ok, why) of the mutants of a stack: above `min_score` of them killed; all of them when there are fewer than `all_below`."""
    total = sum(r["mutants"]["total"] for r in results)
    bad = sum(r["mutants"]["bad"] for r in results)
    ok = bad == 0 or (total >= rule["all_below"] and (total - bad) / total > rule["min_score"])
    return ok, "%d of %d mutants killed" % (total - bad, total)


def read_results(directory, runners):
    """{stack: results} of the results files under `directory`, however the artifacts were unpacked. A file that appears twice, that no
    runner of a closed stack would write, or that speaks for another stack than its name is an error: a job cannot add or replace
    the results of another.
    """
    by_stack, seen = {}, set()
    for where, _, files in sorted(os.walk(directory)):
        for name in sorted(files):
            stack, _, number = name.removesuffix(".json").rpartition("-")
            if name in seen or stack not in runners or not number.isdigit() or int(number) >= runners[stack]:
                raise SystemExit("unexpected results file: " + os.path.join(where, name))
            seen.add(name)
            with open(os.path.join(where, name), encoding="utf-8") as f:
                doc = json.load(f)
            if doc["stack"] != stack:
                raise SystemExit("%s speaks for %s" % (name, doc["stack"]))
            by_stack.setdefault(stack, []).extend(doc["results"])
    return by_stack


def definition(commit, name):
    """The static data of a node: what is tested with. Nothing of what was selected or how it ran."""
    lang = name.split("-")[-1]
    tests = {"go": ("go/*_test.go",), "rust": ("rust/tests",)}.get(lang, ("go/*_test.go", "rust/tests"))
    files = run("git", "ls-files", "--", *tests, *DATA_PATHS, *CI_PATHS, "rust/examples", "rust/fuzz", cwd=ROOT).split()
    return tree_digest(commit, files)


def root(a):
    """Evaluator of every stack, then the CI root (Relay pkg/cidag): recomputable from the bundle without running anything."""
    commit = run("git", "rev-parse", "HEAD", cwd=ROOT).strip()
    environment = tree_digest(commit, MANIFESTS)
    docs = {}
    for name in stacks.STACKS:
        with open(os.path.join(a.stacks, name + ".json"), encoding="utf-8") as f:   # no header, no verdict: this fails
            docs[name] = json.load(f)
        if docs[name]["header"]["commit"] != commit:
            raise SystemExit(name + ": the stack was made for another commit")
    by_stack = read_results(a.results, {name: d["header"]["runners"] for name, d in docs.items()})
    ci_commit = run("git", "rev-parse", "HEAD", cwd=HERE).strip()
    head, base, reason, changed_files = scope(a.mode, a.base, a.base_is_final, a.repo)
    changed = planner.changed_lines(run("git", "diff", "-U0", "--no-renames", base, head, cwd=ROOT)) if base and reason is None else {}
    changed.update({f: changed.get(f, set()) for f in changed_files})
    missing = completeness.check(ROOT, run("git", "ls-files", cwd=ROOT).split("\n")[:-1], docs, a.mode, reason is not None,
                                 reason is not None or changed_environment(base, head), changed)
    template = [{"id": "run", "needs": [], "definition_digest": tree_digest(commit, CI_PATHS)}]
    evidence = {"run": {"inputs": {"commit": commit, "ci": ci_commit}, "result": {"status": "success", "digest": stacks.digest(commit)}}}
    known = read_weights(os.path.join(a.stacks, "known-weights.json"))
    good = True
    print("### Evaluator\n\n| node | items | result | why |\n|---|---|---|---|")
    for name in stacks.STACKS:
        doc = docs[name]
        ok, why = verdict(doc, by_stack.get(name, []))
        stacks.learn(known, name, doc["chunks"], by_stack.get(name, []))
        good &= ok
        template.append({"id": name, "needs": [], "definition_digest": definition(commit, name)})
        evidence[name] = {"inputs": {"environment": environment},
                          "result": {"status": "success" if ok else "failure", "digest": stacks.digest(ok)}}
        warned = "; ".join(sorted(r["detail"] for r in by_stack.get(name, []) if r["ok"] and "warning:" in r.get("detail", "")))
        print("| %s | %d | %s | %s |" % (name, doc["header"]["item_count"], str(ok).lower(), why or warned))
    good &= not missing
    template.append({"id": "completeness", "needs": [], "definition_digest": tree_digest(ci_commit, ("ci",)) if ROOT == HERE else stacks.digest(ci_commit)})
    evidence["completeness"] = {"inputs": {"environment": environment},
                                "result": {"status": "failure" if missing else "success", "digest": stacks.digest(not missing)}}
    print("| completeness | %d missing | %s | %s |" % (len(missing), str(not missing).lower(), "; ".join(missing[:8])))
    request = json.dumps({"template": {"workflow": "pipeline", "steps": template}, "evidence": evidence})
    cidag = os.environ["CIDAG"]
    bundle = subprocess.run([cidag, "build"], input=request, capture_output=True, text=True, check=True).stdout
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "bundle.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write(bundle)
    run(cidag, "verify", path)
    if a.weights:   # the next run sorts by these; they are no part of the root
        os.makedirs(os.path.dirname(a.weights) or ".", exist_ok=True)
        with open(a.weights, "w", encoding="utf-8") as f:
            json.dump(known, f, sort_keys=True, indent=1)
    print("\n**CI root:** `%s` (all true: %s)" % (json.loads(bundle)["ci_root"], str(good).lower()))
    if not good:
        raise SystemExit(1)


def main():
    """CLI: plan, run, root."""
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--mode", choices=("full", "commit", "pr", "nightly"), required=True)
    p.add_argument("--base", default="", help="the base candidate of the mode")
    p.add_argument("--base-is-final", action="store_true", help="local runs: use --base without looking up its run")
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    p.add_argument("--fuzz", action="store_true", help="fuzz although the run is not full (pull request into main)")
    p.add_argument("--weights", default="", help="measured weights of earlier runs, if any")
    p.add_argument("--skip", default=[], type=lambda s: s.split(","), help="stacks left empty (a local run without their tool)")
    p.add_argument("--trust-extractor", action="store_true", help="advisory runs: narrow without probing the extractors")
    p.add_argument("--static", action="store_true", help="deal the chunks to the runners: they get no token to claim with")
    p.add_argument("--out", required=True)
    r = sub.add_parser("run")
    r.add_argument("--stacks", required=True)
    r.add_argument("--stack", choices=stacks.STACKS, required=True)
    r.add_argument("--runner", type=int, required=True)
    r.add_argument("--remote", default="origin")
    r.add_argument("--namespace", required=True)
    r.add_argument("--out", required=True)
    e = sub.add_parser("root")
    e.add_argument("--stacks", required=True)
    e.add_argument("--results", required=True)
    e.add_argument("--mode", choices=("full", "pr", "nightly"), default="full", help="default: the strictest check")
    e.add_argument("--base", default="")
    e.add_argument("--base-is-final", action="store_true")
    e.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    e.add_argument("--weights", default="", help="where the measured weights are written")
    e.add_argument("--out", required=True)
    a = ap.parse_args()
    {"plan": plan, "run": runner, "root": root}[a.cmd](a)


if __name__ == "__main__":
    main()
