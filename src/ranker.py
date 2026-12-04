"""Filtering, deduplication, interest matching, and ranking."""

from __future__ import annotations

import math
from datetime import datetime, timezone

from .models import AppConfig, InterestTrack, RepoCandidate


def _parse_iso_dt(value: str) -> datetime | None:
    if not value:
        return None
    try:
        normalized = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _contains_any(text: str, terms: list[str]) -> list[str]:
    lowered = text.lower()
    return [term for term in terms if term and term.lower() in lowered]


def is_in_cooldown(
    full_name: str,
    history: dict[str, str],
    cooldown_days: int,
    now: datetime | None = None,
) -> bool:
    """Return True if repo was already pushed within cooldown_days."""
    last_seen_raw = history.get(full_name)
    if not last_seen_raw:
        return False
    last_seen = _parse_iso_dt(last_seen_raw)
    if last_seen is None:
        return False
    ref = now or datetime.now(timezone.utc)
    return (ref - last_seen).total_seconds() < cooldown_days * 86400


def _match_track(
    repo: RepoCandidate,
    tracks: list[InterestTrack],
) -> tuple[InterestTrack | None, float]:
    """Find the best matching track and keyword/topic/language affinity bonus."""
    search_blob = " ".join(
        [repo.full_name, repo.description, " ".join(repo.topics), repo.language]
    ).lower()
    repo_topics = {t.lower() for t in repo.topics}
    repo_lang = repo.language.lower()

    best_track: InterestTrack | None = None
    best_affinity = -1.0

    for track in tracks:
        if _contains_any(search_blob, track.exclude_keywords):
            continue

        kw_hits = len(_contains_any(search_blob, track.keywords))
        topic_hits = sum(1 for t in track.topics if t.lower() in repo_topics)
        lang_hit = 1 if any(lang.lower() == repo_lang for lang in track.languages) else 0

        # Require at least one signal (or an explicit track tag from fetcher)
        explicit_source = f"search:{track.id}" in repo.sources
        if kw_hits == 0 and topic_hits == 0 and not explicit_source:
            continue

        affinity = kw_hits * 2.5 + topic_hits * 3.0 + lang_hit * 1.5
        if explicit_source:
            affinity += 1.5
        affinity *= track.weight

        if affinity > best_affinity:
            best_affinity = affinity
            best_track = track

    return best_track, max(best_affinity, 0.0)


def score_candidate(
    repo: RepoCandidate,
    affinity: float,
    now: datetime | None = None,
) -> float:
    """Compute hotness + interest composite score."""
    ref = now or datetime.now(timezone.utc)

    # Star magnitude (log-scaled so huge legacy repos don't dominate)
    star_score = math.log10(max(repo.stars, 1) + 1) * 4.0

    # Star velocity (stars per day since creation, capped to avoid div-by-zero distortion)
    created_dt = _parse_iso_dt(repo.created_at)
    velocity_score = 0.0
    if created_dt is not None:
        age_days = max((ref - created_dt).total_seconds() / 86400.0, 1.0)
        stars_per_day = repo.stars / age_days
        velocity_score = math.log10(stars_per_day + 1.0) * 5.0

    # Daily trending stars bonus
    trending_score = 0.0
    if "trending" in repo.sources:
        trending_score += 5.0
    if repo.stars_today > 0:
        trending_score += math.log10(repo.stars_today + 1.0) * 4.0

    # Recency bonus for active commits
    recency_score = 0.0
    pushed_dt = _parse_iso_dt(repo.pushed_at)
    if pushed_dt is not None:
        days_since_push = max((ref - pushed_dt).total_seconds() / 86400.0, 0.0)
        if days_since_push <= 3:
            recency_score = 3.0
        elif days_since_push <= 7:
            recency_score = 1.5

    return round(star_score + velocity_score + trending_score + recency_score + affinity, 2)


def select_daily_repos(
    candidates: list[RepoCandidate],
    config: AppConfig,
    history: dict[str, str],
    limit: int | None = None,
    now: datetime | None = None,
) -> list[RepoCandidate]:
    """Filter, score, and select a balanced daily list respecting track quotas."""
    target_limit = limit or config.daily_limit
    ref = now or datetime.now(timezone.utc)

    scored: list[RepoCandidate] = []
    for repo in candidates:
        blob = f"{repo.full_name} {repo.description} {' '.join(repo.topics)}"
        if _contains_any(blob, config.global_exclude_keywords):
            continue
        if is_in_cooldown(repo.full_name, history, config.cooldown_days, now=ref):
            continue

        track, affinity = _match_track(repo, config.tracks)
        if track is None:
            # Allow high-momentum general trending repos into a general bucket
            if "trending" not in repo.sources or (repo.stars < 100 and repo.stars_today < 50):
                continue
            repo.matched_track_id = "trending-general"
            repo.matched_track_name = "全站热榜"
            repo.score = score_candidate(repo, affinity=1.0, now=ref)
        else:
            if repo.stars < track.min_stars and "trending" not in repo.sources:
                continue
            repo.matched_track_id = track.id
            repo.matched_track_name = track.name
            repo.score = score_candidate(repo, affinity=affinity, now=ref)

        scored.append(repo)

    scored.sort(key=lambda r: (r.score, r.stars_today, r.stars), reverse=True)

    quotas = {t.id: t.quota for t in config.tracks}
    quotas["trending-general"] = 2

    selected: list[RepoCandidate] = []
    used_names: set[str] = set()
    track_counts: dict[str, int] = {}

    # First pass: respect per-track quotas
    for repo in scored:
        if len(selected) >= target_limit:
            break
        tid = repo.matched_track_id
        if track_counts.get(tid, 0) >= quotas.get(tid, 2):
            continue
        selected.append(repo)
        used_names.add(repo.full_name)
        track_counts[tid] = track_counts.get(tid, 0) + 1

    # Second pass: backfill remaining slots if some tracks had fewer matches
    if len(selected) < target_limit:
        for repo in scored:
            if len(selected) >= target_limit:
                break
            if repo.full_name in used_names:
                continue
            selected.append(repo)
            used_names.add(repo.full_name)

    return selected
