"""The release check: it runs no test. A commit may be released when what CI already did for it still holds:

  1. it is on main;
  2. a full pipeline run of exactly this commit on main succeeded, and its CI root is complete, all true and recomputes;
  3. GitHub's attestation says that root was produced by pipeline.yml on main from this commit;
  4. the dependencies were scanned within the last day, on a commit with the same manifests;
  5. no fuzz target has an input that broke it, neither on this commit nor in the latest nightly.

    python3 ci/release.py --commit <sha> --repo <owner/name>
"""
import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "ci"))
import pipeline  # noqa: E402
import stacks  # noqa: E402

FULL_EVENTS = ("push", "workflow_dispatch")        # on main these run full, unless dispatched as a nightly (the bundle tells)
SCAN_EVENTS = ("push", "schedule", "workflow_dispatch")
SCAN_MAX_HOURS = 24
NODES = ("run", "completeness") + stacks.STACKS


def bundle_problems(doc, commit):
    """What is wrong with the CI root bundle of `commit` (its digests are cidag's business)."""
    objects = doc.get("objects", {})
    missing = [n for n in NODES if n not in objects]
    if missing:
        return ["the CI root has no node %s" % ", ".join(missing)]
    problems = ["the CI root says %s failed" % n for n in sorted(objects) if objects[n]["result"]["status"] != "success"]
    if objects["run"]["inputs"].get("commit") != commit:
        problems.append("the CI root is of another commit: %s" % objects["run"]["inputs"].get("commit"))
    return problems


def full_runs(runs):
    """The successful runs on main that may carry the evidence, newest first."""
    return [r for r in runs if r["head_branch"] == "main" and r["event"] in FULL_EVENTS and r["conclusion"] == "success"]


def fresh_scan(runs, manifests, manifests_of, now, scanned):
    """The first successful run on main, younger than a day, whose commit has these manifests; None if there is none. A full run and a
    nightly scan every dependency, so its success is a clean scan. A run that took over the verdict of a pull request scanned nothing:
    `scanned` says which runs did.
    """
    for r in runs:
        age = now - datetime.datetime.fromisoformat(r["updated_at"].replace("Z", "+00:00"))
        if (r["head_branch"] == "main" and r["event"] in SCAN_EVENTS and r["conclusion"] == "success"
                and age <= datetime.timedelta(hours=SCAN_MAX_HOURS) and manifests_of(r["head_sha"]) == manifests and scanned(r)):
            return r
    return None


def open_findings(artifacts, commit, nightly):
    """The fuzz findings that block: those of a run of this commit, and those of the latest nightly (id `nightly`)."""
    return sorted({"run %d (%s): %s" % (a["workflow_run"]["id"], a["workflow_run"]["head_sha"][:7], a["name"]) for a in artifacts
                   if a["name"].startswith("fuzz-findings-")
                   and (a["workflow_run"]["head_sha"] == commit or a["workflow_run"]["id"] == nightly)})


def sh(*cmd):
    """Standard output of a command."""
    return subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)


def api(path):
    """A GitHub API call through gh."""
    p = sh("gh", "api", path)
    if p.returncode:
        raise RuntimeError("gh api %s: %s" % (path, p.stderr[-300:]))
    return json.loads(p.stdout)


def evidence(repo, commit, run):
    """[problems] of the CI root of one run: downloaded, recomputed, attested."""
    with tempfile.TemporaryDirectory() as tmp:
        p = sh("gh", "run", "download", str(run["id"]), "-R", repo, "-n", "ci-root", "-D", tmp)
        if p.returncode:
            return ["the CI root of run %d cannot be downloaded: %s" % (run["id"], p.stderr.strip()[-300:])]
        bundle = os.path.join(tmp, "bundle.json")
        p = sh(os.environ["CIDAG"], "verify", bundle)
        if p.returncode:
            return ["the CI root does not recompute: %s" % (p.stdout + p.stderr)[-300:]]
        p = sh("gh", "attestation", "verify", bundle, "--repo", repo, "--signer-workflow", repo + "/.github/workflows/pipeline.yml",
               "--source-ref", "refs/heads/main", "--source-digest", commit)
        if p.returncode:
            return ["no attestation of the CI root from pipeline.yml on main: %s" % (p.stdout + p.stderr).strip()[-300:]]
        with open(bundle, encoding="utf-8") as f:
            return bundle_problems(json.load(f), commit)


def check(repo, commit):
    """[(condition, problems)] of the five conditions."""
    runs_of = "repos/%s/actions/workflows/pipeline.yml/runs?per_page=50" % repo
    on_main = [] if sh("git", "merge-base", "--is-ancestor", commit, "origin/main").returncode == 0 else ["not an ancestor of origin/main"]

    proofs, why = full_runs(api(runs_of + "&head_sha=" + commit)["workflow_runs"]), ["no successful full run of this commit on main"]
    for run in proofs:
        why = evidence(repo, commit, run)
        if not why:
            break

    def manifests_of(sha):
        return pipeline.tree_digest(sha, pipeline.MANIFESTS)

    def scanned(run):
        """A run that evaluated its stacks left a CI root."""
        return any(a["name"] == "ci-root" for a in api("repos/%s/actions/runs/%d/artifacts?per_page=100" % (repo, run["id"]))["artifacts"])

    recent = api(runs_of + "&branch=main&status=success")["workflow_runs"]
    scan = fresh_scan(recent, manifests_of(commit), manifests_of, datetime.datetime.now(datetime.timezone.utc), scanned)
    stale = [] if scan else ["no scan of these manifests within %d h: gh workflow run pipeline.yml --ref main" % SCAN_MAX_HOURS]

    nightly = api(runs_of + "&event=schedule&status=completed&branch=main")["workflow_runs"]
    found = open_findings(api("repos/%s/actions/artifacts?per_page=100" % repo)["artifacts"], commit, nightly[0]["id"] if nightly else None)

    return [("on main", on_main), ("full run, CI root, attestation", why), ("dependency scan", stale), ("fuzz findings", found)]


def main(argv=None):
    """Check one commit for release."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--commit", required=True)
    p.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    a = p.parse_args(argv)
    commit = sh("git", "rev-parse", "--verify", a.commit + "^{commit}").stdout.strip()
    if not commit:
        print("unknown commit: %s" % a.commit)
        return 1
    rows = check(a.repo, commit)
    good = not any(problems for _, problems in rows)
    print("### Release check of %s: %s\n" % (commit[:12], "releasable" if good else "NOT releasable"))
    print("| condition | holds | why not |\n|---|---|---|")
    for name, problems in rows:
        print("| %s | %s | %s |" % (name, str(not problems).lower(), "; ".join(problems).replace("\n", " ").replace("|", "/")))
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
