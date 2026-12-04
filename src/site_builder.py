"""Generate Markdown archive and static JSON data files for GitHub Pages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import DailyDigest
from .wechat_notifier import format_digest_markdown


def write_static_site_data(
    digest: DailyDigest,
    docs_dir: Path,
    *,
    pages_base_url: str = "",
    max_archive_days: int = 90,
) -> dict[str, Path]:
    """Write latest.json, per-day JSON/Markdown archive, and archive index under docs/."""
    data_dir = docs_dir / "data"
    daily_json_dir = data_dir / "digests"
    daily_md_dir = docs_dir / "digests"
    data_dir.mkdir(parents=True, exist_ok=True)
    daily_json_dir.mkdir(parents=True, exist_ok=True)
    daily_md_dir.mkdir(parents=True, exist_ok=True)

    payload = digest.to_dict()
    latest_path = data_dir / "latest.json"
    latest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    day_json_path = daily_json_dir / f"{digest.date}.json"
    day_json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    day_md_path = daily_md_dir / f"{digest.date}.md"
    day_md_path.write_text(
        format_digest_markdown(digest, pages_base_url=pages_base_url),
        encoding="utf-8",
    )

    archive_path = data_dir / "archive.json"
    existing_entries: list[dict[str, Any]] = []
    if archive_path.exists():
        try:
            loaded = json.loads(archive_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                existing_entries = loaded
        except json.JSONDecodeError:
            existing_entries = []

    tracks = sorted({item.track_name for item in digest.items})
    new_entry = {
        "date": digest.date,
        "count": len(digest.items),
        "ai_enabled": digest.ai_enabled,
        "tracks": tracks,
        "json_path": f"data/digests/{digest.date}.json",
        "md_path": f"digests/{digest.date}.md",
    }

    merged = [entry for entry in existing_entries if entry.get("date") != digest.date]
    merged.append(new_entry)
    merged.sort(key=lambda e: str(e.get("date", "")), reverse=True)
    merged = merged[:max_archive_days]

    archive_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "latest_json": latest_path,
        "day_json": day_json_path,
        "day_md": day_md_path,
        "archive_json": archive_path,
    }
