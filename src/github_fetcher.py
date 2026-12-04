"""Fetch hot/trending GitHub repositories and README contents."""

from __future__ import annotations

import base64
import re
import urllib.parse
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Any

from .http_utils import HttpRequestError, request_json, request_text
from .models import AppConfig, InterestTrack, RepoCandidate

GITHUB_API_BASE = "https://api.github.com"


def _github_headers(token: str) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _parse_count(text: str) -> int:
    digits = re.sub(r"[^\d]", "", text)
    return int(digits) if digits else 0


class _TrendingHTMLParser(HTMLParser):
    """Lightweight parser for GitHub Trending article.Box-row cards."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict[str, str]] = []
        self._in_article = False
        self._article_depth = 0
        self._capture_target: str | None = None
        self._current_href = ""
        self._buf: list[str] = []
        self._row: dict[str, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        cls = attr_map.get("class") or ""

        if tag == "article" and "Box-row" in cls:
            self._in_article = True
            self._article_depth = 1
            self._row = {"full_name": "", "description": "", "language": "", "stars": "", "forks": "", "stars_today": ""}
            return

        if not self._in_article:
            return

        self._article_depth += 1

        if tag == "h2":
            self._capture_target = "h2"
            self._buf = []
        elif tag == "a" and self._capture_target == "h2":
            self._current_href = attr_map.get("href") or ""
        elif tag == "p" and not self._row["description"]:
            self._capture_target = "desc"
            self._buf = []
        elif tag == "span" and attr_map.get("itemprop") == "programmingLanguage":
            self._capture_target = "lang"
            self._buf = []
        elif tag == "a":
            href = attr_map.get("href") or ""
            if href.endswith("/stargazers"):
                self._capture_target = "stars"
                self._buf = []
            elif href.endswith("/forks"):
                self._capture_target = "forks"
                self._buf = []
        elif tag == "span" and "float-sm-right" in cls:
            self._capture_target = "stars_today"
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._in_article and self._capture_target:
            self._buf.append(data)

    def handle_endtag(self, tag: str) -> None:
        if not self._in_article:
            return

        if tag == "h2" and self._capture_target == "h2":
            href_name = self._current_href.strip("/").strip()
            text_name = re.sub(r"\s+", "", "".join(self._buf))
            self._row["full_name"] = href_name or text_name
            self._capture_target = None
        elif tag == "p" and self._capture_target == "desc":
            self._row["description"] = " ".join("".join(self._buf).split())
            self._capture_target = None
        elif tag == "span" and self._capture_target == "lang":
            self._row["language"] = "".join(self._buf).strip()
            self._capture_target = None
        elif tag == "a" and self._capture_target in {"stars", "forks"}:
            self._row[self._capture_target] = "".join(self._buf).strip()
            self._capture_target = None
        elif tag == "span" and self._capture_target == "stars_today":
            self._row["stars_today"] = "".join(self._buf).strip()
            self._capture_target = None

        self._article_depth -= 1
        if tag == "article" and self._article_depth <= 0:
            if "/" in self._row.get("full_name", ""):
                self.rows.append(self._row)
            self._in_article = False
            self._capture_target = None


def parse_trending_html(html: str) -> list[RepoCandidate]:
    """Parse GitHub Trending HTML into RepoCandidate items."""
    parser = _TrendingHTMLParser()
    parser.feed(html)
    results: list[RepoCandidate] = []
    for row in parser.rows:
        full_name = row["full_name"].strip("/")
        results.append(
            RepoCandidate(
                full_name=full_name,
                html_url=f"https://github.com/{full_name}",
                description=row.get("description", ""),
                language=row.get("language", ""),
                stars=_parse_count(row.get("stars", "")),
                forks=_parse_count(row.get("forks", "")),
                stars_today=_parse_count(row.get("stars_today", "")),
                sources=["trending"],
            )
        )
    return results


def _merge_candidate(pool: dict[str, RepoCandidate], item: RepoCandidate) -> None:
    existing = pool.get(item.full_name)
    if existing is None:
        pool[item.full_name] = item
        return

    for src in item.sources:
        if src not in existing.sources:
            existing.sources.append(src)
    if not existing.description and item.description:
        existing.description = item.description
    if not existing.language and item.language:
        existing.language = item.language
    existing.stars = max(existing.stars, item.stars)
    existing.forks = max(existing.forks, item.forks)
    existing.stars_today = max(existing.stars_today, item.stars_today)
    if not existing.created_at and item.created_at:
        existing.created_at = item.created_at
    if not existing.pushed_at and item.pushed_at:
        existing.pushed_at = item.pushed_at
    if item.topics:
        merged_topics = list(dict.fromkeys([*existing.topics, *item.topics]))
        existing.topics = merged_topics


def _candidate_from_api_item(item: dict[str, Any], source: str) -> RepoCandidate:
    return RepoCandidate(
        full_name=item["full_name"],
        html_url=item["html_url"],
        description=item.get("description") or "",
        language=item.get("language") or "",
        stars=int(item.get("stargazers_count") or 0),
        forks=int(item.get("forks_count") or 0),
        topics=list(item.get("topics") or []),
        created_at=item.get("created_at") or "",
        pushed_at=item.get("pushed_at") or "",
        sources=[source],
    )


def _build_track_queries(track: InterestTrack, now: datetime) -> list[str]:
    """Build parenthesis-free GitHub Search API queries for reliable niche recall."""
    cutoff = (now - timedelta(days=track.lookback_days)).strftime("%Y-%m-%d")
    qualifiers = f"stars:>={track.min_stars} pushed:>={cutoff} archived:false fork:false"

    queries: list[str] = []
    for kw in track.keywords[:2]:
        term = f'"{kw}"' if " " in kw or "-" in kw else kw
        queries.append(f"{term} {qualifiers}")

    for topic in track.topics[:1]:
        clean_topic = topic.strip().lower()
        if clean_topic:
            queries.append(f"topic:{clean_topic} {qualifiers}")

    return queries or [qualifiers]


def fetch_candidates(config: AppConfig, now: datetime | None = None) -> list[RepoCandidate]:
    """Collect candidate repositories from GitHub Search API and GitHub Trending."""
    ref = now or datetime.now(timezone.utc)
    pool: dict[str, RepoCandidate] = {}
    headers = _github_headers(config.github_token)

    # 1) GitHub Search API per configured interest track (multi-query, no broken OR parens)
    for track in config.tracks:
        for query in _build_track_queries(track, ref):
            encoded = urllib.parse.urlencode(
                {"q": query, "sort": "stars", "order": "desc", "per_page": 10}
            )
            url = f"{GITHUB_API_BASE}/search/repositories?{encoded}"
            try:
                data = request_json(url, headers=headers)
                for item in data.get("items", []):
                    if item.get("archived") or item.get("fork"):
                        continue
                    _merge_candidate(pool, _candidate_from_api_item(item, f"search:{track.id}"))
            except HttpRequestError as exc:
                print(f"[warn] GitHub Search failed for track '{track.id}' ({query}): {exc}")

    # 2) GitHub Trending pages (daily rising stars)
    if config.fetch_trending:
        for lang in config.trending_languages:
            lang_path = f"/{urllib.parse.quote(lang)}" if lang else ""
            url = f"https://github.com/trending{lang_path}?since={config.trending_since}"
            try:
                html = request_text(url, headers={"Accept-Language": "en-US,en;q=0.9"})
                for cand in parse_trending_html(html):
                    _merge_candidate(pool, cand)
            except HttpRequestError as exc:
                print(f"[warn] GitHub Trending fetch failed for '{lang or 'all'}': {exc}")

    return list(pool.values())


def enrich_and_fetch_readme(repo: RepoCandidate, token: str) -> None:
    """Fetch missing repo metadata and README markdown for a selected candidate."""
    headers = _github_headers(token)

    if not repo.created_at or not repo.topics:
        try:
            meta = request_json(f"{GITHUB_API_BASE}/repos/{repo.full_name}", headers=headers)
            repo.description = repo.description or meta.get("description") or ""
            repo.language = repo.language or meta.get("language") or ""
            repo.stars = max(repo.stars, int(meta.get("stargazers_count") or 0))
            repo.forks = max(repo.forks, int(meta.get("forks_count") or 0))
            repo.topics = list(dict.fromkeys([*repo.topics, *(meta.get("topics") or [])]))
            repo.created_at = repo.created_at or meta.get("created_at") or ""
            repo.pushed_at = repo.pushed_at or meta.get("pushed_at") or ""
        except HttpRequestError as exc:
            print(f"[warn] Metadata enrich failed for {repo.full_name}: {exc}")

    try:
        readme_data = request_json(f"{GITHUB_API_BASE}/repos/{repo.full_name}/readme", headers=headers)
        encoded = readme_data.get("content", "")
        if encoded:
            raw_bytes = base64.b64decode(encoded)
            repo.readme_text = raw_bytes.decode("utf-8", errors="replace")[:12000]
    except HttpRequestError as exc:
        print(f"[warn] README fetch failed for {repo.full_name}: {exc}")
