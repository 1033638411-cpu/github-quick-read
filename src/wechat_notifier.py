"""Format daily digest and push to WeChat channels (ServerChan, PushPlus, WxPusher, WeCom)."""

from __future__ import annotations

import os
from typing import Any

from .http_utils import HttpRequestError, request_json
from .models import AppConfig, DailyDigest, QuickReadItem


def _format_item_markdown(idx: int, item: QuickReadItem) -> str:
    star_badge = f"⭐ {item.stars:,}"
    if item.stars_today > 0:
        star_badge += f" (+{item.stars_today} today)"

    lines = [
        f"### {idx}. [{item.full_name}]({item.html_url})",
        f"**{item.track_name}** · `{item.language}` · {star_badge}",
        f"- **一句话速读**：{item.one_liner}",
    ]
    if item.highlights:
        lines.append("- **核心亮点**：" + "；".join(item.highlights[:3]))
    if item.use_cases:
        lines.append(f"- **适用场景**：{item.use_cases}")
    if item.quick_start:
        lines.append(f"- **快速体验**：`{item.quick_start}`")
    if item.reason:
        lines.append(f"- **入选理由**：{item.reason}")
    return "\n".join(lines)


def format_digest_markdown(
    digest: DailyDigest,
    pages_base_url: str = "",
    adjust_url: str = "",
) -> str:
    """Render a readable Markdown digest suitable for WeChat and archive files."""
    mode_label = "AI 精读" if digest.ai_enabled else "规则速读"
    header_lines = [
        f"# GitHub 每日热点速读 · {digest.date}",
        f"> 从 {digest.total_candidates} 个候选项目中精选 **{len(digest.items)}** 个（{mode_label}）",
    ]
    if pages_base_url:
        header_lines.append(f"> 🌐 网页速读卡片与历史归档：[点击打开 GitHub Pages]({pages_base_url})")

    resolved_adjust_url = adjust_url
    if not resolved_adjust_url:
        gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
        if gh_repo:
            resolved_adjust_url = (
                f"https://github.com/{gh_repo}/issues/new?template=adjust-interests.yml"
            )
    if resolved_adjust_url:
        header_lines.append(f"> ⚙️ 增删关注领域 / 屏蔽关键词：[点击一键调整]({resolved_adjust_url})")

    if not digest.items:
        header_lines.append("\n今日暂无符合阈值且未在冷却期内的项目。")
        return "\n".join(header_lines)

    sections = [_format_item_markdown(i, item) for i, item in enumerate(digest.items, start=1)]
    return "\n\n".join(["\n".join(header_lines), *sections])


def _split_utf8_chunks(text: str, max_bytes: int = 3800) -> list[str]:
    """Split markdown text on section boundaries to fit WeCom's 4096-byte markdown limit."""
    if len(text.encode("utf-8")) <= max_bytes:
        return [text]

    chunks: list[str] = []
    current: list[str] = []
    current_bytes = 0

    for block in text.split("\n\n"):
        block_bytes = len((block + "\n\n").encode("utf-8"))
        if current and current_bytes + block_bytes > max_bytes:
            chunks.append("\n\n".join(current))
            current = [block]
            current_bytes = block_bytes
        else:
            current.append(block)
            current_bytes += block_bytes

    if current:
        chunks.append("\n\n".join(current))
    return chunks


def _push_serverchan(sendkey: str, title: str, markdown_body: str) -> tuple[bool, str]:
    if not sendkey:
        return False, "SERVERCHAN_SENDKEY 未配置"
    url = f"https://sctapi.ftqq.com/{sendkey}.send"
    resp: dict[str, Any] = request_json(
        url,
        method="POST",
        payload={"title": title[:60], "desp": markdown_body},
    )
    ok = resp.get("code") == 0
    return ok, resp.get("message") or str(resp)


def _push_pushplus(token: str, title: str, markdown_body: str) -> tuple[bool, str]:
    if not token:
        return False, "PUSHPLUS_TOKEN 未配置"
    url = "https://www.pushplus.plus/send"
    resp: dict[str, Any] = request_json(
        url,
        method="POST",
        payload={
            "token": token,
            "title": title[:80],
            "content": markdown_body,
            "template": "markdown",
        },
    )
    ok = resp.get("code") == 200
    return ok, resp.get("msg") or str(resp)


def _push_wxpusher(
    app_token: str,
    uids: list[str],
    title: str,
    markdown_body: str,
) -> tuple[bool, str]:
    if not app_token or not uids:
        return False, "WXPUSHER_APP_TOKEN 或 WXPUSHER_UIDS 未配置"
    url = "https://wxpusher.zjiecode.com/api/send/message"
    resp: dict[str, Any] = request_json(
        url,
        method="POST",
        payload={
            "appToken": app_token,
            "summary": title[:80],
            "content": markdown_body,
            "contentType": 3,
            "uids": uids,
        },
    )
    ok = resp.get("code") == 1000 or resp.get("success") is True
    return ok, resp.get("msg") or str(resp)


def _push_wecom(webhook_url: str, markdown_body: str) -> tuple[bool, str]:
    if not webhook_url:
        return False, "WECOM_WEBHOOK_URL 未配置"
    chunks = _split_utf8_chunks(markdown_body, max_bytes=3800)
    for idx, chunk in enumerate(chunks, start=1):
        resp: dict[str, Any] = request_json(
            webhook_url,
            method="POST",
            payload={"msgtype": "markdown", "markdown": {"content": chunk}},
        )
        if resp.get("errcode") != 0:
            return False, f"第 {idx} 段发送失败: {resp.get('errmsg') or resp}"
    return True, f"已发送 {len(chunks)} 段"


def push_to_wechat(digest: DailyDigest, config: AppConfig) -> dict[str, tuple[bool, str]]:
    """Push formatted digest to all configured WeChat channels."""
    title = f"GitHub 热点速读 ({digest.date}) · 精选 {len(digest.items)} 项"
    markdown_body = format_digest_markdown(digest, pages_base_url=config.pages_base_url)
    results: dict[str, tuple[bool, str]] = {}

    for channel in config.wechat_channels:
        try:
            if channel == "serverchan":
                results[channel] = _push_serverchan(config.serverchan_sendkey, title, markdown_body)
            elif channel == "pushplus":
                results[channel] = _push_pushplus(config.pushplus_token, title, markdown_body)
            elif channel == "wxpusher":
                results[channel] = _push_wxpusher(
                    config.wxpusher_app_token, config.wxpusher_uids, title, markdown_body
                )
            elif channel == "wecom":
                results[channel] = _push_wecom(config.wecom_webhook_url, markdown_body)
            else:
                results[channel] = (False, f"不支持的推送渠道: {channel}")
        except HttpRequestError as exc:
            results[channel] = (False, str(exc))

    return results
