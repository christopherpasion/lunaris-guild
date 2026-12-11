#!/usr/bin/env python3
"""
scripts/audit_auction_channel_posts.py

READ-ONLY audit of the Guild Auction Discord channel.

Fetches every message posted at or after a given start message ID in the guild
auction channel, replays each non-bot post through services.auction_parser
(offline, no network), and writes a CSV + console summary so we can see exactly
what members posted and why each post was accepted or rejected.

This script performs NO database writes and NO Discord writes.
"""

import os
import sys
import csv
import asyncio
import argparse
import logging
from datetime import datetime, timezone

import aiohttp
from dotenv import load_dotenv

# Ensure repo root is on sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

import config
from services.auction_parser import parse_auction_post

DEFAULT_START_MESSAGE_ID = 1580808161495883920
DISCORD_API = "https://discord.com/api/v10"
LINK_MARKER = "discord.com/channels/"

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("AuditAuctionChannel")


async def discord_api_request(session, method, url, max_retries=5):
    """Executes a Discord REST API request with 429 backoff. Read-only GETs only."""
    for attempt in range(1, max_retries + 1):
        try:
            async with session.request(method, url) as resp:
                if resp.status in (200, 204):
                    if resp.status == 204:
                        return {"success": True, "status": 204, "data": None}
                    return {"success": True, "status": 200, "data": await resp.json()}
                if resp.status == 429:
                    retry_after = 1.0
                    try:
                        retry_after = float((await resp.json()).get("retry_after", 1.0))
                    except Exception:
                        pass
                    logger.warning(
                        "Rate limited (429). Sleeping %.2fs (attempt %d/%d)...",
                        retry_after + 0.25, attempt, max_retries,
                    )
                    await asyncio.sleep(retry_after + 0.25)
                else:
                    text = await resp.text()
                    logger.error("HTTP %s on %s %s: %s", resp.status, method, url, text)
                    return {"success": False, "status": resp.status, "error": text}
        except Exception as e:  # noqa: BLE001
            logger.warning("Request error (attempt %d/%d): %s", attempt, max_retries, e)
            await asyncio.sleep(1.0)
    return {"success": False, "status": 0, "error": "max retries exceeded"}


async def fetch_messages_at_or_after(session, channel_id, start_id):
    """
    Returns all messages in the channel with message id >= start_id, oldest-first.

    Paged backwards with `before=` from the newest message and stops as soon as an
    id < start_id is seen (Discord snowflake ids are time-ordered).
    """
    collected = {}
    cursor = None  # start from newest
    page = 0
    while True:
        url = f"{DISCORD_API}/channels/{channel_id}/messages?limit=100"
        if cursor:
            url += f"&before={cursor}"
        res = await discord_api_request(session, "GET", url)
        if not res.get("success"):
            raise RuntimeError(f"Failed to fetch messages: {res.get('error')}")

        batch = res["data"] or []
        if not batch:
            break
        page += 1
        reached_start = False
        for m in batch:
            mid = int(m["id"])
            if mid < start_id:
                reached_start = True
                continue
            collected[m["id"]] = m
        if reached_start or len(batch) < 100:
            break
        cursor = batch[-1]["id"]  # oldest id in this (descending) page
        await asyncio.sleep(0.35)  # be gentle

    logger.info("Fetched %d message(s) at/after %s across %d page(s).", len(collected), start_id, page)
    return [collected[k] for k in sorted(collected, key=int)]


def resolve_ign_map():
    """Best-effort user_id -> IGN resolution from the onboarding database."""
    try:
        import database  # type: ignore
        mapping = database.get_member_ign_map() or {}
        return {str(k): v for k, v in mapping.items()}
    except Exception as e:  # noqa: BLE001
        logger.warning("IGN resolution unavailable (%s); leaving IGN blank.", e)
        return {}


def classify(message, ign_map):
    content = message.get("content") or ""
    author = message.get("author") or {}
    author_id = str(author.get("id") or "")
    result = parse_auction_post(content)

    category = ""
    item = ""
    canonical = ""
    qty = ""
    if result.is_valid and result.items:
        first = result.items[0]
        category = first.category
        item = first.item
        canonical = first.canonical_item
        qty = first.qty
        if len(result.items) > 1:
            canonical = f"{canonical} (+{len(result.items) - 1} more)"
    return {
        "message_id": message["id"],
        "author_id": author_id,
        "author_name": author.get("global_name") or author.get("username") or "",
        "is_bot": bool(author.get("bot")),
        "ign": ign_map.get(author_id, ""),
        "timestamp": message.get("timestamp", ""),
        "parsed": "OK" if result.is_valid else "FAIL",
        "category": category,
        "item": item,
        "canonical_item": canonical,
        "qty": qty,
        "is_link_post": "YES" if LINK_MARKER in content else "",
        "error": (result.error_message or "").replace("\n", " "),
        "content": content.replace("\r", " ").replace("\n", " ⏎ "),
    }


async def run_audit(args):
    token = (getattr(config, "DISCORD_BOT_TOKEN", "") or "").strip()
    if not token:
        logger.error("DISCORD_BOT_TOKEN is missing (check .env). Aborting.")
        return 1

    channel_id = args.channel_id or getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)
    start_id = args.start_id

    ign_map = resolve_ign_map()

    headers = {"Authorization": f"Bot {token}", "Content-Type": "application/json"}
    async with aiohttp.ClientSession(headers=headers) as session:
        messages = await fetch_messages_at_or_after(session, channel_id, start_id)

    rows = [classify(m, ign_map) for m in messages]
    rows = [r for r in rows if not r["is_bot"]]

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    fieldnames = [
        "message_id", "author_id", "author_name", "ign", "timestamp",
        "parsed", "category", "item", "canonical_item", "qty",
        "is_link_post", "error", "content",
    ]
    with open(args.out, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: r.get(k, "") for k in fieldnames})

    ok = [r for r in rows if r["parsed"] == "OK"]
    fail = [r for r in rows if r["parsed"] == "FAIL"]
    links = [r for r in rows if r["is_link_post"]]
    authors = {r["author_id"] for r in rows}

    logger.info("=" * 70)
    logger.info("CHANNEL %s — messages at/after %s", channel_id, start_id)
    logger.info("  non-bot posts : %d", len(rows))
    logger.info("  distinct users: %d", len(authors))
    logger.info("  parsed OK     : %d", len(ok))
    logger.info("  rejected      : %d", len(fail))
    logger.info("  link-posts    : %d", len(links))
    logger.info("  report        : %s", args.out)
    logger.info("=" * 70)

    logger.info("--- REJECTED POSTS ---")
    for r in fail:
        logger.info(
            "  %s | %s | %s | %r",
            r["message_id"], r["author_name"], r["timestamp"], (r["content"] or "")[:90],
        )
        logger.info("      -> error: %s", r["error"])

    logger.info("--- LINK POSTS ---")
    for r in links:
        logger.info(
            "  %s | author=%s | parsed=%s | %r",
            r["message_id"], r["author_id"], r["parsed"], (r["content"] or "")[:90],
        )

    return 0


def main():
    parser = argparse.ArgumentParser(description="Read-only audit of guild auction channel posts.")
    parser.add_argument("--start-id", type=int, default=DEFAULT_START_MESSAGE_ID,
                        help="Start message id (inclusive). Default: 1580808161495883920")
    parser.add_argument("--channel-id", type=int, default=0,
                        help="Channel id. Default: config.GUILD_AUCTION_CHANNEL_ID")
    parser.add_argument("--out", default=os.path.join("scripts", "audit_out", "auction_channel_audit.csv"),
                        help="CSV output path.")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run_audit(args)))


if __name__ == "__main__":
    main()
