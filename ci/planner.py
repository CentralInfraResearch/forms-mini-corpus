"""Source DAG and Planner: which objects does a change reach?

Both language preprocessors (typeddeps, scipdeps: cic-primitive-forms) emit one object graph; every object gets the Merkle key of its
dependency closure (forms merkle.py). The Planner compares the keys of the head with the keys of the base. It knows nothing about tests
beyond "an object that is a test": what to do with the objects is the business of the stack preprocessors (stacks.py).
"""
import json
import os
import re
import subprocess
import sys
import tempfile

import project


def run(*cmd, cwd=None):
    """Run a command and return its stdout; a failure raises with the end of stderr."""
    p = subprocess.run(list(cmd), cwd=cwd, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError("%s failed: %s" % (cmd[0], p.stderr[-2000:]))
    return p.stdout


def normalise_ids(nodes):
    """Some rust-analyzer versions put "lib/" before the ids of the library, others do not: one spelling for both."""
    for n in nodes:
        n["id"] = n["id"].removeprefix("lib/")
        n["deps"] = sorted({str(d).removeprefix("lib/") for d in n.get("deps", [])})


def name_edges(nodes, root):
    """Add the edges the Rust index does not see: rust-analyzer records no occurrence inside macro arguments, so a call in assert!(...)
    has no edge. Every crate item whose name appears in the text of an item becomes a dependency of it. This only adds edges: the
    Planner may run more than needed, not less.
    """
    named = {}
    for n in nodes:
        if (n.get("file") or "").startswith("src/"):
            name = re.search(r"([A-Za-z_][A-Za-z0-9_]*)(\(\)\.|#|\.)$", n["id"])
            if name:
                named.setdefault(name.group(1), []).append(n["id"])
    for n in nodes:
        if not n.get("file") or n.get("line") is None:
            continue
        with open(os.path.join(root, n["file"]), encoding="utf-8") as f:
            text = "".join(f.readlines()[n["line"] - 1:n.get("end_line", n["line"])])
        text = re.sub(r"//[^\n]*", "", text)
        words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text))
        seen = {d for w in words & set(named) for d in named[w] if d != n["id"]}
        n["deps"] = sorted(set(n.get("deps", [])) | seen)


def graph(tree):
    """{object id: {lang, file, line, end_line, test, entry, deps, key}} of the checkout `tree`."""
    sys.path.insert(0, os.path.join(os.environ["FORMS"], "tools", "proof-plan"))
    import merkle

    go = json.loads(run(os.environ["TYPEDDEPS"], project.go_dir(tree), project.GO_PATTERN))
    crate = os.path.join(tree, "rust")
    with tempfile.TemporaryDirectory() as d:
        index = os.path.join(d, "index.scip")
        run(os.environ.get("RUST_ANALYZER", "rust-analyzer"), "scip", ".", "--output", index, cwd=crate)
        rust = json.loads(run(os.environ["SCIPDEPS"], index, crate))
    normalise_ids(rust["nodes"])
    name_edges(rust["nodes"], crate)
    out = {}
    for lang, prefix, g in (("go", project.GO_PREFIX, go), ("rust", "rust/", rust)):
        keys = merkle.keys(g)[0]
        for n in g["nodes"]:
            file = prefix + (n.get("file") or "")
            if lang == "rust" and not file.startswith(("rust/src/", "rust/tests/")):
                continue
            out[lang + ":" + n["id"]] = {
                "lang": lang, "file": file, "line": n.get("line"), "end_line": n.get("end_line", n.get("line")),
                "test": bool(n.get("test")), "entry": bool(n.get("entry")), "key": keys[n["id"]], "src": n["src_sha256"],
                "deps": [lang + ":" + str(x) for x in n.get("deps", [])],
            }
    if not any(o["lang"] == "go" for o in out.values()) or not any(o["lang"] == "rust" for o in out.values()):
        raise RuntimeError("a language has no object: the graph is not usable")
    return out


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


def unqualified(toolchain):
    """Why the extractor builds may not narrow a run, or None. The probes of cic-primitive-forms: small sources in which a test's result
    moves while its own text does not; a build whose keys do not move with it has a gap that could hide a change.
    """
    sys.path.insert(0, os.path.join(os.environ["FORMS"], "tools", "proof-plan"))
    import qualify
    import qualify_rust

    try:
        if not qualify.qualify(os.environ["TYPEDDEPS"]):
            return "the Go extractor is not qualified"
        if not qualify_rust.qualify(os.environ["SCIPDEPS"], toolchain):
            return "the Rust extractor is not qualified"
    except (OSError, subprocess.CalledProcessError, RuntimeError) as exc:
        return "the extractor probes did not run: %s" % repr(exc)[:200]
    return None


def outside(files, known=()):
    """The changed files the Planner cannot reason about: neither a source of the graph, nor a document, nor in `known`.
    A fuzz target counts as outside: a diff run would not fuzz it.
    """
    def covered(f):
        if f.startswith("go/") and f.endswith("fuzz_test.go"):
            return False
        if (f.startswith("go/") and f.endswith(".go")) or (f.startswith(("rust/src/", "rust/tests/")) and f.endswith(".rs")):
            return True
        return f.endswith(".md") or f in ("LICENSE", "SOURCE") or any(f == k or f.startswith(k + "/") for k in known)

    return sorted(f for f in files if not covered(f))


def reach(objects, start):
    """Every object reachable from `start` along the dependencies."""
    todo, seen = list(start), set()
    while todo:
        i = todo.pop()
        if i in objects and i not in seen:
            seen.add(i)
            todo.extend(objects[i]["deps"])
    return seen


def affected(head, base, everything=False):
    """The sorted ids of the head objects a change reaches.

    An object is affected when its closure key differs from the base (or it is new). On top of that, when test code was rewritten or a
    test disappeared, what that test reaches or used to reach is affected too: a weakened test must measure again what it used to check.
    A test whose key changed only because of the code under it was not rewritten and widens nothing. Without a base every object is affected.
    """
    if everything or base is None:
        return sorted(head)
    changed = {i for i, o in head.items() if i not in base or base[i]["key"] != o["key"]}
    edited = {i for i, o in head.items() if o["test"] and (i not in base or base[i]["src"] != o["src"])}
    rewritten = [i for i, o in head.items() if o["test"] and edited & reach(head, [i])]
    gone = [i for i, o in base.items() if o["test"] and i not in head]
    return sorted(changed | {i for i in reach(head, rewritten) | reach(base, rewritten + gone) if i in head})
