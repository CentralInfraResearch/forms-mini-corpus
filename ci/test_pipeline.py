"""The decisions of the Planner, the stacks and the evaluator, without any toolchain."""
import datetime
import argparse
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import completeness  # noqa: E402
import faults  # noqa: E402
import feedback  # noqa: E402
import pipeline  # noqa: E402
import planner  # noqa: E402
import project  # noqa: E402
import inherit  # noqa: E402
import release  # noqa: E402
import quality  # noqa: E402
import stacks  # noqa: E402


def obj(key, deps=(), test=False, src=None):
    return {"key": key, "deps": list(deps), "test": test, "src": src or key}



def sample_config(case):
    """The tests of the selection rules read a fixed configuration, not the one of the repository they run in."""
    ops = {"canonical": ("go:formsmini/go.CanonicalDigest", "rust:canonical/canonical_digest()."),
           "numeric": ("go:formsmini/go.NumericProfileToken", "rust:numeric_profile/numeric_profile_token().")}
    fuzz = {"go": {"canonical": "FuzzCanonical", "numeric": "FuzzNumericToken"}, "rust": {"canonical": "canonical", "numeric": "numeric"}}
    for patched in (mock.patch.object(stacks, "DIFF_OPS", ops), mock.patch.dict(project.CONF, fuzz=fuzz, second_engine=True)):
        patched.start()
        case.addCleanup(patched.stop)


class Planner(unittest.TestCase):
    base = {"a": obj("1"), "b": obj("2"), "t": obj("3", ["a"], True), "u": obj("4", ["b"], True)}

    def test_no_base_takes_everything(self):
        self.assertEqual(planner.affected(self.base, None), ["a", "b", "t", "u"])

    def test_no_change_takes_nothing(self):
        self.assertEqual(planner.affected(self.base, self.base), [])

    def test_a_changed_test_takes_what_it_reaches(self):
        head = dict(self.base, t=obj("3x", ["a"], True))
        self.assertEqual(planner.affected(head, self.base), ["a", "t"])

    def test_a_rewritten_test_takes_both_its_old_and_new_dependencies(self):
        base = {"a": obj("1"), "b": obj("2"), "c": obj("3"), "d": obj("4"), "t": obj("5", ["a", "b"], True),
                "gone": obj("6"), "u": obj("7", ["d"], True)}
        base["t"]["deps"].append("gone")
        head = dict(base, t=obj("5x", ["a", "c"], True))
        del head["gone"]
        self.assertEqual(planner.affected(head, base), ["a", "b", "c", "t"])

    def test_a_rewritten_test_helper_takes_what_its_test_used_to_reach(self):
        base = {"a": obj("1"), "b": obj("2"), "c": obj("3"), "d": obj("4"),
                "h": obj("5", ["a", "b"], True), "t": obj("6", ["h", "c"], True), "u": obj("7", ["d"], True)}
        head = dict(base, h=obj("5x", ["a"], True), t=obj("6x", ["h", "c"], True, src="6"))
        self.assertEqual(planner.affected(head, base), ["a", "b", "c", "h", "t"])

    def test_a_weakened_test_still_selects_mutants_of_its_old_target(self):
        for lang in ("go", "rust"):
            with self.subTest(lang=lang):
                a, b, c = (lang + ":m." + n for n in ("A", "B", "C"))
                t = "go:m.TestAB" if lang == "go" else "rust:test::test_ab()."
                file = "go/m.go" if lang == "go" else "rust/src/m.rs"
                test_file = "go/m_test.go" if lang == "go" else "rust/tests/m.rs"
                def located(o, path, line, entry=False):
                    return dict(o, lang=lang, file=path, line=line, end_line=line, entry=entry)
                base = {a: located(obj("1"), file, 1), b: located(obj("2"), file, 2), c: located(obj("3"), file, 3),
                        t: located(obj("4", [a, b], True), test_file, 1, True)}
                head = dict(base, **{t: located(obj("4x", [a], True), test_file, 1, True)})
                hit = planner.affected(head, base)
                mutants = [("mutA", file, 1), ("mutB", file, 2), ("mutC", file, 3)]
                items = stacks.mutation(lang, mutants, head, hit, {test_file}, False)
                self.assertEqual({m for item in items for m in item["mutants"]}, {"mutA", "mutB"})
                # B has no reaching test left: its mutation item must use the all-tests fallback.
                self.assertEqual(next(i for i in items if i["id"] == b)["tests"], [])

    def test_a_changed_dependency_does_not_widen_to_everything_its_test_reaches(self):
        base = {"a": obj("1"), "b": obj("2"), "t": obj("3", ["a", "b"], True)}
        head = dict(base, a=obj("1x"), t=obj("3x", ["a", "b"], True, src="3"))
        self.assertEqual(planner.affected(head, base), ["a", "t"])

    def test_a_removed_test_takes_what_it_used_to_reach(self):
        head = {k: v for k, v in self.base.items() if k != "u"}
        self.assertEqual(planner.affected(head, self.base), ["b"])


class Faults(unittest.TestCase):
    def test_every_anchor_is_still_in_the_tree(self):
        with tempfile.TemporaryDirectory() as d:
            for name, (edits, expected) in faults.CASES.items():
                for path, _, _ in edits:
                    target = os.path.join(d, name, path)
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    shutil.copy(os.path.join(faults.ROOT, path), target)
                faults.apply(os.path.join(d, name), edits)
                self.assertTrue(not edits or any(marker for marker in expected.values()), name)

    def test_faults_run_on_full_runs_only(self):
        self.assertEqual(stacks.faults(False), [])
        self.assertEqual(len(stacks.faults(True)), len(faults.CASES))


class Outside(unittest.TestCase):
    def test_only_graph_sources_documents_and_known_paths_are_covered(self):
        covered = ["go/a.go", "rust/src/a.rs", "rust/tests/a.rs", "README.md", "LICENSE", "testdata/p5/x.tsv", "go.mod"]
        foreign = ["extract.py", "go.sum", "go/fuzz_test.go", "rust/build.rs", "rust/examples/diffdump.rs", "rust/fuzz/Cargo.toml"]
        self.assertEqual(planner.outside(covered + foreign, ("testdata", "go.mod")), sorted(foreign))


class Feedback(unittest.TestCase):
    def test_changed_lines_of_a_diff(self):
        diff = "+++ b/go/a.go\n@@ -1,0 +2,3 @@\n+++ b/go/b.go\n@@ -5 +7 @@\n@@ -9,2 +11,0 @@\n+++ /dev/null\n@@ -1 +0,0 @@\n"
        self.assertEqual(feedback.changed_lines(diff), {"go/a.go": {2, 3, 4}, "go/b.go": {7}})

    def test_uncovered_lines_of_both_report_formats(self):
        go = "mode: set\nformsmini/go/a.go:3.10,5.2 2 0\nformsmini/go/a.go:6.1,6.9 1 4\n"
        self.assertEqual(feedback.go_coverage(go), {"go/a.go": {3: False, 4: False, 5: False, 6: True}})
        lcov = "SF:/x/rust/src/a.rs\nDA:1,0\nDA:2,3\nend_of_record\n"
        self.assertEqual(feedback.lcov_coverage(lcov, "/x"), {"rust/src/a.rs": {1: False, 2: True}})

    def test_the_report_of_a_failing_stack(self):
        with tempfile.TemporaryDirectory() as d:
            made, results = os.path.join(d, "stacks"), os.path.join(d, "results")
            os.makedirs(made)
            os.makedirs(results)
            for name in stacks.STACKS:
                items = [{"id": "t1", "weight": 1}] if name == "unit-go" else []
                stacks.close(name, items, {"commit": "c", "base": "b", "reason": ""}, made)
            with open(os.path.join(results, "unit-go-0.json"), "w", encoding="utf-8") as f:
                json.dump({"stack": "unit-go", "results": [{"id": "t1", "ok": False, "detail": "boom"}]}, f)
            failed, text = feedback.report(made, results)
        self.assertEqual(failed, ["unit-go"])
        self.assertIn("| unit-go | 1 | FAIL |", text)
        self.assertIn("boom", text)
        self.assertNotIn("Warnings", text)

    def test_a_warning_of_a_true_item_reaches_the_report(self):
        with tempfile.TemporaryDirectory() as d:
            made, results = os.path.join(d, "stacks"), os.path.join(d, "results")
            os.makedirs(made)
            os.makedirs(results)
            for name in stacks.STACKS:
                items = [{"id": "c1", "weight": 1}] if name == "coverage" else []
                stacks.close(name, items, {"commit": "c", "base": "b", "reason": ""}, made)
            with open(os.path.join(results, "coverage-0.json"), "w", encoding="utf-8") as f:
                json.dump({"stack": "coverage", "results": [{"id": "c1", "ok": True, "detail": "warning: x is low"}]}, f)
            failed, text = feedback.report(made, results)
        self.assertEqual(failed, [])
        self.assertIn("warning: x is low", text)

    def test_the_same_failure_is_said_once(self):
        bad = [{"id": "a", "detail": "x"}, {"id": "b", "detail": "x"}, {"id": "c", "detail": "y"}]
        got = feedback.blocks("mutation-go", bad)
        self.assertEqual(len(got), 2)
        self.assertIn("`a` and 1 more", got[0])

    def test_a_commit_fuzzes_only_what_it_reaches(self):
        sample_config(self)
        self.assertEqual([i["id"] for i in stacks.fuzz("go", ["go:formsmini/go.NumericProfileToken"], False)], ["go:numeric"])
        self.assertEqual(stacks.fuzz("rust", ["go:formsmini/go.NumericProfileToken"], False), [])
        self.assertEqual(len(stacks.fuzz("rust", [], True)), 2)


class Quality(unittest.TestCase):
    def test_coverage_gates_at_ninety_and_warns_below_the_baseline(self):
        base = {"x": "95/100"}
        self.assertEqual(quality.judge("x", 95, 100, base), (True, "x 95/100"))
        ok, said = quality.judge("x", 94, 100, base)
        self.assertTrue(ok)
        self.assertIn("warning:", said)
        self.assertIn("warning:", quality.judge("y", 100, 100, base)[1])
        for covered, total in ((90, 100), (0, 0)):
            self.assertFalse(quality.judge("x", covered, total, base)[0])

    def test_statements_of_a_cover_profile(self):
        self.assertEqual(quality.go_statements("mode: set\na.go:1.1,2.2 3 1\na.go:3.1,4.2 2 0\n"), (3, 5))

    def test_defects_and_dependency_checks_follow_the_change(self):
        found = [("go", "d", "go/canonical.go", [("a", "b")])]
        self.assertEqual(quality.seeded(found, {"go/node.go"}, False), [])
        self.assertEqual(len(quality.seeded(found, {"go/canonical.go"}, False)), 1)
        self.assertEqual(quality.supply({"go/node.go"}, False), [])
        self.assertEqual(len(quality.supply({"rust/Cargo.lock"}, False)), 2)
        self.assertEqual(len(quality.supply(set(), True)), 2)


class Queue(unittest.TestCase):
    def test_a_single_take_holds_no_item_ahead(self):
        self.assertEqual(pipeline.depth("single", 1), 1)
        self.assertEqual(pipeline.depth("batch", 4), 8)


class Project(unittest.TestCase):
    def test_mutants_are_judged_by_the_score_of_the_whole_stack(self):
        rule = {"min_score": 0.9, "all_below": 10}
        of = lambda total, bad: [{"mutants": {"total": total, "bad": bad}}]
        self.assertTrue(pipeline.score(of(100, 9), rule)[0])
        self.assertFalse(pipeline.score(of(100, 10), rule)[0])
        self.assertFalse(pipeline.score(of(9, 1), rule)[0])
        self.assertTrue(pipeline.score(of(9, 0), rule)[0])
        self.assertTrue(pipeline.score([], rule)[0])
        self.assertEqual(pipeline.score(of(100, 9) + of(100, 9), rule), (True, "182 of 200 mutants killed"))

    def test_a_declared_command_runs_when_its_paths_change(self):
        declared = quality.project.CONF["checks"]
        quality.project.CONF["checks"] = [{"id": "a", "run": "true", "paths": ["corpus/"]}, {"id": "b", "run": "false"}]
        try:
            self.assertEqual([c["id"] for c in quality.checks({"go/x.go"}, False)], ["check:b"])
            self.assertEqual(len(quality.checks({"corpus/y"}, False)), 2)
            self.assertEqual(len(quality.checks(set(), True)), 2)
            self.assertFalse(quality.run_check(quality.checks(set(), True)[1], ".")[0])
            self.assertTrue(quality.run_check(quality.checks(set(), True)[0], ".")[0])
        finally:
            quality.project.CONF["checks"] = declared


class Dealing(unittest.TestCase):
    def test_a_runner_that_gets_no_work_does_not_prepare(self):
        with tempfile.TemporaryDirectory() as tmp:
            chunks = [[{"id": "a", "weight": 1}]]
            header = {"take_mode": "fixed", "runners": 2, "items_digest": stacks.digest(chunks)}
            with open(os.path.join(tmp, "unit-go.json"), "w") as f:
                json.dump({"header": header, "chunks": chunks}, f)
            a = argparse.Namespace(stacks=tmp, stack="unit-go", runner=1, remote="none", namespace="n", out=os.path.join(tmp, "out"))
            with mock.patch.object(pipeline, "prepare") as prepare:
                pipeline.runner(a)
            prepare.assert_not_called()
            with open(os.path.join(tmp, "out", "unit-go-1.json")) as f:
                self.assertEqual(json.load(f)["results"], [])

    def test_a_stack_can_have_its_own_ceiling_of_runners(self):
        items = [{"id": str(n), "weight": 100000} for n in range(9)]
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(stacks.STACK_RUNNERS, {"x": 2}):
            self.assertEqual(stacks.close("x", items, {}, tmp)["runners"], 2)


class Feeding(unittest.TestCase):
    def test_a_large_object_is_measured_in_even_parts(self):
        mutants = ["m%02d" % n for n in range(17)]
        got = stacks.parts("go:p.f", mutants, 8)
        self.assertEqual([i for i, _ in got], ["go:p.f [1/3]", "go:p.f [2/3]", "go:p.f [3/3]"])
        self.assertEqual(sorted(m for _, p in got for m in p), mutants)
        self.assertEqual([len(p) for _, p in got], [6, 6, 5])
        self.assertEqual(stacks.parts("go:p.f", mutants[:8], 8), [("go:p.f", mutants[:8])])

    def test_small_items_are_grouped_until_the_threads_have_work(self):
        item = lambda n, k: {"id": str(n), "mutants": ["%s-%d" % (n, x) for x in range(k)]}
        parts = iter([[item(1, 2)], [item(2, 1)], [item(3, 9)], [item(4, 1)]])
        self.assertEqual([[i["id"] for i in g] for g in pipeline.grouped(parts, 8)], [["1", "2", "3"], ["4"]])
        self.assertEqual(list(pipeline.grouped(iter([]), 8)), [])

    def test_the_answer_of_a_group_is_split_by_mutant(self):
        answer = {"mutants": [{"id": "a", "status": "KILLED"}, {"id": "b", "status": "LIVED", "widened": True}]}
        of = lambda m: pipeline.judged({"id": m, "mutants": [m], "tests": [], "where": {}}, answer)
        self.assertEqual(of("a")[2], {"total": 1, "bad": 0})
        self.assertEqual(of("b")[2], {"total": 1, "bad": 1})
        self.assertIn("1 widened", of("b")[1])
        self.assertIn("0 widened", of("a")[1])
        self.assertEqual(of("missing")[2], {"total": 1, "bad": 1})

    def test_a_check_is_selected_by_what_the_change_reaches(self):
        declared = [{"id": "edit", "run": "true", "reaches": ["TestDumpEdit"]}, {"id": "docs", "run": "true", "paths": ["docs/"]},
                    {"id": "always", "run": "true"}]
        with mock.patch.dict(quality.project.CONF, checks=declared):
            ids = lambda *a: [c["id"] for c in quality.checks(*a)]
            self.assertEqual(ids({"go/x.go"}, False, ["go:p.TestDumpEditOutcomes"]), ["check:edit", "check:always"])
            self.assertEqual(ids({"go/x.go"}, False, ["go:p.TestOther"]), ["check:always"])
            self.assertEqual(ids({"docs/a"}, False, []), ["check:docs", "check:always"])
            self.assertEqual(len(ids(set(), True)), 3)
            quality.check_reaches(["go:p.TestDumpEditOutcomes"])
            with self.assertRaises(RuntimeError):
                quality.check_reaches(["go:p.TestRenamed"])


class Shards(unittest.TestCase):
    def test_shards_split_the_time_of_a_target(self):
        whole, split = stacks.fuzz("go", (), True, 600), stacks.fuzz("go", (), True, 600, 2)
        self.assertEqual(len(split), 2 * len(whole))
        self.assertEqual(len({i["id"] for i in split}), len(split))
        self.assertEqual(sum(i["seconds"] for i in split), sum(i["seconds"] for i in whole))


class Release(unittest.TestCase):
    NOW = datetime.datetime(2027, 1, 2, 12, tzinfo=datetime.timezone.utc)

    def bundle(self, commit="c1"):
        doc = {"objects": {n: {"result": {"status": "success"}, "inputs": {}} for n in release.NODES}}
        doc["objects"]["run"]["inputs"] = {"commit": commit}
        return doc

    def run_of(self, **changed):
        return dict({"head_branch": "main", "event": "push", "conclusion": "success", "head_sha": "c1",
                     "updated_at": "2027-01-02T01:00:00Z"}, **changed)

    def test_the_root_must_be_complete_true_and_of_the_commit(self):
        self.assertEqual(release.bundle_problems(self.bundle(), "c1"), [])
        self.assertIn("another commit", release.bundle_problems(self.bundle("c0"), "c1")[0])
        failed = self.bundle()
        failed["objects"]["fuzz-go"]["result"]["status"] = "failure"
        self.assertIn("fuzz-go failed", release.bundle_problems(failed, "c1")[0])
        del failed["objects"]["seeded"]
        self.assertIn("no node seeded", release.bundle_problems(failed, "c1")[0])

    def test_only_a_successful_run_on_main_is_evidence(self):
        bad = [self.run_of(head_branch="x"), self.run_of(event="schedule"), self.run_of(conclusion="failure")]
        self.assertEqual(release.full_runs(bad), [])
        self.assertEqual(len(release.full_runs(bad + [self.run_of()])), 1)

    def test_the_scan_is_of_today_and_of_these_manifests(self):
        same = lambda sha: "m"
        yes = lambda run: True
        self.assertIsNotNone(release.fresh_scan([self.run_of()], "m", same, self.NOW, yes))
        self.assertIsNone(release.fresh_scan([self.run_of(updated_at="2027-01-01T11:00:00Z")], "m", same, self.NOW, yes))
        self.assertIsNone(release.fresh_scan([self.run_of()], "other", same, self.NOW, yes))
        self.assertIsNone(release.fresh_scan([self.run_of()], "m", same, self.NOW, lambda run: False))   # inherited: no scan

    def test_a_finding_of_the_commit_or_of_the_last_nightly_blocks(self):
        def finding(run, sha, name="fuzz-findings-fuzz-go-0"):
            return {"name": name, "workflow_run": {"id": run, "head_sha": sha}}
        self.assertEqual(len(release.open_findings([finding(1, "c1"), finding(2, "c0"), finding(3, "c0")], "c1", 2)), 2)
        self.assertEqual(release.open_findings([finding(1, "c0"), finding(2, "c1", "ci-root")], "c1", None), [])


class Inherit(unittest.TestCase):
    CHECK = {"name": "gate", "app": {"client_id": "me"}, "conclusion": "success", "started_at": "2027-01-02T10:00:00Z"}

    def why(self, tree="t", ci_after="c", head_tree="t", checks=None, client="me"):
        return inherit.refusal(tree, "c", ci_after, head_tree, [self.CHECK] if checks is None else checks, client)

    def test_only_the_judged_tree_with_an_unchanged_ci_is_taken_over(self):
        self.assertIsNone(self.why())
        self.assertIn("tree", self.why(head_tree="other"))
        self.assertIn("CI", self.why(ci_after="other"))
        self.assertTrue(self.why(client=""))

    def test_only_the_latest_successful_check_of_the_gate_app_counts(self):
        self.assertTrue(self.why(checks=[]))
        self.assertTrue(self.why(checks=[dict(self.CHECK, app={"client_id": "somebody"})]))
        self.assertTrue(self.why(checks=[dict(self.CHECK, name="other")]))
        later = dict(self.CHECK, conclusion="failure", started_at="2027-01-02T11:00:00Z")
        self.assertIn("failure", self.why(checks=[self.CHECK, later]))


class SecondEngine(unittest.TestCase):
    def report(self, escaped, total=3, errors=0):
        return {"stats": {"totalMutantsCount": total, "errorCount": errors},
                "escaped": [{"mutator": {"originalFilePath": "/x/go/a.go"}, "diff": "--- Original\n+++ New\n@@\n-\tx > 0\n+\tx > -1\n"}
                            for _ in range(escaped)]}

    def test_only_a_reviewed_mutant_may_escape(self):
        reviewed = [{"file": "a.go", "original": "x > 0", "mutated": "x > -1"}]
        self.assertEqual(quality.survivors(self.report(1), reviewed), (True, ""))
        self.assertEqual(quality.survivors(self.report(0), []), (True, ""))
        self.assertIn("a.go: x > 0 -> x > -1", quality.survivors(self.report(1), [])[1])
        for bad in (self.report(0, total=0), self.report(0, errors=1)):
            self.assertFalse(quality.survivors(bad, reviewed)[0])

    def test_the_second_engine_is_the_nightlys(self):
        sample_config(self)
        self.assertEqual(quality.mutesting("full"), [])
        self.assertEqual(len(quality.mutesting("nightly")), 1)


class Completeness(unittest.TestCase):
    def docs(self, **items):
        return {name.replace("_", "-"): {"chunks": [got]} for name, got in items.items()}

    def test_test_functions_and_their_lines(self):
        with tempfile.TemporaryDirectory() as d:
            for path, text in (("go/a_test.go", "func TestMain(m *testing.M) {}\nfunc TestA(t *testing.T) {\n\tx()\n}\nfunc helper() {}\n"),
                               ("rust/tests/t.rs", "#[test]\n#[ignore]\nfn probe() {\n    f();\n}\n"),
                               ("rust/src/m.rs", "mod tests {\n    #[test]\n    fn inner() {\n        g();\n    }\n}\n")):
                os.makedirs(os.path.dirname(os.path.join(d, path)), exist_ok=True)
                with open(os.path.join(d, path), "w", encoding="utf-8") as f:
                    f.write(text)
            found = completeness.tests(d, ["go/a_test.go", "rust/tests/t.rs", "rust/src/m.rs"])
        self.assertEqual([(t[0], t[1], t[2], t[4], t[5]) for t in found],
                         [("go", None, "TestA", 2, 4), ("rust", "t", "probe", 3, 5), ("rust", None, "inner", 3, 5)])
        have = self.docs(unit_go=[{"test": "TestA"}], unit_rust=[{"target": "t", "test": "probe"}, {"target": None, "test": "m::tests::inner"}])
        self.assertEqual(completeness.missing_tests(found, have), [])
        self.assertEqual(len(completeness.missing_tests(found, self.docs(unit_go=[], unit_rust=[]))), 3)

    def test_a_missing_mutant_and_a_changed_item_are_seen(self):
        doc = {"chunks": [[{"id": "o", "mutants": ["m1"]}]]}
        self.assertEqual(len(completeness.missing_mutants("go", [("m1", "a", 1), ("m2", "a", 2)], doc)), 1)
        item = {"id": "lint:gofmt", "tool": "gofmt", "weight": 1}
        self.assertEqual(completeness.missing_items("lint", [item], {"chunks": [[dict(item, weight=9)]]}), [])
        self.assertEqual(len(completeness.missing_items("lint", [item], {"chunks": [[dict(item, tool="go-vet")]]})), 1)

    def test_a_tree_that_would_run_while_listed_is_refused(self):
        self.assertIn("without running", completeness.check("/nowhere", ["rust/build.rs"], {}, "pr", False, False, {})[0])


class Gate(unittest.TestCase):
    def jobs(self):
        with open(os.path.join(pipeline.HERE, ".github", "workflows", "gate.yml"), encoding="utf-8") as f:
            head, body = f.read().split("\njobs:\n")
        parts = re.split(r"^  ([a-z]+):\n", body, flags=re.M)
        return head, dict(zip(parts[1::2], parts[2::2]))

    def test_no_job_of_the_gate_can_write_or_cache(self):
        head, jobs = self.jobs()
        for text in (head, *jobs.values()):
            for line in text.splitlines():
                if re.search(r":\s*write(-all)?\b", line):
                    self.assertEqual(line.strip(), "permission-checks: write")
            self.assertNotIn("actions/cache", text)

    def test_the_app_key_is_only_where_no_code_of_the_pull_request_is(self):
        _, jobs = self.jobs()
        keyed = [name for name, text in jobs.items() if "secrets." in text]
        self.assertEqual(sorted(keyed), ["check", "conclude"])
        for name in keyed:
            self.assertIn("environment: gate", jobs[name])
            self.assertNotIn("actions/checkout", jobs[name])


class NameEdges(unittest.TestCase):
    def test_a_call_inside_a_macro_gets_an_edge(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "t.rs"), "w", encoding="utf-8") as f:
                f.write("fn probe() {\n    assert!(token(\"1\")); // not other\n}\n")
            nodes = [{"id": "tests/t::probe().", "file": "t.rs", "line": 1, "end_line": 3, "deps": []},
                     {"id": "m/token().", "file": "src/m.rs", "deps": []}, {"id": "m/other().", "file": "src/m.rs", "deps": []}]
            with open(os.path.join(d, "m.rs"), "w", encoding="utf-8") as f:
                f.write("")
            os.makedirs(os.path.join(d, "src"))
            with open(os.path.join(d, "src", "m.rs"), "w", encoding="utf-8") as f:
                f.write("")
            planner.name_edges(nodes, d)
        self.assertEqual(nodes[0]["deps"], ["m/token()."])


class Stacks(unittest.TestCase):
    def items(self, *weights):
        return [{"id": str(n), "weight": w} for n, w in enumerate(weights)]

    def test_take_modes_keep_every_item_once_heaviest_first(self):
        for items, mode in ((self.items(5, 1), "single"), (self.items(*[1] * 9), "fixed"), (self.items(40, 9, 8, 7, 1, 1, 1, 1, 1), "batch")):
            got, chunks = stacks.chunk(items, 2)
            self.assertEqual(got, mode)
            self.assertEqual(sorted(i["id"] for c in chunks for i in c), sorted(i["id"] for i in items))
        self.assertEqual(stacks.chunk(self.items(1, 9), 2)[1][0][0]["weight"], 9)

    def test_an_empty_stack_has_a_header_and_is_true(self):
        with tempfile.TemporaryDirectory() as d:
            header = stacks.close("fuzz-go", [], {"commit": "c"}, d)
            self.assertEqual((header["item_count"], header["runners"]), (0, 0))
            self.assertRaises(FileExistsError, stacks.close, "fuzz-go", [], {"commit": "c"}, d)
        self.assertEqual(pipeline.verdict({"header": header, "chunks": []}, []), (True, ""))

    def test_rust_test_names_in_both_id_formats(self):
        for ident in ("rust:tests/t::test/t/probe().", "rust:tests/t::probe()."):
            item = stacks.unit("rust", {ident: {"lang": "rust", "test": True, "entry": True}}, [ident])[0]
            self.assertEqual((item["target"], item["test"]), ("t", "probe"), ident)

    def test_a_unit_test_inside_the_library(self):
        ident = "rust:canonical/tests/probe()."
        item = stacks.unit("rust", {ident: {"lang": "rust", "test": True, "entry": True}}, [ident])[0]
        self.assertEqual((item["target"], item["test"]), (None, "canonical::tests::probe"))

    def test_a_mutant_in_no_object_runs_when_everything_is_affected(self):
        objects = {"go:a": {"lang": "go", "file": "go/a.go", "line": 10, "end_line": 20, "test": False, "entry": False, "deps": []}}
        mutants = [("in", "go/a.go", 12), ("outside", "go/a.go", 99)]
        scheduled = lambda hit, files, everything: sorted(
            m for i in stacks.mutation("go", mutants, objects, hit, files, everything) for m in i["mutants"])
        self.assertEqual(scheduled(["go:a"], set(), True), ["in", "outside"])
        self.assertEqual(scheduled(["go:a"], set(), False), ["in"])
        self.assertEqual(scheduled([], {"go/a.go"}, False), ["outside"])

    def test_measured_times_replace_estimates_per_mutant(self):
        item = {"id": "o", "weight": 9.0, "mutants": ["a", "b"]}
        known = stacks.learn({}, "mutation-go", [[item]], [{"id": "o", "ok": True, "seconds": 4.0}])
        self.assertEqual(known, {"mutation-go": {"o": 2.0}})
        grown = [{"id": "o", "weight": 9.0, "mutants": ["a", "b", "c"]}, {"id": "new", "weight": 9.0, "mutants": ["d"]}]
        self.assertEqual(stacks.weigh("mutation-go", grown, known), 1)
        self.assertEqual([i["weight"] for i in grown], [6.0, 9.0])
        self.assertEqual(stacks.learn({}, "s", [[item]], [{"id": "o", "ok": False, "seconds": 4.0}]), {})

    def test_the_dag_selects_the_tests_of_a_mutant(self):
        def o(line, deps=(), test=False):
            return {"lang": "go", "file": "go/a.go", "line": line, "end_line": line + 5, "deps": list(deps), "test": test, "entry": test}
        objects = {"go:p.a": o(10), "go:p.b": o(20), "go:p.TestA": o(30, ["go:p.a"], True), "go:p.TestB": o(40, ["go:p.b"], True)}
        items = stacks.mutation("go", [("m1", "go/a.go", 12), ("m2", "go/a.go", 99)], objects, list(objects), set(), True)
        tests = {i["id"]: [t["test"] for t in i["tests"]] for i in items}
        self.assertEqual(tests, {"go:p.a": ["TestA"], "file:go/a.go": []})

    def test_the_rust_selection_arguments(self):
        every = ["--test-tool=nextest", "--", "--no-tests=pass"]   # a filter that finds nothing must not kill the mutant
        self.assertEqual(pipeline.selection([]), every)
        self.assertEqual(pipeline.selection([{"target": "node", "test": "same"}, {"target": None, "test": "m::t"}]),
                         every + ["--lib", "--test", "node", "-E", "test(=m::t) | test(=same)"])

    def test_the_digest_side_of_an_operation_selects_it_too(self):
        sample_config(self)
        items = stacks.differential(["go:formsmini/go.CanonicalDigest"], False)
        self.assertEqual({i["op"] for i in items}, {"canonical"})

    def test_the_evaluator_wants_every_item_exactly_once_and_successful(self):
        chunks = [[{"id": "a"}], [{"id": "b"}]]
        doc = {"header": {"item_count": 2, "items_digest": stacks.digest(chunks)}, "chunks": chunks}
        ok = lambda i, good=True: {"id": i, "ok": good}
        self.assertTrue(pipeline.verdict(doc, [ok("a"), ok("b")])[0])
        for bad in ([ok("a")], [ok("a"), ok("a")], [ok("a"), ok("b"), ok("b")], [ok("a"), ok("b", False)]):
            self.assertFalse(pipeline.verdict(doc, bad)[0], bad)
        self.assertFalse(pipeline.verdict(dict(doc, chunks=chunks[:1]), [ok("a")])[0])

    def test_a_runner_that_cannot_prepare_fails_its_items_with_the_reason(self):
        original = pipeline.Executor

        def broken(*_):
            raise RuntimeError("the tests do not pass unmutated")
        pipeline.Executor = broken
        try:
            execute = pipeline.prepare("mutation-go", "", [])
        finally:
            pipeline.Executor = original
        ok, why = execute({"id": "a"})
        self.assertFalse(ok)
        self.assertIn("unmutated", why)

    def test_dealt_chunks_need_no_claim(self):
        with tempfile.TemporaryDirectory() as d:
            items = [{"id": str(n), "weight": 100} for n in range(3)]
            self.assertEqual(stacks.close("unit-go", items, {"commit": "c"}, d, static=True)["take_mode"], "fixed")

    def test_the_results_of_a_runner_cannot_be_added_or_replaced(self):
        def write(d, path, stack):
            os.makedirs(os.path.dirname(os.path.join(d, path)), exist_ok=True)
            with open(os.path.join(d, path), "w", encoding="utf-8") as f:
                json.dump({"stack": stack, "results": [{"id": "a", "ok": True}]}, f)
        with tempfile.TemporaryDirectory() as d:
            write(d, "x/unit-go-0.json", "unit-go")
            self.assertEqual(list(pipeline.read_results(d, {"unit-go": 1})), ["unit-go"])
        for bad in ([("a/unit-go-0.json", "unit-go"), ("b/unit-go-0.json", "unit-go")], [("unit-go-1.json", "unit-go")],
                    [("unit-go-0.json", "fuzz-go")], [("extra.json", "unit-go")]):
            with tempfile.TemporaryDirectory() as d:
                for path, stack in bad:
                    write(d, path, stack)
                self.assertRaises(SystemExit, pipeline.read_results, d, {"unit-go": 1, "fuzz-go": 1})

    def test_generated_inputs_are_a_function_of_their_identity(self):
        self.assertEqual(pipeline.inputs("canonical", 1, 50), pipeline.inputs("canonical", 1, 50))
        self.assertNotEqual(pipeline.inputs("numeric", 1, 50), pipeline.inputs("numeric", 2, 50))


if __name__ == "__main__":
    unittest.main()
