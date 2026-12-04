"""Generic plugin dispatcher for X-Media-Auto-Downloader.

Scans recent posts for an account and invokes matching plugins whose trigger
rules match the post text. Keeps plugin logic completely decoupled from core.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_SCAN_RANGE = "1-40"
MAX_PROCESSED_IDS = 5000


def discover_plugins(plugin_roots: list[Path]) -> list[tuple[Path, dict]]:
    """Load enabled plugin manifests from configured plugin directories."""
    plugins: dict[str, tuple[Path, dict]] = {}
    for root in plugin_roots:
        if not root.exists():
            continue
        for manifest_path in sorted(root.glob("*/plugin.json")):
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception as exc:
                print(f"[plugin_runner] Failed to parse {manifest_path}: {exc}", file=sys.stderr)
                continue
            if not manifest.get("enabled", True):
                continue
            pid = manifest.get("id") or manifest_path.parent.name
            manifest["id"] = pid
            plugins[pid] = (manifest_path.parent, manifest)
    return list(plugins.values())


def normalize_tweets_url(url: str, account: str) -> str:
    if account and account != url:
        return f"https://x.com/{account}/tweets"
    return url


def fetch_recent_tweets(tweets_url: str, cookies_path: Path | None, scan_range: str) -> list[dict]:
    """Fetch recent tweet metadata via gallery-dl --dump-json without downloading media."""
    cmd = [
        "gallery-dl",
        "--dump-json",
        "--range", scan_range,
        "-o", "retweets=false",
    ]
    if cookies_path and cookies_path.exists():
        cmd.extend(["--cookies", str(cookies_path)])
    cmd.append(tweets_url)

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"gallery-dl --dump-json failed: {res.stderr.strip()}")

    data = json.loads(res.stdout)
    items = data if (data and isinstance(data[0], list)) else [data]

    tweets_by_id: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, list):
            continue
        meta = next((e for e in item if isinstance(e, dict)), None)
        if not meta:
            continue
        tid = str(meta.get("tweet_id", ""))
        if not tid or tid in tweets_by_id:
            continue
        author = meta.get("author") or {}
        tweets_by_id[tid] = {
            "tweet_id": tid,
            "date": str(meta.get("date", "")),
            "author": author.get("name", ""),
            "content": meta.get("content", ""),
        }
    return list(tweets_by_id.values())


def matches_triggers(tweet: dict, account: str, triggers: dict) -> bool:
    accounts = triggers.get("accounts") or []
    if accounts and account.lower() not in {a.lower().lstrip("@") for a in accounts}:
        return False

    content = tweet.get("content", "")
    contains_all = triggers.get("contains_all") or []
    if contains_all and not all(token in content for token in contains_all):
        return False

    contains_any = triggers.get("contains_any") or []
    if contains_any and not any(token in content for token in contains_any):
        return False

    regex_pat = triggers.get("regex")
    if regex_pat and not re.search(regex_pat, content):
        return False

    return True


def load_state(state_file: Path) -> set[str]:
    if not state_file.exists():
        return set()
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        return set(str(x) for x in data.get("processed_tweet_ids", []))
    except Exception:
        return set()


def save_state(state_file: Path, processed_ids: set[str]) -> None:
    state_file.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(processed_ids)[-MAX_PROCESSED_IDS:]
    state_file.write_text(
        json.dumps({"processed_tweet_ids": ordered}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run matching plugins on recent X posts.")
    parser.add_argument("--url", required=True)
    parser.add_argument("--account", default="")
    parser.add_argument("--download-dir", required=True)
    parser.add_argument("--downloads-root", default="/downloads")
    parser.add_argument("--config-dir", default="/config")
    parser.add_argument("--cookies", default="")
    parser.add_argument("--plugins-dir", default="/app/plugins")
    args = parser.parse_args()

    config_dir = Path(args.config_dir)
    plugin_roots = [Path(args.plugins_dir), config_dir / "plugins"]
    plugins = discover_plugins(plugin_roots)
    if not plugins:
        return 0

    applicable = []
    for pdir, manifest in plugins:
        triggers = manifest.get("triggers") or {}
        accounts = triggers.get("accounts") or []
        if accounts and args.account.lower() not in {a.lower().lstrip("@") for a in accounts}:
            continue
        applicable.append((pdir, manifest))

    if not applicable:
        return 0

    scan_range = DEFAULT_SCAN_RANGE
    tweets_url = normalize_tweets_url(args.url, args.account)
    cookies_path = Path(args.cookies) if args.cookies else None
    tweets = fetch_recent_tweets(tweets_url, cookies_path, scan_range)

    for pdir, manifest in applicable:
        pid = manifest["id"]
        triggers = manifest.get("triggers") or {}
        state_file = config_dir / "plugin_state" / f"{pid}.json"
        processed_ids = load_state(state_file)

        matched = [
            tw for tw in tweets
            if tw["tweet_id"] not in processed_ids and matches_triggers(tw, args.account, triggers)
        ]
        if not matched:
            continue

        entrypoint = pdir / manifest["entrypoint"]
        payload = {
            "plugin_id": pid,
            "account": args.account,
            "source_url": args.url,
            "download_dir": args.download_dir,
            "downloads_root": args.downloads_root,
            "config_dir": args.config_dir,
            "output_subdir": manifest.get("output_subdir", pid),
            "tweets": matched,
        }
        print(f"[plugin_runner] Invoking '{pid}' for {len(matched)} matched post(s)...")
        proc = subprocess.run(
            [sys.executable, str(entrypoint)],
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            cwd=str(pdir),
        )
        if proc.returncode == 0:
            processed_ids.update(tw["tweet_id"] for tw in matched)
            save_state(state_file, processed_ids)
        else:
            print(
                f"[plugin_runner] Plugin '{pid}' failed with exit code {proc.returncode}",
                file=sys.stderr,
            )

    return 0


if __name__ == "__main__":
    sys.exit(main())
