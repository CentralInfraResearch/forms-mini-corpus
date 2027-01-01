#!/usr/bin/env python3
"""Print the verdict counts of a finalized queue run and fail on a surviving (or uncovered) mutant."""
import collections
import json
import sys

lang, path = sys.argv[1], sys.argv[2]
report_only = "--report-only" in sys.argv[3:]
with open(path, encoding="utf-8") as fh:
    doc = json.load(fh)
count = collections.Counter()
for m in doc["mutants"]:
    count["uncovered" if m.get("uncovered") else str(m.get("status") or m.get("outcome")).lower()] += 1
print(f"{lang}: {len(doc['mutants'])} mutants {dict(count)}; tasks {doc['tasks']}")
print("mutants per worker:", dict(collections.Counter(m.get("worker") for m in doc["mutants"])))
bad = count["survived"] + count["lived"] + count["uncovered"]
sys.exit(f"{bad} mutant(s) survived or are uncovered" if bad and not report_only else 0)
