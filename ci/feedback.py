#!/usr/bin/env python3
"""Advisory feedback on one change: lint, coverage of the changed lines, the affected stacks, one report. It gates nothing and is no
evidence. `local` does the same on the working tree before a commit; `setup` fetches and builds what it needs.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.dont_write_bytecode = True
import pipeline  # noqa: E402
import stacks  # noqa: E402

ROOT, HERE = pipeline.ROOT, pipeline.HERE
CACHE = os.path.join(os.path.expanduser("~"), ".cache", "forms-mini-ci")
LINTS = (("gofmt", ".", ["gofmt", "-l", "go", "ci"]), ("go vet", ".", ["go", "vet", "./go/...", "./ci/..."]),
         ("rustfmt", "rust", ["cargo", "fmt", "--check"]),
         ("clippy", "rust", ["cargo", "clippy", "--locked", "--all-targets", "--", "-D", "warnings"]))


def command(cmd, cwd=ROOT, env=None):
    """(returncode or None when the tool is not there, output)."""
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, text=True)
    except FileNotFoundError:
        return None, "not installed: " + cmd[0]
    out = p.stdout + p.stderr
    if p.returncode and re.search(r"no such (sub)?command|is not installed", out):
        return None, out.strip().splitlines()[0]
    return p.returncode, out


def lint():
    """[(name, "ok" | "FAIL" | "not run", output)]."""
    rows = []
    for name, where, cmd in LINTS:
        code, out = command(cmd, os.path.join(ROOT, where))
        bad = code not in (0, None) or (name == "gofmt" and code == 0 and out.strip())
        rows.append((name, "not run" if code is None else "FAIL" if bad else "ok", out.strip()[-1500:]))
    return rows


def changed_lines(diff):
    """{file: new line numbers} of a `git diff -U0`."""
    files, name = {}, None
    for line in diff.splitlines():
        if line.startswith("+++ "):
            name = line[6:] if line.startswith("+++ b/") else None
        elif name and line.startswith("@@"):
            start, _, count = line.split("+")[1].split(" ")[0].partition(",")
            lines = set(range(int(start), int(start) + int(count or 1)))
            if lines:
                files.setdefault(name, set()).update(lines)
    return files


def go_coverage(profile, module="formsmini/"):
    """{file: {line: covered}} of a Go cover profile (statement blocks)."""
    files = {}
    for line in profile.splitlines()[1:]:
        name, rest = line.split(":", 1)
        span, _, count = rest.split(" ")
        first, last = (int(x.split(".")[0]) for x in span.split(","))
        seen = files.setdefault(name.removeprefix(module), {})
        for n in range(first, last + 1):
            seen[n] = seen.get(n, False) or int(count) > 0
    return files


def lcov_coverage(text, root):
    """{file: {line: covered}} of an lcov report."""
    files, name = {}, None
    for line in text.splitlines():
        if line.startswith("SF:"):
            name = os.path.relpath(line[3:], root)
        elif line.startswith("DA:"):
            n, count = line[3:].split(",")[:2]
            files.setdefault(name, {})[int(n)] = int(count) > 0
    return files


def coverage(base):
    """[(language, percent or None, {file: uncovered changed lines}, note)]."""
    changed = changed_lines(pipeline.run("git", "diff", "-U0", "--no-renames", base, "--", cwd=ROOT)) if base else {}
    rows = []
    with tempfile.TemporaryDirectory() as d:
        out = os.path.join(d, "report")
        for lang, cmd, where, parse in (
                ("go", ["go", "test", "-count=1", "-coverprofile=" + out, "./go"], ".", go_coverage),
                ("rust", ["cargo", "llvm-cov", "--locked", "--lcov", "--output-path", out], "rust",
                 lambda t: lcov_coverage(t, os.path.realpath(ROOT)))):
            code, output = command(cmd, os.path.join(ROOT, where))
            if code != 0:
                rows.append((lang, None, {}, "not run: " + output.strip().splitlines()[0] if code is None else "the tests fail"))
                continue
            with open(out, encoding="utf-8") as f:
                files = parse(f.read())
            lines = [c for seen in files.values() for c in seen.values()]
            missed = {f: sorted(n for n in changed.get(f, ()) if seen.get(n) is False) for f, seen in files.items()}
            rows.append((lang, 100 * sum(lines) / len(lines) if lines else None, {f: m for f, m in missed.items() if m}, ""))
            os.remove(out)
    return rows


def blocks(name, bad, limit=10):
    """One block per distinct failure of a stack: the same reason under many items is said once."""
    same = {}
    for r in bad:
        same.setdefault(r["detail"].strip()[-800:], []).append(r["id"])
    return ["**%s** `%s`%s\n```\n%s\n```" % (name, ids[0], " and %d more" % (len(ids) - 1) if len(ids) > 1 else "", detail)
            for detail, ids in list(same.items())[:limit]]


def report(stack_dir, results_dir, skipped=()):
    """(ok, markdown) of one run: what failed, where, and what the gate of a pull request would refuse."""
    docs = {}
    for name in stacks.STACKS:
        with open(os.path.join(stack_dir, name + ".json"), encoding="utf-8") as f:
            docs[name] = json.load(f)
    by_stack = pipeline.read_results(results_dir, {n: d["header"]["runners"] for n, d in docs.items()})
    first = docs[stacks.STACKS[0]]["header"]
    text = ["### Commit feedback (advisory)", "", "base `%s`, %s" % (first["base"][:12] or "-", first["reason"] or "diff"), "",
            "| stack | items | result |", "|---|---|---|"]
    failed = []
    for name, doc in docs.items():
        ok, why = pipeline.verdict(doc, by_stack.get(name, []))
        count = doc["header"]["item_count"]
        state = "not run" if name in skipped else "nothing affected" if not count else "ok" if ok else "FAIL"
        text.append("| %s | %d | %s |" % (name, count, state))
        if state == "FAIL":
            bad = [r for r in by_stack.get(name, []) if not r["ok"]]
            failed.append((name, blocks(name, bad) or ["**%s**: %s" % (name, why)]))
    for _, blocks in failed:
        text += [""] + blocks
    return [n for n, _ in failed], "\n".join(text)


def summary(text):
    """To the terminal and, in CI, to the job summary."""
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(text + "\n")


def conclude(a):
    """The one report of a commit run; exit 1 when something failed, so the commit shows red. Nothing requires this run."""
    failed, text = report(a.stacks, a.results, a.skip)
    with open(os.path.join(a.stacks, "unit-go.json"), encoding="utf-8") as f:
        base = json.load(f)["header"]["base"]
    rows = lint()
    text += "\n\n| lint | result |\n|---|---|\n" + "\n".join("| %s | %s |" % (n, s) for n, s, _ in rows)
    text += "".join("\n\n**%s**\n```\n%s\n```" % (n, o) for n, s, o in rows if s == "FAIL")
    text += "\n\n| coverage | lines | changed lines not covered |\n|---|---|---|"
    for lang, percent, missed, note in coverage(base):
        text += "\n| %s | %s | %s |" % (lang, note or "%.1f%%" % percent,
                                        "; ".join("%s: %s" % (f, ", ".join(map(str, m))) for f, m in missed.items()) or "-")
    failed += [n for n, s, _ in rows if s == "FAIL"]
    summary(text + "\n\n" + ("**Fails here:** " + ", ".join(failed) if failed else "**Everything that ran passed.**"))
    raise SystemExit(1 if failed else 0)


def pins():
    """{component: (repository, commit)} from the components action, the one place of the pins."""
    with open(os.path.join(HERE, ".github", "actions", "components", "action.yml"), encoding="utf-8") as f:
        return {n: (r, c) for n, r, c in re.findall(r"^\s+fetch (\w+) (\S+) ([0-9a-f]{40})$", f.read(), re.M)}


def environment():
    """The variables of the pipeline's tools, as `setup` lays them out; the caller's own values win."""
    env = dict(os.environ)
    bins = os.path.join(CACHE, "bin")
    for name, value in {"FORMS": "forms", "RELAY": "relay", "TYPEDDEPS": "bin/typeddeps", "SCIPDEPS": "bin/scipdeps",
                        "OBJMUTEXEC": "bin/objmutexec", "CIDAG": "bin/cidag"}.items():
        env.setdefault(name, os.path.join(CACHE, value))
    env["PATH"] = env.get("PATH", "") + os.pathsep + bins
    env.pop("SUBJECT", None)
    return env


def setup(_):
    """Fetch the pinned components and build the tools into ~/.cache/forms-mini-ci."""
    bins = os.path.join(CACHE, "bin")
    os.makedirs(bins, exist_ok=True)
    for name, (repo, commit) in pins().items():
        tree = os.path.join(CACHE, name)
        if not os.path.isdir(tree):
            pipeline.run("git", "init", "-q", tree)
        pipeline.run("git", "-C", tree, "fetch", "-q", "--depth", "1", "https://github.com/" + repo, commit)
        pipeline.run("git", "-C", tree, "checkout", "-q", "--detach", commit)
    forms, relay = os.path.join(CACHE, "forms", "tools", "proof-plan", "extractor"), os.path.join(CACHE, "relay")
    for name, where, target in (("typeddeps", os.path.join(forms, "typeddeps"), "."), ("scipdeps", os.path.join(forms, "scipdeps"), "."),
                                ("objmutexec", os.path.join(relay, "tools", "objmutexec"), "."), ("cidag", relay, "./tools/cidag")):
        pipeline.run("go", "build", "-o", os.path.join(bins, name), target, cwd=where)
        print("built", name)
    with open(os.path.join(HERE, ".github", "workflows", "pipeline.yml"), encoding="utf-8") as f:
        module = re.search(r"GO_MUTANTS: (\S+)", f.read()).group(1)
    subprocess.run(["go", "install", module], env=dict(os.environ, GOBIN=bins), check=True)
    print("installed go-mutants; also wanted on PATH: rust-analyzer, cargo-mutants (cargo-llvm-cov, cargo-fuzz are optional)")


def missing(env):
    """(why the planner cannot run or None, the stacks whose tool is not there)."""
    has = lambda tool: shutil.which(tool, path=env["PATH"]) is not None
    lacking = [n for n in ("TYPEDDEPS", "SCIPDEPS") if not os.path.exists(env[n])]
    lacking += [t for t in (env.get("RUST_ANALYZER", "rust-analyzer"), "go") if not has(t)]
    if lacking:
        return "missing: %s (run `python3 ci/feedback.py setup`)" % ", ".join(lacking), []
    skip = ["faults"]
    if not (has("go-mutants") and os.path.exists(env["OBJMUTEXEC"])):
        skip.append("mutation-go")
    if not has("cargo-mutants"):
        skip.append("mutation-rust")
    if command(["cargo", "+" + pipeline.FUZZ_NIGHTLY, "fuzz", "--version"], env=env)[0] != 0:
        skip.append("fuzz-rust")
    return None, skip


def snapshot(directory):
    """A worktree of the working tree as it is, untracked files included, without touching the index or any branch."""
    env = dict(os.environ, GIT_INDEX_FILE=os.path.join(directory, "index"), GIT_AUTHOR_NAME="local", GIT_AUTHOR_EMAIL="local@invalid",
               GIT_COMMITTER_NAME="local", GIT_COMMITTER_EMAIL="local@invalid")
    git = lambda *args: subprocess.run(["git", *args], cwd=HERE, env=env, capture_output=True, text=True, check=True).stdout.strip()
    git("read-tree", "HEAD")
    git("add", "-A")
    commit = git("commit-tree", git("write-tree"), "-p", "HEAD", "-m", "local snapshot")
    tree = os.path.join(directory, "tree")
    git("worktree", "add", "-q", "--detach", tree, commit)
    return tree


def local(a):
    """The commit feedback on the working tree, against where it left main."""
    env = environment()
    why, skip = missing(env)
    if why:
        raise SystemExit(why)
    base = a.base or pipeline.run("git", "merge-base", "HEAD", "origin/main", cwd=HERE).strip()
    with tempfile.TemporaryDirectory() as d:
        tree = snapshot(d)
        try:
            env["SUBJECT"] = tree
            out, results, remote = (os.path.join(d, n) for n in ("stacks", "results", "queue.git"))
            tool = [sys.executable, os.path.join(HERE, "ci", "pipeline.py")]
            subprocess.run([*tool, "plan", "--mode", "commit", "--base", base, "--base-is-final", "--static", "--out", out,
                            "--skip", ",".join(skip)], env=env, check=True)
            for name in stacks.STACKS:
                with open(os.path.join(out, name + ".json"), encoding="utf-8") as f:
                    runners = json.load(f)["header"]["runners"]
                for r in range(runners):
                    subprocess.run([*tool, "run", "--stacks", out, "--stack", name, "--runner", str(r), "--remote", remote,
                                    "--namespace", "pq/local", "--out", results], env=env, check=True)
            os.makedirs(results, exist_ok=True)
            subprocess.run([sys.executable, os.path.join(HERE, "ci", "feedback.py"), "conclude", "--stacks", out, "--results", results,
                            "--skip", ",".join(skip)], env=env)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", tree], cwd=HERE, capture_output=True)


def main():
    """CLI: conclude (CI), local, setup."""
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("conclude")
    c.add_argument("--stacks", required=True)
    c.add_argument("--results", required=True)
    c.add_argument("--skip", default=[], type=lambda s: s.split(","))
    sub.add_parser("local").add_argument("--base", default="", help="default: where HEAD left origin/main")
    sub.add_parser("setup")
    a = ap.parse_args()
    {"conclude": conclude, "local": local, "setup": setup}[a.cmd](a)


if __name__ == "__main__":
    main()
