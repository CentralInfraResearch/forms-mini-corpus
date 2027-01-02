"""May a push to main take over the verdict of the pull request gate instead of running the pipeline again?

Only when nothing is left unproven: the merged tree is bit for bit the tree the gate judged, the merge did not change the CI (the gate ran
the CI of main, so a new CI has never run), and the gate's check was written by the gate's own App with success. An inherited run has no CI
root and scanned nothing: a release still needs a full run of its commit.

    python3 ci/inherit.py --repo <owner/name> --commit <sha> --client-id <id of the gate App>
"""
import argparse
import json
import subprocess

CI_PATHS = (".github", "ci")


def refusal(tree, ci_before, ci_after, head_tree, checks, client_id):
    """Why the verdict of the pull request may not be taken over; None when it may."""
    if not client_id:
        return "no client id of the gate App is configured"
    if ci_before != ci_after:
        return "the merge changes the CI, which has not run yet"
    if tree != head_tree:
        return "the merged tree is not the tree the gate judged"
    mine = [c for c in checks if c.get("name") == "gate" and (c.get("app") or {}).get("client_id") == client_id]
    if not mine:
        return "the gate App wrote no check on the pull request head"
    latest = max(mine, key=lambda c: c.get("started_at") or "")
    if latest.get("conclusion") != "success":
        return "the latest gate check is %s" % (latest.get("conclusion") or latest.get("status"))
    return None


def sh(*cmd):
    """Standard output of a command that must succeed."""
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()


def api(path):
    """A GitHub API call through gh."""
    return json.loads(sh("gh", "api", path))


def judge(repo, commit, client_id):
    """(head of the merged pull request or None, why not or None)."""
    pulls = [p for p in api("repos/%s/commits/%s/pulls" % (repo, commit)) if p.get("merge_commit_sha") == commit and p.get("merged_at")]
    if len(pulls) != 1:
        return None, "the commit is not the merge of one pull request"
    head = pulls[0]["head"]["sha"]

    def ci(rev):
        return sh("git", "ls-tree", "-r", rev, "--", *CI_PATHS)

    why = refusal(sh("git", "rev-parse", commit + "^{tree}"), ci(commit + "^1"), ci(commit),
                  api("repos/%s/git/commits/%s" % (repo, head))["tree"]["sha"],
                  api("repos/%s/commits/%s/check-runs?check_name=gate&filter=latest" % (repo, head))["check_runs"], client_id)
    return head, why


def main():
    """Print `from=<pull request head>` for the step output, empty when the pipeline has to run."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--client-id", required=True)
    a = ap.parse_args()
    try:
        head, why = judge(a.repo, a.commit, a.client_id)
    except (subprocess.CalledProcessError, KeyError, ValueError) as exc:   # whatever cannot be shown is not inherited
        head, why = None, "cannot be checked: %r" % exc
    print("from=%s" % ("" if why else head))
    print("note=%s" % (why or "the gate judged this very tree"))


if __name__ == "__main__":
    main()
