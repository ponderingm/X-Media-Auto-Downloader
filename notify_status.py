"""System status notifier (Discord Webhook) for X-Media-Auto-Downloader.

Sends silent notifications (flags=4096) on normal runs and standard alert
notifications when errors occur.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

SUPPRESS_NOTIFICATIONS_FLAG = 4096  # 1 << 12 (@silent)
COLOR_OK = 3066993      # Green
COLOR_ERROR = 15158332  # Red
BOT_USERNAME = "X-Media Downloader"
USER_AGENT = "X-Media-Auto-Downloader/1.0"
MAX_DETAIL_LEN = 1000


def resolve_webhook_url(config_dir: Path) -> str:
    env_url = os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
    if env_url:
        return env_url
    for candidate in (
        config_dir / "notify.json",
        config_dir / "plugins" / "dmm_auction_secret.json",
    ):
        if candidate.exists():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                url = str(data.get("discord_webhook_url", "")).strip()
                if url:
                    return url
            except Exception as exc:
                print(f"[notify_status] Failed to read {candidate}: {exc}", file=sys.stderr)
    return ""


def build_status_payload(
    status: str,
    processed: int,
    errors: int,
    duration_sec: int,
    detail: str,
) -> dict:
    is_error = status != "ok" or errors > 0
    embed = {
        "title": "巡回エラー発生" if is_error else "定期巡回完了（正常）",
        "color": COLOR_ERROR if is_error else COLOR_OK,
        "fields": [
            {"name": "対象URL数", "value": f"{processed}件", "inline": True},
            {"name": "エラー数", "value": f"{errors}件", "inline": True},
            {"name": "所要時間", "value": f"{duration_sec}秒", "inline": True},
        ],
    }
    if detail.strip():
        embed["description"] = detail.strip()[:MAX_DETAIL_LEN]

    payload: dict = {
        "username": BOT_USERNAME,
        "embeds": [embed],
    }
    if not is_error:
        payload["flags"] = SUPPRESS_NOTIFICATIONS_FLAG
    return payload


def send_webhook(webhook_url: str, payload: dict) -> int:
    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status


def main() -> int:
    parser = argparse.ArgumentParser(description="Send system status notification to Discord.")
    parser.add_argument("--status", choices=["ok", "error"], required=True)
    parser.add_argument("--processed", type=int, default=0)
    parser.add_argument("--errors", type=int, default=0)
    parser.add_argument("--duration", type=int, default=0)
    parser.add_argument("--detail", default="")
    parser.add_argument("--config-dir", default="/config")
    args = parser.parse_args()

    webhook_url = resolve_webhook_url(Path(args.config_dir))
    if not webhook_url:
        return 0

    payload = build_status_payload(
        status=args.status,
        processed=args.processed,
        errors=args.errors,
        duration_sec=args.duration,
        detail=args.detail,
    )
    try:
        status_code = send_webhook(webhook_url, payload)
        if status_code >= 400:
            print(f"[notify_status] Webhook returned HTTP {status_code}", file=sys.stderr)
    except Exception as exc:
        print(f"[notify_status] Failed to send status notification: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
