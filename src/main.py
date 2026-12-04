"""CLI entrypoint for GitHub Quick Read daily digest."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import load_config
from .github_fetcher import enrich_and_fetch_readme, fetch_candidates
from .models import DailyDigest
from .ranker import select_daily_repos
from .site_builder import write_static_site_data
from .summarizer import summarize_repos
from .wechat_notifier import format_digest_markdown, push_to_wechat

BJ_TZ = timezone(timedelta(hours=8))


def _load_history(history_path: Path) -> dict[str, str]:
    if not history_path.exists():
        return {}
    try:
        data = json.loads(history_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _save_history(
    history_path: Path,
    history: dict[str, str],
    pushed_repos: list[str],
    now: datetime,
    retention_days: int = 60,
) -> None:
    cutoff = now - timedelta(days=retention_days)
    pruned: dict[str, str] = {}
    for repo_name, ts_raw in history.items():
        try:
            dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            if dt >= cutoff:
                pruned[repo_name] = ts_raw
        except ValueError:
            continue

    stamp = now.astimezone(timezone.utc).isoformat()
    for name in pushed_repos:
        pruned[name] = stamp

    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(json.dumps(pruned, ensure_ascii=False, indent=2), encoding="utf-8")


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="GitHub Quick Read daily digest runner")
    parser.add_argument("--config", type=Path, default=Path("config/interests.json"))
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--history", type=Path, default=Path("data/history.json"))
    parser.add_argument("--docs-dir", type=Path, default=Path("docs"))
    parser.add_argument("--limit", type=int, default=0, help="Override daily_limit")
    parser.add_argument("--dry-run", action="store_true", help="Skip WeChat push and history update")
    parser.add_argument("--no-ai", action="store_true", help="Force pure rule-based README summary")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    dry_run = args.dry_run or _env_truthy("DRY_RUN")
    no_ai = args.no_ai or _env_truthy("NO_AI")

    config = load_config(args.config, args.env_file)
    now_utc = datetime.now(timezone.utc)
    today_bj = now_utc.astimezone(BJ_TZ).strftime("%Y-%m-%d")
    history = _load_history(args.history)

    candidates = fetch_candidates(config, now=now_utc)
    selected = select_daily_repos(
        candidates,
        config,
        history,
        limit=args.limit or None,
        now=now_utc,
    )

    for repo in selected:
        enrich_and_fetch_readme(repo, config.github_token)

    use_ai = not no_ai
    items = summarize_repos(selected, config, use_ai=use_ai)
    ai_used = any(item.summary_mode == "ai" for item in items)

    digest = DailyDigest(
        date=today_bj,
        generated_at=now_utc.isoformat(),
        total_candidates=len(candidates),
        ai_enabled=ai_used,
        items=items,
    )

    outputs = write_static_site_data(
        digest,
        args.docs_dir,
        pages_base_url=config.pages_base_url,
    )
    print(f"[info] Selected {len(items)}/{len(candidates)} repos. Static digest written to {outputs['day_md']}")

    if dry_run:
        print("[info] Dry-run enabled: skipping WeChat push and history update.")
        print("\n" + format_digest_markdown(digest, pages_base_url=config.pages_base_url))
        return 0

    if items:
        push_results = push_to_wechat(digest, config)
        any_ok = False
        for channel, (ok, msg) in push_results.items():
            status = "OK" if ok else "FAIL"
            print(f"[push:{channel}] {status} - {msg}")
            if ok:
                any_ok = True
        if not any_ok:
            print("[warn] All configured WeChat push channels failed or were unconfigured.")
        _save_history(args.history, history, [item.full_name for item in items], now=now_utc)
    else:
        print("[info] No new items matched today; skipping WeChat push.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
