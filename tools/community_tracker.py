#!/usr/bin/env python3
"""Local-first community research tracker for EntryNav1 public repositories.

The tracker only performs read-only GET requests to public GitHub endpoints and
writes state/proposals beneath an ignored private directory. It never posts,
commits, pushes or modifies the knowledge base.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import urllib.parse
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

DEFAULT_SOURCES = [
    "JayJay3071/nbt-android-auto",
    "XanderSDK33/bmw-entrynav1--entrynav-reverse-engineering",
    "SimonRenggli1/entrynav1-carplay",
    "mahmoodali-01/entrynav1-carplay",
]
DEFAULT_STATE_DIR = Path("reports/private/community-tracker")
KB_ROOT = Path("knowledge")
USER_AGENT = "EntryNavLab-Research-Tracker/1.0 (local read-only research)"
DOC_SUFFIXES = (".md", ".markdown", ".txt", ".rst")
STOPWORDS = {
    "this", "that", "with", "from", "have", "will", "would", "could", "should", "about",
    "there", "their", "which", "where", "when", "what", "into", "over", "after", "before",
    "under", "using", "used", "uses", "also", "been", "being", "were", "more", "most",
    "some", "such", "only", "then", "than", "very", "just", "like", "make", "made", "need",
    "here", "does", "done", "your", "they", "them", "these", "those", "http", "https",
    "www", "com", "github", "issue", "issues", "comment", "comments", "pull", "request",
    "readme", "docs", "documentation", "file", "files", "line", "lines", "true", "false",
}
KEYWORD_HINTS = [
    (re.compile(r"\b(?:hmi|hmimain3d|layermanager|libwal2d|libilmclient|tegra2renderer)\b", re.I), "FW-006"),
    (re.compile(r"\b(?:tegra|t20|t30|esoc3|hwel|board|soc|emmc|nand|ram|uart)\b", re.I), "FW-011"),
    (re.compile(r"\b(?:swfl|psdzdata|firmware|upd0?70\d\d|100\.011|130\.026|130\.020|130\.008)\b", re.I), "FW-020"),
    (re.compile(r"\b(?:carplay|iap2|iap|ipod|apple_plugin|bmpi?wap)\b", re.I), "FW-010"),
    (re.compile(r"\b(?:ceconn|devinfo|diagnos|diagnostic|dtc|dlt|device_history)\b", re.I), "FW-014"),
    (re.compile(r"\b(?:tol|teleservice|logbook|tol_export|tol_usb)\b", re.I), "FW-018"),
    (re.compile(r"\b(?:usb|msd|otg|cdc_ncm|ehci|device_attached)\b", re.I), "FW-007"),
    (re.compile(r"\b(?:contactbook|vcard|pia|kml|my?poi|trip)\b", re.I), "FW-016"),
]


class TrackerError(RuntimeError):
    pass


class Fetcher(Protocol):
    def get_json(self, url: str) -> Any: ...
    def get_text(self, url: str) -> str: ...


class PublicOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise TrackerError("redirect refused")


class GitHubFetcher:
    def __init__(self, timeout: int = 25):
        self.exhausted = False
        self.timeout = timeout

    def _request(self, url: str) -> bytes:
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.exhausted:
            raise TrackerError("GitHub quota exhausted")
        target = urllib.parse.urlsplit(url)
        if target.scheme != "https" or target.netloc not in {"api.github.com", "raw.githubusercontent.com"}:
            raise TrackerError("unsupported public endpoint")
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.build_opener(PublicOnly).open(req, timeout=self.timeout) as response:
                if response.status != 200:
                    raise TrackerError(f"unexpected HTTP {response.status} for {url}")
                remaining = response.headers.get("X-RateLimit-Remaining")
                if remaining is not None and int(remaining) <= 0:
                    self.exhausted = True
                body = response.read(8_388_609)
                if len(body) > 8_388_608:
                    raise TrackerError("oversized public response")
                return body
        except urllib.error.HTTPError as exc:
            hint = ""
            if exc.code in (403, 429):
                hint = " (possible GitHub rate limit; retry later)"
            raise TrackerError(f"GitHub GET failed {exc.code} for {url}{hint}") from exc
        except urllib.error.URLError as exc:
            raise TrackerError(f"network error for {url}: {exc.reason}") from exc

    def get_json(self, url: str) -> Any:
        try:
            return json.loads(self._request(url).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise TrackerError(f"invalid JSON from {url}") from exc

    def get_text(self, url: str) -> str:
        try:
            return self._request(url).decode("utf-8", errors="replace")
        except Exception as exc:
            raise TrackerError(f"text GET failed for {url}: {exc}") from exc


def _truncate(text: str | None, limit: int = 4000) -> str:
    if not text:
        return ""
    text = text.strip()
    return text if len(text) <= limit else text[:limit] + " …[truncated]"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _doc_path_allowed(path: str) -> bool:
    lower = path.lower()
    if lower.endswith(DOC_SUFFIXES):
        return True
    base = lower.rsplit("/", 1)[-1]
    return base.startswith("readme")


def collect_snapshot(
    fetcher: Fetcher,
    sources: list[str],
    *,
    max_commits: int = 100,
    max_items: int = 100,
) -> dict[str, Any]:
    snapshot: dict[str, Any] = {"schema": 1, "collected_at": datetime.now(timezone.utc).isoformat(), "sources": {}}
    for full in sources:
        if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", full):
            raise TrackerError(f"invalid repository name: {full}")
        repo = fetcher.get_json(f"https://api.github.com/repos/{full}")
        if repo.get("private"):
            raise TrackerError("public sources only")
        branch = repo.get("default_branch", "main")
        issues_raw = fetcher.get_json(
            f"https://api.github.com/repos/{full}/issues?state=all&sort=updated&direction=desc&per_page={max_items}"
        )
        issues: dict[str, Any] = {}
        for item in issues_raw:
            if "pull_request" in item:
                continue
            body = item.get("body") or ""
            number = str(item.get("number"))
            issues[number] = {
                "number": item.get("number"),
                "title": item.get("title", ""),
                "state": item.get("state", ""),
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
                "body_sha256": _sha(body),
                "body_excerpt": _truncate(body),
                "comments_count": item.get("comments", 0),
                "html_url": item.get("html_url", ""),
                "user": (item.get("user") or {}).get("login", ""),
            }
        comments_raw = fetcher.get_json(
            f"https://api.github.com/repos/{full}/issues/comments?sort=updated&direction=desc&per_page={max_items}"
        )
        comments: dict[str, Any] = {}
        for item in comments_raw:
            body = item.get("body") or ""
            issue_url = item.get("issue_url", "")
            issue_no = issue_url.rstrip("/").rsplit("/", 1)[-1] if issue_url else ""
            comments[str(item.get("id"))] = {
                "id": item.get("id"),
                "issue_number": issue_no,
                "created_at": item.get("created_at"),
                "updated_at": item.get("updated_at"),
                "body_sha256": _sha(body),
                "body_excerpt": _truncate(body),
                "html_url": item.get("html_url", ""),
                "user": (item.get("user") or {}).get("login", ""),
            }
        commits_raw = fetcher.get_json(
            f"https://api.github.com/repos/{full}/commits?per_page={min(max_items, max_commits)}"
        )
        commits: dict[str, Any] = {}
        for item in commits_raw:
            commit = item.get("commit") or {}
            author = commit.get("author") or {}
            message = commit.get("message") or ""
            sha = item.get("sha", "")
            commits[sha] = {
                "sha": sha,
                "date": author.get("date"),
                "message_sha256": _sha(message),
                "message_excerpt": _truncate(message, 1200),
                "html_url": item.get("html_url", ""),
            }
        revision = next(iter(commits), branch)
        tree = fetcher.get_json(f"https://api.github.com/repos/{full}/git/trees/{revision}?recursive=1")
        if tree.get("truncated"):
            raise TrackerError("incomplete documentation tree")
        docs: dict[str, Any] = {}
        for entry in tree.get("tree", []):
            if entry.get("type") != "blob":
                continue
            path = entry.get("path", "")
            if _doc_path_allowed(path):
                docs[path] = {"sha": entry.get("sha", ""), "size": entry.get("size")}
        snapshot["sources"][full] = {
            "repo": {
                "full_name": repo.get("full_name", full),
                "html_url": repo.get("html_url", f"https://github.com/{full}"),
                "description": repo.get("description") or "",
                "default_branch": branch,
                "pushed_at": repo.get("pushed_at"),
                "updated_at": repo.get("updated_at"),
                "archived": bool(repo.get("archived", False)),
                "open_issues_count": repo.get("open_issues_count"),
                "license": (repo.get("license") or {}).get("spdx_id"),
            },
            "revision": revision,
            "issues": issues,
            "comments": comments,
            "commits": commits,
            "docs": docs,
        }
    return snapshot


def _issue_item(full: str, issue: dict[str, Any], change: str) -> dict[str, Any]:
    return {
        "source": full, "kind": "issue", "change": change,
        "item_id": f"issue-{issue.get('number')}", "number": issue.get("number"),
        "title": issue.get("title", ""), "url": issue.get("html_url", ""),
        "updated_at": issue.get("updated_at"),
        "text": "\n".join([issue.get("title") or "", issue.get("body_excerpt") or ""]),
    }


def _comment_item(full: str, comment: dict[str, Any], change: str) -> dict[str, Any]:
    return {
        "source": full, "kind": "comment", "change": change,
        "item_id": f"comment-{comment.get('id')}", "issue_number": comment.get("issue_number"),
        "title": f"comment on issue #{comment.get('issue_number')}",
        "url": comment.get("html_url", ""), "updated_at": comment.get("updated_at"),
        "text": comment.get("body_excerpt", ""),
    }


def _commit_item(full: str, commit: dict[str, Any], change: str) -> dict[str, Any]:
    first = (commit.get("message_excerpt") or "").splitlines()[0] if commit.get("message_excerpt") else ""
    return {
        "source": full, "kind": "commit", "change": change,
        "item_id": f"commit-{commit.get('sha', '')[:12]}", "sha": commit.get("sha"),
        "title": first, "url": commit.get("html_url", ""), "date": commit.get("date"),
        "text": commit.get("message_excerpt", ""),
    }


def _doc_item(full: str, path: str, old_sha: str | None, new_sha: str | None, change: str, content: str = "") -> dict[str, Any]:
    return {
        "source": full, "kind": "docs", "change": change,
        "item_id": f"doc-{path}", "path": path,
        "old_sha": old_sha, "new_sha": new_sha,
        "title": f"{change} documentation {path}", "url": f"https://github.com/{full}/blob/{new_sha or old_sha or 'main'}/{path}",
        "text": "\n".join([path, content[:4000]]),
    }


def diff_snapshots(
    old: dict[str, Any] | None,
    new: dict[str, Any],
    fetcher: Fetcher | None = None,
    *,
    baseline_analysis: bool = True,
    max_docs_fetch: int = 8,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (changed items, baseline items for review)."""
    changes: list[dict[str, Any]] = []
    baseline: list[dict[str, Any]] = []
    old_sources = (old or {}).get("sources", {})
    for full, data in new.get("sources", {}).items():
        prev = old_sources.get(full)
        if old is None or prev is None:
            # First observation of this source: analyze a bounded relevance subset as baseline.
            if baseline_analysis:
                for issue in sorted(data.get("issues", {}).values(), key=lambda x: x.get("updated_at") or "", reverse=True)[:25]:
                    baseline.append(_issue_item(full, issue, "baseline"))
                for comment in sorted(data.get("comments", {}).values(), key=lambda x: x.get("updated_at") or "", reverse=True)[:40]:
                    baseline.append(_comment_item(full, comment, "baseline"))
                for commit in list(data.get("commits", {}).values())[:15]:
                    baseline.append(_commit_item(full, commit, "baseline"))
            continue
        old_repo = prev.get("repo", {})
        new_repo = data.get("repo", {})
        for key in ("default_branch", "archived", "description", "license", "pushed_at"):
            if old_repo.get(key) != new_repo.get(key):
                changes.append({"source": full, "kind": "repo", "change": "updated", "item_id": f"repo-{key}",
                                "title": f"repository metadata changed: {key}", "url": new_repo.get("html_url", ""),
                                "text": f"{key}: {old_repo.get(key)!r} -> {new_repo.get(key)!r}"})
        old_issues = prev.get("issues", {})
        for number, issue in data.get("issues", {}).items():
            before = old_issues.get(number)
            if before is None:
                changes.append(_issue_item(full, issue, "new"))
            elif (before.get("updated_at") != issue.get("updated_at") or
                  before.get("body_sha256") != issue.get("body_sha256") or
                  before.get("state") != issue.get("state") or
                  before.get("title") != issue.get("title")):
                changes.append(_issue_item(full, issue, "updated"))
        old_comments = prev.get("comments", {})
        for cid, comment in data.get("comments", {}).items():
            before = old_comments.get(cid)
            if before is None:
                changes.append(_comment_item(full, comment, "new"))
            elif (before.get("updated_at") != comment.get("updated_at") or
                  before.get("body_sha256") != comment.get("body_sha256")):
                changes.append(_comment_item(full, comment, "updated"))
        old_commits = prev.get("commits", {})
        for sha, commit in data.get("commits", {}).items():
            if sha not in old_commits:
                changes.append(_commit_item(full, commit, "new"))
        old_docs = prev.get("docs", {})
        new_docs = data.get("docs", {})
        doc_changes: list[tuple[str, str | None, str | None, str]] = []
        for path, meta in new_docs.items():
            before = old_docs.get(path)
            if before is None:
                doc_changes.append((path, None, meta.get("sha"), "new"))
            elif before.get("sha") != meta.get("sha"):
                doc_changes.append((path, before.get("sha"), meta.get("sha"), "updated"))
        for path, before in old_docs.items():
            if path not in new_docs:
                doc_changes.append((path, before.get("sha"), None, "removed"))
        for path, old_sha, new_sha, change in doc_changes:
            ref = data.get("revision") or data["repo"]["default_branch"]
            content = ""
            if fetcher is not None and new_sha and change != "removed" and len([x for x in doc_changes if x[3] != "removed"]) <= max_docs_fetch:
                # raw.githubusercontent does not consume the GitHub API quota.
                try:
                    content = fetcher.get_text(f"https://raw.githubusercontent.com/{full}/{ref}/{urllib.parse.quote(path)}")
                except TrackerError:
                    # Do not advance the baseline on a failed document fetch.
                    raise
            item = _doc_item(full, path, old_sha, new_sha, change, content)
            revision = ref if new_sha else prev.get("revision")
            item["url"] = f"https://github.com/{full}/blob/{revision}/{urllib.parse.quote(path)}" if revision else ""
            item["content_available"] = bool(content)
            changes.append(item)
    return changes, baseline


def load_kb_findings(root: Path = KB_ROOT) -> list[dict[str, Any]]:
    rows = []
    path = root / "findings.jsonl"
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _tokens(text: str) -> set[str]:
    out = set()
    for raw in re.findall(r"[A-Za-z0-9_./+-]{3,}", text.lower()):
        for part in re.split(r"[^a-z0-9]+", raw):
            if len(part) >= 4 and part not in STOPWORDS and not part.isdigit():
                out.add(part)
        if len(raw) >= 4 and raw not in STOPWORDS:
            out.add(raw)
    return out


def match_item(item: dict[str, Any], findings: list[dict[str, Any]]) -> dict[str, Any]:
    text = " ".join(str(item.get(k, "")) for k in ("title", "text", "path", "sha"))
    toks = _tokens(text)
    scored = []
    for f in findings:
        ftoks = _tokens(" ".join(str(f.get(k, "")) for k in ("title", "claim", "observation", "interpretation", "area")))
        shared = sorted(toks & ftoks)
        if shared:
            scored.append((len(shared), f["id"], shared[:10]))
    scored.sort(key=lambda x: (-x[0], x[1]))
    matched = [{"finding_id": fid, "score": score, "shared_terms": shared} for score, fid, shared in scored[:3] if score >= 2]
    hinted = []
    for pattern, fid in KEYWORD_HINTS:
        if pattern.search(text):
            hinted.append(fid)
    if not matched:
        for fid in hinted[:3]:
            matched.append({"finding_id": fid, "score": 0, "shared_terms": [], "keyword_hint": True})
    if matched:
        action = f"compare {item.get('kind')} from {item.get('source')} against {', '.join(m['finding_id'] for m in matched)}; consider new FW finding or conflict update"
    elif hinted:
        action = f"review keyword hint against {', '.join(hinted)}"
    else:
        action = "no direct KB match; triage manually"
    return {"matched_findings": matched, "keyword_hints": hinted, "suggested_action": action}


def build_proposals(
    changes: list[dict[str, Any]],
    baseline: list[dict[str, Any]],
    findings: list[dict[str, Any]],
    *,
    max_baseline_proposals: int = 25,
) -> list[dict[str, Any]]:
    proposals: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(item: dict[str, Any], baseline_mode: bool) -> None:
        m = match_item(item, findings)
        if baseline_mode and not m["matched_findings"]:
            return
        key = (item["source"], item["kind"], item["item_id"])
        if key in seen:
            return
        seen.add(key)
        proposals.append({
            "source": item["source"], "kind": item["kind"], "change": item.get("change", "observed"),
            "item_id": item["item_id"], "title": item["title"], "url": item.get("url", ""),
            "evidence": "REPORTED", "excerpt": _truncate(item.get("text", ""), 500),
            "matched_findings": m["matched_findings"], "keyword_hints": m["keyword_hints"],
            "suggested_action": m["suggested_action"],
            "requires_human_review": True,
            "auto_publish": False,
        })

    for item in changes:
        add(item, False)
    ranked: list[tuple[int, str, dict[str, Any], dict[str, Any]]] = []
    for item in baseline:
        m = match_item(item, findings)
        if not m["matched_findings"]:
            continue
        score = max((x.get("score", 0) for x in m["matched_findings"]), default=0)
        if score < 3 and not m["keyword_hints"]:
            continue
        ranked.append((score + 2 * len(m["keyword_hints"]), item.get("updated_at") or item.get("date") or "", item, m))
    # Highest relevance first, then most recent timestamp.
    ranked.sort(key=lambda x: (x[2]["source"], x[2]["kind"], x[2]["item_id"]))
    ranked.sort(key=lambda x: (x[0], x[1]), reverse=True)
    for _, _, item, m in ranked[:max_baseline_proposals]:
        key = (item["source"], item["kind"], item["item_id"])
        if key in seen:
            continue
        seen.add(key)
        proposals.append({
            "source": item["source"], "kind": item["kind"], "change": item.get("change", "baseline"),
            "item_id": item["item_id"], "title": item["title"], "url": item.get("url", ""),
            "evidence": "REPORTED", "excerpt": _truncate(item.get("text", ""), 500),
            "matched_findings": m["matched_findings"], "keyword_hints": m["keyword_hints"],
            "suggested_action": m["suggested_action"], "requires_human_review": True, "auto_publish": False,
        })
    return proposals


def render_proposals_markdown(proposals: list[dict[str, Any]], *, baseline: bool, generated_at: str) -> str:
    lines = [
        "# Community Research Tracker – lokale Review-Vorschläge",
        "",
        f"Erzeugt: {generated_at} · Baseline: {str(baseline).lower()} · Vorschläge: {len(proposals)}",
        "",
        "Diese Datei ist privat und wird nicht automatisch veröffentlicht. Keine Commits, Pushes oder Posts.",
        "",
        "| Quelle | Art | Änderung | Item | Titel | Evidenz | Vorschlag | Auto-Publish |",
        "|---|---|---|---|---|---|---|---|",
    ]
    def safe(value):
        return html.escape(str(value)).replace("[", "&#91;").replace("\n", " ").replace("\r", " ")

    for p in proposals:
        lines.append("| " + " | ".join(safe(x).replace("|", "\\|").replace("\n", " ") for x in [
            p["source"], p["kind"], p["change"], p["item_id"], p["title"], p["evidence"],
            p["suggested_action"], str(p["auto_publish"]).lower()]) + " |")
    lines.append("")
    if proposals:
        lines.append("## Ausschnitte")
        lines.append("")
        for p in proposals:
            lines.append(f"### {p['source']} · {p['kind']} · {p['change']} · {safe(p['item_id'])}")
            lines.append("")
            lines.append(f"- URL: {safe(p['url'])}")
            lines.append(f"- Match: {', '.join(m['finding_id'] for m in p['matched_findings']) or 'kein direkter Treffer'}")
            lines.append(f"- Aktion: {p['suggested_action']}")
            lines.append(f"- Ausschnitt: {safe(p['excerpt'][:300])}")
            lines.append("")
    return "\n".join(lines)


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def update_tracker(
    fetcher: Fetcher,
    *,
    sources: list[str],
    state_dir: Path = DEFAULT_STATE_DIR,
    kb_root: Path = KB_ROOT,
    dry_run: bool = False,
    baseline_analysis: bool = True,
    max_commits: int = 100,
    max_items: int = 100,
    max_baseline_proposals: int = 25,
) -> dict[str, Any]:
    state_path = state_dir / "state.json"
    old = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else None
    new = collect_snapshot(fetcher, sources, max_commits=max_commits, max_items=max_items)
    changes, baseline = diff_snapshots(old, new, fetcher, baseline_analysis=baseline_analysis)
    findings = load_kb_findings(kb_root)
    proposals = build_proposals(changes, baseline, findings, max_baseline_proposals=max_baseline_proposals)
    result = {
        "schema": 1,
        "generated_at": new["collected_at"],
        "baseline": old is None,
        "sources": sources,
        "change_counts": {
            "repo": sum(1 for x in changes if x["kind"] == "repo"),
            "issue": sum(1 for x in changes if x["kind"] == "issue"),
            "comment": sum(1 for x in changes if x["kind"] == "comment"),
            "commit": sum(1 for x in changes if x["kind"] == "commit"),
            "docs": sum(1 for x in changes if x["kind"] == "docs"),
        },
        "proposal_count": len(proposals),
        "proposals": proposals,
        "auto_publish": False,
        "network_methods": ["GET"],
    }
    if not dry_run:
        if old is not None:
            snapshot = state_dir / "snapshots" / _sha(json.dumps(old, sort_keys=True))
            snapshot.mkdir(parents=True, exist_ok=True)
            _write_json(snapshot / "state.json", old)
            prior = state_dir / "review-proposals.json"
            if prior.exists():
                _write_json(snapshot / "review-proposals.json", json.loads(prior.read_text()))
        _write_json(state_path, new)
        _write_json(state_dir / "review-proposals.json", result)
        md = render_proposals_markdown(proposals, baseline=new.get("sources") and old is None, generated_at=new["collected_at"])
        (state_dir / "review-proposals.md").write_text(md, encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local EntryNav1 community research tracker (read-only public GETs)")
    parser.add_argument("--source", action="append", help="owner/repo; repeatable (defaults to four verified EntryNav1 sources)")
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR)
    parser.add_argument("--kb-root", type=Path, default=KB_ROOT)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-baseline-analysis", action="store_true")
    parser.add_argument("--timeout", type=int, default=25)
    parser.add_argument("--max-baseline-proposals", type=int, default=25)
    args = parser.parse_args(argv)
    if not args.state_dir.resolve().is_relative_to(Path("reports/private").resolve()):
        parser.error("state must remain under reports/private")
    fetcher = GitHubFetcher(timeout=args.timeout)
    sources = args.source or DEFAULT_SOURCES
    try:
        result = update_tracker(
            fetcher, sources=sources, state_dir=args.state_dir, kb_root=args.kb_root,
            dry_run=args.dry_run, baseline_analysis=not args.no_baseline_analysis,
            max_baseline_proposals=args.max_baseline_proposals,
        )
    except TrackerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({
        "baseline": result["baseline"],
        "change_counts": result["change_counts"],
        "proposal_count": result["proposal_count"],
        "dry_run": args.dry_run,
        "state_dir": str(args.state_dir),
        "auto_publish": False,
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
