"""Quick-read summarization with OpenAI-compatible LLM + pure-Python rule fallback."""

from __future__ import annotations

import json
import re
from typing import Any

from .http_utils import HttpRequestError, request_json
from .models import AppConfig, QuickReadItem, RepoCandidate

_QUICKSTART_PATTERNS = re.compile(
    r"^(pip3?\s+install|uv\s+|npm\s+install|pnpm\s+add|yarn\s+add|npx\s+|cargo\s+install|brew\s+install|docker\s+run|docker\s+compose|go\s+install|git\s+clone)\b",
    re.IGNORECASE,
)


def _strip_markdown_inline(text: str) -> str:
    text = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("`", "").replace("**", "").replace("__", "")
    return " ".join(text.split())


def _extract_quick_start(readme: str) -> str:
    in_code = False
    for raw_line in readme.splitlines():
        line = raw_line.strip()
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code and _QUICKSTART_PATTERNS.match(line):
            return line[:120]
    return ""


def _build_reason(repo: RepoCandidate) -> str:
    parts: list[str] = []
    if repo.stars_today > 0:
        parts.append(f"今日新增 +{repo.stars_today} stars")
    elif "trending" in repo.sources:
        parts.append("登上 GitHub 今日热榜")
    if repo.matched_track_name:
        parts.append(f"匹配「{repo.matched_track_name}」兴趣赛道")
    if repo.language:
        parts.append(f"主力语言 {repo.language}")
    return " · ".join(parts) or "近期热度飙升"


def extract_rule_summary(repo: RepoCandidate) -> QuickReadItem:
    """Generate a clean structured quick-read card from README without calling an LLM."""
    readme = repo.readme_text or ""
    quick_start = _extract_quick_start(readme)

    paragraphs: list[str] = []
    bullets: list[str] = []
    in_code = False

    for raw_line in readme.splitlines():
        line = raw_line.strip()
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not line:
            continue
        if line.startswith("<!--") or line.startswith("[![") or line.startswith("<img"):
            continue
        if line.startswith("#"):
            continue

        bullet_match = re.match(r"^(?:[-*+]|\d+\.)\s+(.+)$", line)
        if bullet_match:
            cleaned = _strip_markdown_inline(bullet_match.group(1))
            if 10 <= len(cleaned) <= 140 and not cleaned.lower().startswith("table of contents"):
                bullets.append(cleaned)
            continue

        cleaned_para = _strip_markdown_inline(line)
        if len(cleaned_para) >= 25 and not cleaned_para.startswith("|"):
            paragraphs.append(cleaned_para)

    one_liner = repo.description.strip() or (paragraphs[0][:140] if paragraphs else "暂无简介，建议打开仓库查看详情")
    highlights = bullets[:3]
    if not highlights and paragraphs:
        highlights = [p[:110] for p in paragraphs[:2]]
    if not highlights:
        highlights = [one_liner]

    topic_hint = ", ".join(repo.topics[:4])
    use_cases = f"适合关注 {repo.matched_track_name or '开源前沿'} 的开发者"
    if topic_hint:
        use_cases += f"（相关标签：{topic_hint}）"

    return QuickReadItem(
        full_name=repo.full_name,
        html_url=repo.html_url,
        track_id=repo.matched_track_id or "general",
        track_name=repo.matched_track_name or "精选推荐",
        language=repo.language or "Unknown",
        stars=repo.stars,
        stars_today=repo.stars_today,
        forks=repo.forks,
        score=repo.score,
        summary_mode="rule",
        one_liner=one_liner,
        highlights=highlights,
        use_cases=use_cases,
        quick_start=quick_start,
        reason=_build_reason(repo),
        topics=repo.topics[:6],
        sources=repo.sources,
    )


def _strip_json_fences(content: str) -> str:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _summarize_with_llm(repo: RepoCandidate, config: AppConfig) -> QuickReadItem:
    readme_excerpt = (repo.readme_text or "")[:5500]
    prompt = (
        "你是一位资深开源技术编辑，请把下面的 GitHub 项目提炼成 30 秒中文速读卡片。\n"
        "严格输出一个 JSON 对象，包含以下字段：\n"
        '- "one_liner": string，用一句话中文说清它解决什么问题（<= 50字）\n'
        '- "highlights": string[]，2~3条核心技术亮点或设计特点（每条 <= 45字）\n'
        '- "use_cases": string，最适合什么场景或人群使用（<= 45字）\n'
        '- "quick_start": string，最短安装/运行命令（没有则为空字符串）\n'
        '- "reason": string，为什么今天值得关注它（<= 45字）\n\n'
        f"项目名: {repo.full_name}\n"
        f"赛道: {repo.matched_track_name}\n"
        f"语言: {repo.language or 'Unknown'} | Stars: {repo.stars} | 今日新增: {repo.stars_today}\n"
        f"Topics: {', '.join(repo.topics[:8])}\n"
        f"简介: {repo.description}\n"
        f"README 节选:\n{readme_excerpt}"
    )

    url = f"{config.llm_base_url}/chat/completions"
    payload: dict[str, Any] = {
        "model": config.llm_model,
        "messages": [
            {"role": "system", "content": "你只输出合法 JSON，不输出任何额外解释。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.3,
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {config.llm_api_key}"}

    resp = request_json(url, method="POST", headers=headers, payload=payload, timeout=35)
    raw_content = resp["choices"][0]["message"]["content"]
    parsed = json.loads(_strip_json_fences(raw_content))

    highlights = [str(x).strip() for x in parsed.get("highlights", []) if str(x).strip()][:3]
    if not highlights:
        highlights = [repo.description or "详见项目 README"]

    return QuickReadItem(
        full_name=repo.full_name,
        html_url=repo.html_url,
        track_id=repo.matched_track_id or "general",
        track_name=repo.matched_track_name or "精选推荐",
        language=repo.language or "Unknown",
        stars=repo.stars,
        stars_today=repo.stars_today,
        forks=repo.forks,
        score=repo.score,
        summary_mode="ai",
        one_liner=str(parsed.get("one_liner") or repo.description or "开源项目速读").strip(),
        highlights=highlights,
        use_cases=str(parsed.get("use_cases") or "").strip(),
        quick_start=str(parsed.get("quick_start") or _extract_quick_start(repo.readme_text)).strip(),
        reason=str(parsed.get("reason") or _build_reason(repo)).strip(),
        topics=repo.topics[:6],
        sources=repo.sources,
    )


def summarize_repos(
    repos: list[RepoCandidate],
    config: AppConfig,
    *,
    use_ai: bool = True,
) -> list[QuickReadItem]:
    """Summarize selected repos via LLM when available, falling back to rule extraction."""
    ai_ready = bool(use_ai and config.llm_api_key)
    results: list[QuickReadItem] = []

    for repo in repos:
        if ai_ready:
            try:
                results.append(_summarize_with_llm(repo, config))
                continue
            except (HttpRequestError, KeyError, IndexError, json.JSONDecodeError, TypeError) as exc:
                print(f"[warn] AI summary failed for {repo.full_name}, falling back to rule mode: {exc}")

        results.append(extract_rule_summary(repo))

    return results
