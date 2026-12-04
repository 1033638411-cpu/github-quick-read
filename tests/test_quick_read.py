"""Unit tests for GitHub Quick Read (stdlib-only, offline mock fixtures)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from src.config import load_config
from src.github_fetcher import parse_trending_html
from src.issue_handler import apply_interest_update, parse_issue_form
from src.models import AppConfig, InterestTrack, RepoCandidate
from src.ranker import is_in_cooldown, select_daily_repos
from src.site_builder import write_static_site_data
from src.summarizer import extract_rule_summary, summarize_repos
from src.wechat_notifier import _split_utf8_chunks, format_digest_markdown, push_to_wechat


SAMPLE_TRENDING_HTML = """
<html><body>
<article class="Box-row">
  <h2><a href="/acme/fast-agent">acme / fast-agent</a></h2>
  <p>Lightweight autonomous coding agent with MCP support.</p>
  <div>
    <span itemprop="programmingLanguage">Python</span>
    <a href="/acme/fast-agent/stargazers">1,420</a>
    <a href="/acme/fast-agent/forks">98</a>
    <span class="d-inline-block float-sm-right">215 stars today</span>
  </div>
</article>
</body></html>
"""

SAMPLE_README = """
[![Build](https://img.shields.io/badge/build-passing-green)](https://example.com)

# Fast Agent

Fast Agent helps developers orchestrate multi-step coding workflows locally with MCP tools.

## Features
- Zero-dependency Python runtime for fast startup
- Built-in memory and tool-calling sandbox
- Export clean Markdown execution traces

## Quick Start
```bash
pip install fast-agent
```
"""


class TestQuickRead(unittest.TestCase):
    def test_parse_trending_html(self) -> None:
        repos = parse_trending_html(SAMPLE_TRENDING_HTML)
        self.assertEqual(len(repos), 1)
        repo = repos[0]
        self.assertEqual(repo.full_name, "acme/fast-agent")
        self.assertEqual(repo.language, "Python")
        self.assertEqual(repo.stars, 1420)
        self.assertEqual(repo.forks, 98)
        self.assertEqual(repo.stars_today, 215)
        self.assertIn("trending", repo.sources)

    def test_cooldown_and_selection(self) -> None:
        now = datetime(2026, 12, 4, 8, 0, tzinfo=timezone.utc)
        config = AppConfig(
            daily_limit=2,
            cooldown_days=14,
            global_exclude_keywords=["awesome-"],
            tracks=[
                InterestTrack(
                    id="ai-agent",
                    name="AI & Agent",
                    keywords=["agent", "mcp"],
                    languages=["Python"],
                    min_stars=50,
                    quota=2,
                )
            ],
        )
        recent = (now - timedelta(days=3)).isoformat()
        expired = (now - timedelta(days=20)).isoformat()
        history = {"acme/recent-agent": recent, "acme/old-agent": expired}

        candidates = [
            RepoCandidate(
                full_name="acme/awesome-agents",
                html_url="https://github.com/acme/awesome-agents",
                description="Awesome list of agents",
                stars=5000,
            ),
            RepoCandidate(
                full_name="acme/recent-agent",
                html_url="https://github.com/acme/recent-agent",
                description="Agent framework",
                language="Python",
                stars=800,
                created_at=(now - timedelta(days=5)).isoformat(),
                pushed_at=now.isoformat(),
            ),
            RepoCandidate(
                full_name="acme/old-agent",
                html_url="https://github.com/acme/old-agent",
                description="MCP coding agent",
                language="Python",
                stars=600,
                stars_today=120,
                sources=["trending"],
                created_at=(now - timedelta(days=4)).isoformat(),
                pushed_at=now.isoformat(),
            ),
        ]

        self.assertTrue(is_in_cooldown("acme/recent-agent", history, 14, now=now))
        self.assertFalse(is_in_cooldown("acme/old-agent", history, 14, now=now))

        selected = select_daily_repos(candidates, config, history, now=now)
        self.assertEqual([r.full_name for r in selected], ["acme/old-agent"])
        self.assertEqual(selected[0].matched_track_id, "ai-agent")

    def test_rule_summary_extraction(self) -> None:
        repo = RepoCandidate(
            full_name="acme/fast-agent",
            html_url="https://github.com/acme/fast-agent",
            description="Lightweight autonomous coding agent.",
            language="Python",
            stars=1420,
            stars_today=215,
            topics=["ai-agents", "mcp"],
            sources=["trending"],
            matched_track_id="ai-agent",
            matched_track_name="AI & Agent",
            readme_text=SAMPLE_README,
        )
        summary = extract_rule_summary(repo)
        self.assertEqual(summary.summary_mode, "rule")
        self.assertEqual(summary.quick_start, "pip install fast-agent")
        self.assertEqual(len(summary.highlights), 3)
        self.assertIn("今日新增 +215 stars", summary.reason)

    def test_ai_summary_with_fallback(self) -> None:
        repo = RepoCandidate(
            full_name="acme/fast-agent",
            html_url="https://github.com/acme/fast-agent",
            description="Lightweight coding agent.",
            language="Python",
            stars=500,
            matched_track_id="ai-agent",
            matched_track_name="AI & Agent",
            readme_text=SAMPLE_README,
        )
        cfg = AppConfig(llm_api_key="test-key")
        mock_ai_resp = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "one_liner": "支持 MCP 的轻量级本地编程 Agent",
                                "highlights": ["零依赖启动", "内置沙箱工具调用"],
                                "use_cases": "本地自动化编码与工作流编排",
                                "quick_start": "pip install fast-agent",
                                "reason": "MCP 生态近期热度高",
                            },
                            ensure_ascii=False,
                        )
                    }
                }
            ]
        }
        with patch("src.summarizer.request_json", return_value=mock_ai_resp):
            items = summarize_repos([repo], cfg, use_ai=True)
        self.assertEqual(items[0].summary_mode, "ai")
        self.assertEqual(items[0].one_liner, "支持 MCP 的轻量级本地编程 Agent")

        # Fallback to rule mode when LLM fails or returns malformed payload
        with patch("src.summarizer.request_json", return_value={"bad": "payload"}):
            fallback_items = summarize_repos([repo], cfg, use_ai=True)
        self.assertEqual(fallback_items[0].summary_mode, "rule")

    def test_wechat_chunking_and_site_builder(self) -> None:
        repo = RepoCandidate(
            full_name="acme/fast-agent",
            html_url="https://github.com/acme/fast-agent",
            description="Lightweight coding agent.",
            language="Python",
            stars=1420,
            stars_today=215,
            matched_track_id="ai-agent",
            matched_track_name="AI & Agent",
            readme_text=SAMPLE_README,
        )
        item = extract_rule_summary(repo)

        with tempfile.TemporaryDirectory() as tmp:
            docs_dir = Path(tmp) / "docs"
            from src.models import DailyDigest

            digest = DailyDigest(
                date="2026-12-04",
                generated_at="2026-12-04T00:30:00+00:00",
                total_candidates=25,
                ai_enabled=False,
                items=[item],
            )
            paths = write_static_site_data(digest, docs_dir, pages_base_url="https://example.github.io/radar")
            self.assertTrue(paths["latest_json"].exists())
            self.assertTrue(paths["archive_json"].exists())
            self.assertTrue(paths["day_md"].exists())

            md = format_digest_markdown(digest, pages_base_url="https://example.github.io/radar")
            self.assertIn("acme/fast-agent", md)
            self.assertIn("GitHub Pages", md)

            chunks = _split_utf8_chunks((md + "\n\n") * 8, max_bytes=1200)
            self.assertGreater(len(chunks), 1)
            for chunk in chunks:
                self.assertLessEqual(len(chunk.encode("utf-8")), 1200)

            cfg = AppConfig(wechat_channels=["serverchan"], serverchan_sendkey="SCT_TEST")
            with patch("src.wechat_notifier.request_json", return_value={"code": 0, "message": "ok"}):
                res = push_to_wechat(digest, cfg)
            self.assertTrue(res["serverchan"][0])

    def test_load_default_config(self) -> None:
        cfg_path = Path(__file__).resolve().parent.parent / "config" / "interests.json"
        cfg = load_config(cfg_path)
        self.assertGreaterEqual(len(cfg.tracks), 1)
        self.assertGreater(cfg.daily_limit, 0)

    def test_issue_form_interest_updates(self) -> None:
        body = """### 操作类型

添加关注关键词 / 新赛道

### 目标赛道（已有赛道名/ID 或新赛道名称）

量化交易

### 关键词 / 屏蔽词（逗号分隔）

quant, backtest, trading

### 编程语言（可选，逗号分隔）

Python

### 每日推送条数（可选，1~20）

8

### 更新后立即推送一次？

是（立即按新配置跑一次并推微信）
"""
        fields = parse_issue_form(body)
        base_cfg = {"daily_limit": 10, "global_exclude_keywords": ["awesome-"], "tracks": []}
        updated, changes, trigger_now = apply_interest_update(base_cfg, fields)
        self.assertTrue(trigger_now)
        self.assertEqual(updated["daily_limit"], 8)
        self.assertEqual(len(updated["tracks"]), 1)
        self.assertEqual(updated["tracks"][0]["name"], "量化交易")
        self.assertIn("quant", updated["tracks"][0]["keywords"])
        self.assertGreaterEqual(len(changes), 2)

        # Test global exclude update
        excl_fields = parse_issue_form(
            "### 操作类型\n\n添加全局屏蔽词\n\n### 关键词 / 屏蔽词（逗号分隔）\n\ntutorial, course\n"
        )
        updated2, _, trigger2 = apply_interest_update(updated, excl_fields)
        self.assertFalse(trigger2)
        self.assertIn("tutorial", updated2["global_exclude_keywords"])


if __name__ == "__main__":
    unittest.main()
