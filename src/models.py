"""Data models for GitHub Quick Read."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class InterestTrack:
    """User-defined interest track for repo discovery and scoring."""

    id: str
    name: str
    description: str = ""
    keywords: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    min_stars: int = 50
    lookback_days: int = 14
    quota: int = 3
    weight: float = 1.0
    exclude_keywords: list[str] = field(default_factory=list)


@dataclass
class AppConfig:
    """Top-level configuration loaded from config/interests.json and environment."""

    daily_limit: int = 10
    cooldown_days: int = 14
    fetch_trending: bool = True
    trending_since: str = "daily"
    trending_languages: list[str] = field(default_factory=lambda: ["", "python", "typescript"])
    global_exclude_keywords: list[str] = field(default_factory=list)
    tracks: list[InterestTrack] = field(default_factory=list)

    # Runtime settings from environment variables
    github_token: str = ""
    llm_api_key: str = ""
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_model: str = "deepseek-chat"
    wechat_channels: list[str] = field(default_factory=lambda: ["serverchan"])
    serverchan_sendkey: str = ""
    pushplus_token: str = ""
    wxpusher_app_token: str = ""
    wxpusher_uids: list[str] = field(default_factory=list)
    wecom_webhook_url: str = ""
    pages_base_url: str = ""


@dataclass
class RepoCandidate:
    """A candidate GitHub repository discovered via Search API or Trending."""

    full_name: str
    html_url: str
    description: str = ""
    language: str = ""
    stars: int = 0
    forks: int = 0
    stars_today: int = 0
    topics: list[str] = field(default_factory=list)
    created_at: str = ""
    pushed_at: str = ""
    sources: list[str] = field(default_factory=list)
    matched_track_id: str = ""
    matched_track_name: str = ""
    score: float = 0.0
    readme_text: str = ""


@dataclass
class QuickReadItem:
    """Summarized repository entry ready for WeChat push and GitHub Pages."""

    full_name: str
    html_url: str
    track_id: str
    track_name: str
    language: str
    stars: int
    stars_today: int
    forks: int
    score: float
    summary_mode: str  # "ai" or "rule"
    one_liner: str
    highlights: list[str] = field(default_factory=list)
    use_cases: str = ""
    quick_start: str = ""
    reason: str = ""
    topics: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class DailyDigest:
    """Complete daily digest payload."""

    date: str
    generated_at: str
    total_candidates: int
    ai_enabled: bool
    items: list[QuickReadItem] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date,
            "generated_at": self.generated_at,
            "total_candidates": self.total_candidates,
            "ai_enabled": self.ai_enabled,
            "items": [item.to_dict() for item in self.items],
        }
