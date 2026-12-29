from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.community_tracker import (
    TrackerError,
    build_proposals,
    collect_snapshot,
    diff_snapshots,
    load_kb_findings,
    match_item,
    update_tracker,
)

REPO = "example/entrynav-test"


class FakeFetcher:
    def __init__(self, data: dict[str, object]):
        self.data = data
        self.calls: list[tuple[str, str]] = []

    def get_json(self, url: str):
        self.calls.append(("GET", url))
        if url in self.data:
            return self.data[url]
        raise TrackerError(f"missing fixture {url}")

    def get_text(self, url: str):
        self.calls.append(("GET", url))
        value = self.data.get(url, "")
        if isinstance(value, Exception):
            raise value
        return str(value)


def fixture(issue_body="tegra swfl hmi layermanager", new_issue=False, new_comment=False, new_commit=False, doc_sha="d1", doc_text="text"):
    issue = {
        "number": 68 if not new_issue else 99,
        "title": "EntryNav1 tegra swfl hmi analysis" if not new_issue else "New EntryNav1 issue about hmi layermanager",
        "state": "open",
        "created_at": "2026-12-01T00:00:00Z",
        "updated_at": "2026-12-20T00:00:00Z" if not new_issue else "2026-12-24T00:00:00Z",
        "body": issue_body,
        "comments": 1,
        "html_url": f"https://github.com/{REPO}/issues/{68 if not new_issue else 99}",
        "user": {"login": "public-user"},
    }
    issues = [issue]
    if new_issue:
        issues.append({
            "number": 68, "title": "EntryNav1 tegra swfl hmi analysis", "state": "open",
            "created_at": "2026-12-01T00:00:00Z", "updated_at": "2026-12-20T00:00:00Z",
            "body": issue_body, "comments": 1,
            "html_url": f"https://github.com/{REPO}/issues/68", "user": {"login": "public-user"},
        })
    comments = [{
        "id": 100, "issue_url": f"https://api.github.com/repos/{REPO}/issues/68",
        "created_at": "2026-12-02T00:00:00Z", "updated_at": "2026-12-02T00:00:00Z",
        "body": "ceconn dlt dtc diagnostic comment", "html_url": f"https://github.com/{REPO}/issues/68#issuecomment-100",
        "user": {"login": "public-user"},
    }]
    if new_comment:
        comments.append({
            "id": 101, "issue_url": f"https://api.github.com/repos/{REPO}/issues/68",
            "created_at": "2026-12-24T00:00:00Z", "updated_at": "2026-12-24T00:00:00Z",
            "body": "New comment about tol teleservice usb export", "html_url": f"https://github.com/{REPO}/issues/68#issuecomment-101",
            "user": {"login": "public-user"},
        })
    commits = [{"sha": "a" * 40, "commit": {"author": {"date": "2026-12-01T00:00:00Z"}, "message": "initial docs"}, "html_url": f"https://github.com/{REPO}/commit/{'a'*40}"}]
    if new_commit:
        commits.insert(0, {"sha": "b" * 40, "commit": {"author": {"date": "2026-12-24T00:00:00Z"}, "message": "update hmi layermanager notes"}, "html_url": f"https://github.com/{REPO}/commit/{'b'*40}"})
    tree = {"tree": [
        {"path": "README.md", "type": "blob", "sha": doc_sha, "size": 100},
        {"path": "src/code.c", "type": "blob", "sha": "999", "size": 10},
    ]}
    return {
        f"https://api.github.com/repos/{REPO}": {
            "full_name": REPO, "default_branch": "main", "pushed_at": "2026-12-20T00:00:00Z",
            "updated_at": "2026-12-20T00:00:00Z", "archived": False, "open_issues_count": len(issues),
            "html_url": f"https://github.com/{REPO}", "description": "test", "license": {"spdx_id": "MIT"},
        },
        f"https://api.github.com/repos/{REPO}/issues?state=all&sort=updated&direction=desc&per_page=100": issues,
        f"https://api.github.com/repos/{REPO}/issues/comments?sort=updated&direction=desc&per_page=100": comments,
        f"https://api.github.com/repos/{REPO}/commits?per_page=100": commits,
        f"https://api.github.com/repos/{REPO}/git/trees/{commits[0]['sha']}?recursive=1": tree,
        f"https://raw.githubusercontent.com/{REPO}/{commits[0]['sha']}/README.md": doc_text,
    }


class CommunityTrackerTests(unittest.TestCase):
    def test_first_run_baseline_and_second_run_diff(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "state"
            first = update_tracker(FakeFetcher(fixture()), sources=[REPO], state_dir=state)
            self.assertTrue(first["baseline"])
            self.assertFalse(first["auto_publish"])
            self.assertTrue((state / "state.json").is_file())
            self.assertTrue((state / "review-proposals.json").is_file())
            self.assertTrue((state / "review-proposals.md").is_file())
            self.assertIn("tegra", (state / "review-proposals.md").read_text().lower())
            # Snapshot with all four detectable change classes
            second = update_tracker(
                FakeFetcher(fixture(new_issue=True, new_comment=True, new_commit=True, doc_sha="d2", doc_text="hmi layermanager update")),
                sources=[REPO], state_dir=state,
            )
            self.assertFalse(second["baseline"])
            self.assertEqual(second["change_counts"]["issue"], 1)
            self.assertEqual(second["change_counts"]["comment"], 1)
            self.assertEqual(second["change_counts"]["commit"], 1)
            self.assertEqual(second["change_counts"]["docs"], 1)
            kinds = {p["kind"] for p in second["proposals"]}
            self.assertEqual(kinds, {"issue", "comment", "commit", "docs"})
            ids = {p["matched_findings"][0]["finding_id"] for p in second["proposals"] if p["matched_findings"]}
            self.assertTrue(ids)
            for p in second["proposals"]:
                self.assertTrue(p["requires_human_review"])
                self.assertFalse(p["auto_publish"])
                self.assertEqual(p["evidence"], "REPORTED")

    def test_no_changes_no_new_proposals(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td) / "state"
            data = fixture()
            update_tracker(FakeFetcher(data), sources=[REPO], state_dir=state, baseline_analysis=False)
            again = update_tracker(FakeFetcher(data), sources=[REPO], state_dir=state, baseline_analysis=False)
            self.assertEqual(again["proposal_count"], 0)
            self.assertTrue(all(v == 0 for v in again["change_counts"].values()))

    def test_tracker_only_reads_and_never_uses_mutation_methods(self):
        fetcher = FakeFetcher(fixture(new_issue=True))
        update_tracker(fetcher, sources=[REPO], state_dir=Path(tempfile.mkdtemp()))
        self.assertTrue(fetcher.calls)
        self.assertTrue(all(method == "GET" for method, _ in fetcher.calls))
        self.assertTrue(all(not url.endswith(("/pulls", "/dispatches")) for _, url in fetcher.calls))

    def test_kb_matching_and_proposals(self):
        findings = load_kb_findings(Path("knowledge"))
        item = {"source": REPO, "kind": "issue", "item_id": "issue-1", "title": "Tegra SWFL HMI",
                "text": "layermanager libwal2d hmi main3d swfl 00002466"}
        m = match_item(item, findings)
        self.assertTrue(m["matched_findings"])
        self.assertIn("FW-006", [x["finding_id"] for x in m["matched_findings"]] + m["keyword_hints"])
        props = build_proposals([], [item], findings)
        self.assertLessEqual(len(props), 25)

    def test_document_revision(self):
        old = collect_snapshot(FakeFetcher(fixture()), [REPO])
        fetcher = FakeFetcher(fixture(new_commit=True, doc_sha="newblob", doc_text="probe"))
        new = collect_snapshot(fetcher, [REPO])
        changes, _ = diff_snapshots(old, new, fetcher)
        doc, = [c for c in changes if c["kind"] == "docs"]
        self.assertIn("b"*40, doc["url"])
        self.assertIn("probe", doc["text"])

    def test_missing_fixture_is_graceful(self):
        with self.assertRaises(TrackerError):
            update_tracker(FakeFetcher({}), sources=[REPO], state_dir=Path(tempfile.mkdtemp()))



class PublicTrackerTests(unittest.TestCase):
    def test_external_endpoint_rejected_without_network(self):
        from tools.community_tracker import GitHubFetcher
        for url in ['http://api.github.com/repos/a/b','https://invalid.example/']:
            with self.assertRaises(TrackerError):
                GitHubFetcher().get_json(url)

    def test_snapshot_retains_old_state(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td)
            update_tracker(FakeFetcher(fixture()), sources=[REPO], state_dir=state)
            old = json.loads((state/'state.json').read_text())
            update_tracker(FakeFetcher(fixture(new_issue=True)), sources=[REPO], state_dir=state)
            saved, = state.glob('snapshots/*/state.json')
            self.assertEqual(old,json.loads(saved.read_text()))


if __name__ == "__main__":
    unittest.main()
