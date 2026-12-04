"""Configuration loader for interests JSON and .env/environment variables."""

from __future__ import annotations

import json
import os
from pathlib import Path

from .models import AppConfig, InterestTrack


def load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from a .env file without overriding existing env vars."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _split_csv(raw: str) -> list[str]:
    return [part.strip() for part in raw.split(",") if part.strip()]


def load_config(config_path: Path, env_path: Path | None = None) -> AppConfig:
    """Load AppConfig from JSON file and environment variables."""
    if env_path is not None:
        load_dotenv(env_path)

    raw_data = json.loads(config_path.read_text(encoding="utf-8"))
    tracks = [
        InterestTrack(
            id=item["id"],
            name=item["name"],
            description=item.get("description", ""),
            keywords=item.get("keywords", []),
            topics=item.get("topics", []),
            languages=item.get("languages", []),
            min_stars=int(item.get("min_stars", 50)),
            lookback_days=int(item.get("lookback_days", 14)),
            quota=int(item.get("quota", 3)),
            weight=float(item.get("weight", 1.0)),
            exclude_keywords=item.get("exclude_keywords", []),
        )
        for item in raw_data.get("tracks", [])
    ]

    channels_raw = os.environ.get("WECHAT_CHANNELS", "serverchan")
    channels = [c.lower() for c in _split_csv(channels_raw)] or ["serverchan"]

    return AppConfig(
        daily_limit=int(raw_data.get("daily_limit", 10)),
        cooldown_days=int(raw_data.get("cooldown_days", 14)),
        fetch_trending=bool(raw_data.get("fetch_trending", True)),
        trending_since=str(raw_data.get("trending_since", "daily")),
        trending_languages=list(raw_data.get("trending_languages", ["", "python", "typescript"])),
        global_exclude_keywords=list(raw_data.get("global_exclude_keywords", [])),
        tracks=tracks,
        github_token=os.environ.get("GITHUB_TOKEN", "").strip(),
        llm_api_key=os.environ.get("LLM_API_KEY", "").strip(),
        llm_base_url=os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1").strip().rstrip("/"),
        llm_model=os.environ.get("LLM_MODEL", "deepseek-chat").strip(),
        wechat_channels=channels,
        serverchan_sendkey=os.environ.get("SERVERCHAN_SENDKEY", "").strip(),
        pushplus_token=os.environ.get("PUSHPLUS_TOKEN", "").strip(),
        wxpusher_app_token=os.environ.get("WXPUSHER_APP_TOKEN", "").strip(),
        wxpusher_uids=_split_csv(os.environ.get("WXPUSHER_UIDS", "")),
        wecom_webhook_url=os.environ.get("WECOM_WEBHOOK_URL", "").strip(),
        pages_base_url=os.environ.get("PAGES_BASE_URL", "").strip().rstrip("/"),
    )
