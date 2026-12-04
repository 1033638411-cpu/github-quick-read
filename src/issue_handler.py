"""Parse GitHub Issue Forms to update config/interests.json and notify WeChat."""

from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

from .config import load_config
from .http_utils import HttpRequestError, request_json
from .wechat_notifier import _push_pushplus, _push_serverchan, _push_wecom, _push_wxpusher

GITHUB_API_BASE = "https://api.github.com"


def parse_issue_form(body: str) -> dict[str, str]:
    """Parse GitHub Issue Form markdown (`### Heading\\n\\nValue`) into a dict."""
    sections: dict[str, str] = {}
    current_key: str | None = None
    buf: list[str] = []

    for line in (body or "").splitlines():
        heading = re.match(r"^###\s+(.+?)\s*$", line)
        if heading:
            if current_key is not None:
                val = "\n".join(buf).strip()
                sections[current_key] = "" if val == "_No response_" else val
            current_key = heading.group(1)
            buf = []
        elif current_key is not None:
            buf.append(line)

    if current_key is not None:
        val = "\n".join(buf).strip()
        sections[current_key] = "" if val == "_No response_" else val

    return sections


def _split_terms(raw: str) -> list[str]:
    parts = re.split(r"[,，、\n]+", raw or "")
    return [p.strip() for p in parts if p.strip()]


def _slugify(name: str, existing_ids: set[str]) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not base:
        base = "custom-track"
    slug = base
    idx = 2
    while slug in existing_ids:
        slug = f"{base}-{idx}"
        idx += 1
    return slug


def _find_track(tracks: list[dict[str, Any]], query: str) -> dict[str, Any] | None:
    q = query.strip().lower()
    if not q:
        return None
    for track in tracks:
        if track.get("id", "").lower() == q or track.get("name", "").lower() == q:
            return track
    for track in tracks:
        if q in track.get("name", "").lower() or q in track.get("id", "").lower():
            return track
    return None


def apply_interest_update(
    config_data: dict[str, Any],
    fields: dict[str, str],
) -> tuple[dict[str, Any], list[str], bool]:
    """Apply parsed Issue Form fields onto interests.json dict.

    Returns (updated_data, change_messages, trigger_now).
    """
    action = fields.get("操作类型", "")
    track_input = fields.get("目标赛道（已有赛道名/ID 或新赛道名称）", "").strip()
    keywords = _split_terms(fields.get("关键词 / 屏蔽词（逗号分隔）", ""))
    languages = _split_terms(fields.get("编程语言（可选，逗号分隔）", ""))
    limit_raw = fields.get("每日推送条数（可选，1~20）", "").strip()
    trigger_raw = fields.get("更新后立即推送一次？", "")
    trigger_now = trigger_raw.startswith("是")

    tracks: list[dict[str, Any]] = list(config_data.get("tracks", []))
    changes: list[str] = []

    if "添加关注" in action or (not action and (track_input or keywords)):
        target = _find_track(tracks, track_input)
        if target is not None:
            added_kw = [k for k in keywords if k.lower() not in {x.lower() for x in target.get("keywords", [])}]
            added_lang = [l for l in languages if l.lower() not in {x.lower() for x in target.get("languages", [])}]
            target.setdefault("keywords", []).extend(added_kw)
            target.setdefault("languages", []).extend(added_lang)
            if added_kw or added_lang:
                changes.append(
                    f"已向赛道「{target['name']}」新增关键词 {added_kw or '无'}、语言 {added_lang or '无'}"
                )
            else:
                changes.append(f"赛道「{target['name']}」已包含这些关键词，无需重复添加")
        else:
            name = track_input or (keywords[0] if keywords else "自定义赛道")
            existing_ids = {str(t.get("id", "")) for t in tracks}
            new_track = {
                "id": _slugify(name, existing_ids),
                "name": name,
                "description": f"通过微信/Issue 自定义添加的关注赛道：{name}",
                "keywords": keywords or [name],
                "topics": [k.lower().replace(" ", "-") for k in (keywords[:4] or [])],
                "languages": languages,
                "min_stars": 50,
                "lookback_days": 14,
                "quota": 3,
                "weight": 1.15,
            }
            tracks.append(new_track)
            changes.append(f"已新增赛道「{name}」（关键词：{', '.join(new_track['keywords'])}）")

    elif "删除" in action:
        target = _find_track(tracks, track_input)
        if keywords:
            lower_del = {k.lower() for k in keywords}
            targets = [target] if target is not None else tracks
            removed_count = 0
            for t in targets:
                before = len(t.get("keywords", []))
                t["keywords"] = [k for k in t.get("keywords", []) if k.lower() not in lower_del]
                removed_count += before - len(t["keywords"])
            changes.append(f"已删除 {removed_count} 个关键词：{', '.join(keywords)}")
        elif target is not None:
            tracks = [t for t in tracks if t is not target]
            changes.append(f"已移除整个赛道「{target['name']}」")
        else:
            changes.append("未找到要删除的赛道或关键词，配置未变动")

    elif "屏蔽" in action:
        excludes: list[str] = list(config_data.get("global_exclude_keywords", []))
        existing_lower = {x.lower() for x in excludes}
        added = [k for k in keywords if k.lower() not in existing_lower]
        excludes.extend(added)
        config_data["global_exclude_keywords"] = excludes
        if added:
            changes.append(f"已添加全局屏蔽词：{', '.join(added)}")
        else:
            changes.append("没有新的屏蔽词需要添加")

    if limit_raw.isdigit():
        new_limit = max(1, min(20, int(limit_raw)))
        config_data["daily_limit"] = new_limit
        changes.append(f"每日推送条数已调整为 {new_limit} 条")

    config_data["tracks"] = tracks
    if not changes:
        changes.append("未检测到有效变更内容")
    return config_data, changes, trigger_now


def _notify_wechat_text(config_path: Path, title: str, body: str) -> None:
    cfg = load_config(config_path)
    for channel in cfg.wechat_channels:
        try:
            if channel == "serverchan" and cfg.serverchan_sendkey:
                _push_serverchan(cfg.serverchan_sendkey, title, body)
            elif channel == "pushplus" and cfg.pushplus_token:
                _push_pushplus(cfg.pushplus_token, title, body)
            elif channel == "wxpusher" and cfg.wxpusher_app_token and cfg.wxpusher_uids:
                _push_wxpusher(cfg.wxpusher_app_token, cfg.wxpusher_uids, title, body)
            elif channel == "wecom" and cfg.wecom_webhook_url:
                _push_wecom(cfg.wecom_webhook_url, f"### {title}\n\n{body}")
        except HttpRequestError as exc:
            print(f"[warn] Confirmation push failed on {channel}: {exc}")


def _comment_and_close_issue(repo: str, issue_number: int, token: str, comment_body: str) -> None:
    if not repo or not issue_number or not token:
        return
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        request_json(
            f"{GITHUB_API_BASE}/repos/{repo}/issues/{issue_number}/comments",
            method="POST",
            headers=headers,
            payload={"body": comment_body},
        )
        request_json(
            f"{GITHUB_API_BASE}/repos/{repo}/issues/{issue_number}",
            method="PATCH",
            headers=headers,
            payload={"state": "closed"},
        )
    except HttpRequestError as exc:
        print(f"[warn] Failed to comment/close issue #{issue_number}: {exc}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply GitHub Issue interest adjustment")
    parser.add_argument("--config", type=Path, default=Path("config/interests.json"))
    parser.add_argument("--event-path", type=Path, default=Path(os.environ.get("GITHUB_EVENT_PATH", "")))
    parser.add_argument("--github-output", type=Path, default=Path(os.environ.get("GITHUB_OUTPUT", "")))
    args = parser.parse_args(argv)

    if not args.event_path.exists():
        print("[error] GITHUB_EVENT_PATH not found.")
        return 1

    event = json.loads(args.event_path.read_text(encoding="utf-8"))
    issue = event.get("issue", {})
    body = issue.get("body") or ""
    issue_number = int(issue.get("number") or 0)

    config_data = json.loads(args.config.read_text(encoding="utf-8"))
    fields = parse_issue_form(body)
    updated, changes, trigger_now = apply_interest_update(config_data, fields)

    args.config.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    track_summary = "、".join(t.get("name", t.get("id", "")) for t in updated.get("tracks", []))
    summary_md = (
        "已自动更新你的 GitHub 速读关注配置：\n\n"
        + "\n".join(f"- {line}" for line in changes)
        + f"\n\n当前赛道（共 {len(updated.get('tracks', []))} 个）：{track_summary}\n"
        + f"每日推送上限：{updated.get('daily_limit', 10)} 条"
    )
    if trigger_now:
        summary_md += "\n\n正在为你立即触发一次最新推送，请稍候查收微信。"

    print(summary_md)

    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GITHUB_TOKEN", "")
    _comment_and_close_issue(repo, issue_number, token, summary_md)
    _notify_wechat_text(args.config, "GitHub 速读 · 关注领域已更新", summary_md)

    if str(args.github_output) and args.github_output.name:
        with args.github_output.open("a", encoding="utf-8") as fh:
            fh.write(f"trigger_now={'true' if trigger_now else 'false'}\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
