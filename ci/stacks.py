"""The stack preprocessors: one per test kind. Each turns the affected objects into weighted items, decides the runner count and the way
of taking, and closes its stack with a header. A stack without a header does not exist; an empty stack has one with item_count 0.
"""
import hashlib
import json
import math
import os
import subprocess
import sys

import project
import quality
from faults import CASES
from planner import reach, run

SCHEMA = "forms-mini/stack/1"
MAX_RUNNERS = project.CONF["max_runners"]
STACK_RUNNERS = project.CONF.get("stack_runners", {})   # a lower ceiling where getting ready costs more than it saves
TARGET_SECONDS = 60
# an object with more mutants is measured in parts: one item must not hold a runner while the others have nothing left
MAX_ITEM_MUTANTS = dict({"go": 40, "rust": 8}, **project.CONF.get("max_item_mutants", {}))
GO_SECONDS_PER_MUTANT, RUST_SECONDS_PER_MUTANT = 0.3, 1.5   # estimates; no measured history yet
FUZZ_SECONDS = project.CONF.get("fuzz_seconds", 30)
NIGHTLY_FUZZ_SECONDS = 600
NIGHTLY_FUZZ_SHARDS = 2   # of one target, each its share of the time, so that more runners shorten the night
DIFF_BATCHES, DIFF_BATCH_SIZE = 8, 500
DIFF_OPS = {op: tuple(v["objects"]) for op, v in (project.CONF["differential"] or {}).get("ops", {}).items()}
KINDS = ("unit", "mutation", "differential", "fuzz", "faults") + quality.STACKS
STACKS = ("unit-go", "unit-rust", "mutation-go", "mutation-rust", "differential", "fuzz-go", "fuzz-rust", "faults") + quality.STACKS


def digest(value):
    """sha256 of the canonical JSON of `value`."""
    return "sha256:" + hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def chunk(items, runners):
    """(take mode, chunks) of the items, heaviest first.

    single: few items, one per claim. fixed: equal weights, shares dealt round robin, no coordination. batch: each chunk takes
    half of a fair share of what is left, so the heavy items go alone first and the tail cannot be hoarded.
    """
    items = sorted(items, key=lambda i: (-i["weight"], i["id"]))
    if not items:
        return "single", []
    if len(items) <= 2 * runners:
        return "single", [[i] for i in items]
    if items[0]["weight"] <= 1.2 * items[-1]["weight"]:
        return "fixed", [items[k::runners] for k in range(runners)]
    chunks, rest = [], list(items)
    left = sum(i["weight"] for i in rest)
    while rest:
        target, part, weight = left / (2 * runners), [], 0
        while rest and (not part or weight + rest[0]["weight"] <= target):
            weight += rest[0]["weight"]
            part.append(rest.pop(0))
        left -= weight
        chunks.append(part)
    return "batch", chunks


def per_unit(item):
    """What a measured time is divided by: the mutants of a mutation item, whose number changes with the object; else the item."""
    return len(item["mutants"]) if "mutants" in item else 1


def weigh(name, items, known):
    """Replace the estimate of every item measured before by its measured seconds; returns how many were."""
    measured = 0
    for item in items:
        seconds = known.get(name, {}).get(item["id"])
        if seconds is not None:
            item["weight"] = round(max(0.01, seconds * per_unit(item)), 3)
            measured += 1
    return measured


def learn(known, name, chunks, results):
    """`known` updated with the times of the successful items of one stack."""
    items = {i["id"]: i for part in chunks for i in part}
    for r in results:
        if r["ok"] and r["id"] in items:
            known.setdefault(name, {})[r["id"]] = round(r["seconds"] / per_unit(items[r["id"]]), 4)
    return known


def close(name, items, meta, outdir, known=None, static=False):
    """Write the stack with its header, once and in one step."""
    measured = weigh(name, items, known or {})
    total = sum(i["weight"] for i in items)
    runners = min(STACK_RUNNERS.get(name, MAX_RUNNERS), len(items), max(1, math.ceil(total / TARGET_SECONDS))) if items else 0
    mode, chunks = chunk(items, runners)
    if static and chunks:
        mode = "fixed"   # the chunks are dealt round robin, heaviest first
    header = dict(meta, schema=SCHEMA, stack=name, item_count=len(items), measured_weights=measured, items_digest=digest(chunks), total_weight=round(total, 1),
                  runners=runners, take_mode=mode)
    path = os.path.join(outdir, name + ".json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"header": header, "chunks": chunks}, f, sort_keys=True, indent=1)
    os.link(path + ".tmp", path)   # refuses to replace a closed stack
    os.remove(path + ".tmp")
    return header


def unit(lang, objects, hit):
    """One item per affected test function."""
    items = []
    for i in hit:
        o = objects[i]
        if o["lang"] != lang or not (o["test"] and o["entry"]):
            continue
        if lang == "go":
            name = i.rsplit(".", 1)[-1]
            if name.startswith("Test"):
                items.append({"id": i, "weight": 1, "test": name})
        else:
            path = i.removeprefix("rust:").removesuffix("().")
            if path.startswith("tests/"):   # an integration test: its file is a crate of its own
                target, path = path.removeprefix("tests/").split("::", 1)
                path = path.removeprefix("test/%s/" % target)
            else:                           # a unit test of the library
                target = None
            items.append({"id": i, "weight": 1, "target": target, "test": path.replace("/", "::")})
    return items


def catalogue(lang, tree):
    """[(mutant id, file, line)] of every mutant of a language, with the ids its executor knows."""
    if lang == "go":
        with project.mutation_root(tree) as where:
            doc = json.loads(run("go-mutants", "list", "--json", "--profile", "all", "--include", project.GO_INCLUDE, cwd=where))
        rows = doc if isinstance(doc, list) else doc["mutants"]
        return [(m["id"], project.MUTANT_PREFIX + m["path"], m["line"]) for m in rows]
    sys.path.insert(0, os.path.join(os.environ["RELAY"], "scripts"))
    import object_queue_rust as oqr

    rows = json.loads(run("cargo", "mutants", "--workspace", "--list", "--json", cwd=os.path.join(tree, "rust")))
    return [(oqr.mutant_id(m), "rust/" + m["file"], m["span"]["start"]["line"]) for m in rows]


def mutation(lang, mutants, objects, hit, changed_files, everything):
    """One item per affected object that has mutants: the innermost object that holds the mutant's line. A mutant in no object runs
    when its file changed, and always when every object is affected."""
    seconds = GO_SECONDS_PER_MUTANT if lang == "go" else RUST_SECONDS_PER_MUTANT
    groups, hit = {}, set(hit)
    for ident, file, line in mutants:
        holders = [(o["end_line"] - o["line"], i) for i, o in objects.items()
                   if o["file"] == file and o["line"] is not None and o["line"] <= line <= o["end_line"] and not o["test"]]
        owner = min(holders)[1] if holders else "file:" + file
        if everything or owner in hit or (not holders and file in changed_files):
            groups.setdefault(owner, []).append(ident)
    where = {ident: "%s:%d" % (file, line) for ident, file, line in mutants}
    items = []
    for k, v in groups.items():
        tests = reaching(lang, objects, k)
        items += [{"id": ident, "weight": len(part) * seconds, "mutants": part, "tests": tests, "where": {m: where[m] for m in part}}
                  for ident, part in parts(k, sorted(v), MAX_ITEM_MUTANTS[lang])]
    return items


def parts(ident, mutants, most):
    """[(item id, its mutants)]: the mutants of an object in as few parts of at most `most` as hold them, of even size."""
    n = math.ceil(len(mutants) / most)
    if n <= 1:
        return [(ident, mutants)]
    return [("%s [%d/%d]" % (ident, k + 1, n), mutants[k::n]) for k in range(n)]


def reaching(lang, objects, ident):
    """The tests the DAG says reach an object: what its mutants are measured with. Empty means the DAG knows none (or the mutants are
    in no object): then every test runs."""
    return [{k: v for k, v in t.items() if k in ("target", "test")}
            for t in unit(lang, objects, objects) if ident in reach(objects, [t["id"]])]


def differential(hit, everything):
    """Input batches of every operation whose Go or Rust side is affected."""
    hit = set(hit)
    return [{"id": "%s/%d" % (op, b), "weight": 2, "op": op, "batch": b, "count": DIFF_BATCH_SIZE}
            for op, sides in sorted(DIFF_OPS.items()) if everything or hit & set(sides) for b in range(DIFF_BATCHES)]


def fuzz(lang, hit, everything, seconds=FUZZ_SECONDS, shards=1):
    """The fuzz targets of a language whose entry object is affected; all of them when everything is. A target whose entry objects are
    not configured runs whenever anything of its language is affected.
    """
    hit = set(hit)
    any_of_lang = any(h.startswith(lang + ":") for h in hit)

    def reached(target):
        sides = [s for s in DIFF_OPS.get(target, ()) if s.startswith(lang + ":")]
        return bool(hit & set(sides)) if sides else any_of_lang

    return [{"id": lang + ":" + t + ("/%d" % n if shards > 1 else ""), "weight": seconds // shards, "target": t, "seconds": seconds // shards}
            for t in sorted(project.CONF["fuzz"][lang]) if everything or reached(t) for n in range(shards)]


def faults(full):
    """The negative tests of the pipeline itself (faults.py): all of them on a full run, none otherwise."""
    return [{"id": name, "weight": 60, "case": name} for name in CASES] if full else []


def check_ops(objects):
    """A renamed entry point or a changed id format must not silently empty a stack."""
    for lang in ("go", "rust"):
        if not unit(lang, objects, objects):
            raise RuntimeError("no %s test in the graph" % lang)
    missing = [s for sides in DIFF_OPS.values() for s in sides if s not in objects]
    if missing:
        raise RuntimeError("differential entry objects are not in the graph: %s" % missing)
