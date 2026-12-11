#!/usr/bin/env python3
"""
scripts/backfill_auction_channel_posts.py

One-off remediation for posts made in #guild-auction *before* the Ymir Relic +
Chest catalog expansion shipped. Fully idempotent; dry-run by default.

Every record is keyed on the deterministic request_id contract used everywhere
else in the auction subsystem:  "{message_id}-{block_index}-{unit_index}".

Three operations:

  1. BACKFILL (4 bids) — Members pre-posted (a raw Discord link / filler item /
     the new Chest item) before the "Chest" category and the Ymir PHY|Magic tiers
     existed, so the bot rejected them (e.g. "Invalid category 'Ymir Relic'").
     Re-insert them as first-class 'Pending' bids, backdated to the original
     Discord post timestamp so their queue position is preserved. Re-types by the
     same member for the same item are deduped to a single bid.

  2. MIGRATE (2 posts / 6 units) — "Ymir's Radiant Orange Chest[: Omniverse]" was
     accepted under the legacy Relic category (tier bulk-post). Reclassify it to
     the new flat Chest category with canonical "Ymir's Radiant Orange Chest".

  3. NORMALIZE (3 rows) — Legacy wing rows stored the singular base "Ymir's Wing".
     Rewrite the base to the canonical "Ymir's Wings" (tier preserved). Historical
     tiers are intentionally NOT re-validated against the new Ymir PHY|Magic rule.

Sheets: after mutation, affected local rows are flagged sheet_synced=0; the running
bot's reconciliation loop pushes them to the "Guild Auction" tab within ~30s.

Usage:
    python scripts/backfill_auction_channel_posts.py                    # dry-run
    python scripts/backfill_auction_channel_posts.py --live             # commit
    python scripts/backfill_auction_channel_posts.py --live --supabase-only
"""

import os
import sys
import argparse
import logging

from dotenv import load_dotenv

# Ensure repo root is importable
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

import config
from services.supabase_service import get_pg_connection, get_guild_id
from services.auction_parser import canonicalize_item_name

try:
    from db.guild_auction import (
        init_auction_tables as _init_auction_tables,
        get_auction_request_by_id as _get_auction_request_by_id,
        save_auction_request_units as _save_auction_request_units,
        update_auction_request_item as _update_auction_request_item,
    )
    _SQLITE_AVAILABLE = True
    _SQLITE_IMPORT_ERROR = ""
except Exception as _err:  # pragma: no cover - environment dependent
    _SQLITE_AVAILABLE = False
    _SQLITE_IMPORT_ERROR = str(_err)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("BackfillAuctionChannel")

DISCORD_GUILD_ID = 1313387745241989181
AUCTION_CHANNEL_ID = getattr(config, "GUILD_AUCTION_CHANNEL_ID", 1556068360784191588)

CHEST_CANONICAL = "Ymir's Radiant Orange Chest"

# --- Backfill set: members whose pre-catalog posts were rejected and never stored.
# (message_id, block_index, user_id, category, item, qty, created_at_utc, note)
BACKFILL_BIDS = (
    (1580808161495883920, 1, 729542453643706478, "Chest", CHEST_CANONICAL, 1, "2026-12-11 04:47:15",
     "hage - pre-catalog post (rejected: 'Ymir Relic')"),
    (1580816038168371344, 1, 1528807526366187619, "Chest", CHEST_CANONICAL, 1, "2026-12-11 05:18:33",
     "Kirbyyy - pre-catalog post (rejected: 'Ymir Relic')"),
    (1580829310250389551, 1, 254831698179522560, "Chest", CHEST_CANONICAL, 1, "2026-12-11 06:11:17",
     "poi0147 - pre-catalog post (rejected: 'Ymir Relic')"),
    (1580891471463317606, 1, 708944771074359316, "Relic", "Ymir's Crown: Magic", 1, "2026-12-11 10:18:18",
     "Jujubee - Ymir tier (rejected: unrecognized tier)"),
)

# --- Chest reclassification: rows stored under Relic that belong to Chest (flat).
# (message_id, block_index, qty, note)
MIGRATE_CHEST_POSTS = (
    (1580899644647546904, 1, 4, "Sheessshhh - bulk 'Ymir's Radiant Orange Chest:Omniverse' stored as Relic"),
    (1580947214530908295, 1, 2, "poi0147 - 'Ymir's Radiant Orange Chest:Omniverse' stored as Relic"),
)

# --- Wing base normalization: singular "Ymir's Wing" -> canonical "Ymir's Wings".
# (message_id, block_index, qty, note)
NORMALIZE_WING_POSTS = (
    (1580892162621575211, 1, 1, "Jujubee - singular 'Ymir's Wing'"),
    (1580893947964690503, 1, 1, "xKian - singular 'Ymir's Wing'"),
    (1580898607933161614, 2, 1, "Meowie (block 2) - singular 'Ymir's Wing'"),
)


def message_link(message_id: int) -> str:
    return f"https://discord.com/channels/{DISCORD_GUILD_ID}/{AUCTION_CHANNEL_ID}/{message_id}"


def iter_request_ids(message_id: int, block_index: int, qty: int):
    """Yields the deterministic request_ids for one parsed request block."""
    for unit_index in range(1, qty + 1):
        yield f"{message_id}-{block_index}-{unit_index}"


# --------------------------------------------------------------------------- #
# Supabase (SSOT)
# --------------------------------------------------------------------------- #
def load_member_map(cur) -> dict:
    """Maps str(discord_id) -> {member_id, ign, guild_id} for IGN resolution."""
    cur.execute("SELECT id, discord_id, ign, guild_id FROM public.members")
    mapping = {}
    for m_id, discord_id, ign, guild_id in cur.fetchall():
        if discord_id is None:
            continue
        key = str(discord_id).strip()
        if not key:
            continue
        mapping[key] = {
            "member_id": str(m_id),
            "ign": (ign or "").strip(),
            "guild_id": str(guild_id) if guild_id else None,
        }
    return mapping


def build_backfill_units(member_map: dict) -> list:
    """Expands BACKFILL_BIDS into one unit row per requested unit."""
    units = []
    for (msg_id, block_idx, user_id, category, item, qty, created_at, note) in BACKFILL_BIDS:
        resolved = member_map.get(str(user_id), {})
        ign = resolved.get("ign", "")
        canonical = canonicalize_item_name(item, category)
        for req_id in iter_request_ids(msg_id, block_idx, qty):
            unit_num = int(req_id.rsplit("-", 1)[1])
            units.append({
                "request_id": req_id,
                "message_id": msg_id,
                "user_id": user_id,
                "ign": ign,
                "team": "",
                "category": category,
                "item": item,
                "canonical_item": canonical,
                "unit_label": f"{unit_num}/{qty}",
                "qty_total": qty,
                "status": "Pending",
                "message_link": message_link(msg_id),
                "created_at": created_at,
                "updated_at": created_at,
                "sheet_synced": 0,
                "note": note,
            })
    return units


def supabase_backfill(cur, units: list, live: bool) -> int:
    applied = 0
    for u in units:
        cur.execute("SELECT 1 FROM public.auction_requests WHERE request_id = %s", (u["request_id"],))
        if cur.fetchone():
            logger.info(f"  [skip] {u['request_id']} already in Supabase | {u['category']} | {u['canonical_item']}")
            continue
        if not live:
            logger.info(
                f"  [dry-run] INSERT {u['request_id']} | {u['ign'] or '<trigger-resolves>'} | "
                f"{u['category']} | {u['canonical_item']} | qty {u['unit_label']} @ {u['created_at']}"
            )
            applied += 1
            continue
        # ON CONFLICT DO NOTHING keeps re-runs safe. The BEFORE INSERT trigger
        # trg_auction_requests_identity_sync fills member_id/guild_id/ign from members.
        cur.execute(
            """
            INSERT INTO public.auction_requests (
                request_id, user_id, ign, category, item, canonical_item,
                unit_label, status, message_link, sheet_timestamp,
                created_at, original_created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (request_id) DO NOTHING
            """,
            (
                u["request_id"], str(u["user_id"]), u["ign"], u["category"], u["item"],
                u["canonical_item"], u["unit_label"], u["status"], u["message_link"],
                u["created_at"], u["created_at"], u["created_at"],
            ),
        )
        applied += cur.rowcount
    return applied


def supabase_migrate_chest(cur, live: bool) -> int:
    changed = 0
    for (msg_id, block_idx, qty, note) in MIGRATE_CHEST_POSTS:
        for req_id in iter_request_ids(msg_id, block_idx, qty):
            cur.execute(
                "SELECT category, item, canonical_item FROM public.auction_requests WHERE request_id = %s",
                (req_id,),
            )
            row = cur.fetchone()
            if not row:
                logger.warning(f"  [missing] {req_id} not found in Supabase (skipped).")
                continue
            cur_cat, cur_item, cur_canon = row
            new_canon = canonicalize_item_name(cur_canon or cur_item or "", "Chest")
            if (cur_cat or "").strip().lower() == "chest" and (cur_canon or "") == new_canon:
                logger.info(f"  [skip] {req_id} already Chest | {new_canon}")
                continue
            if not live:
                logger.info(f"  [dry-run] Chest-migrate {req_id}: '{cur_cat}/{cur_canon}' -> 'Chest/{new_canon}'")
                changed += 1
                continue
            cur.execute(
                """
                UPDATE public.auction_requests
                SET category = 'Chest', item = %s, canonical_item = %s, updated_at = now()
                WHERE request_id = %s
                """,
                (new_canon, new_canon, req_id),
            )
            changed += cur.rowcount
    return changed


def supabase_normalize_wings(cur, live: bool) -> int:
    changed = 0
    for (msg_id, block_idx, qty, note) in NORMALIZE_WING_POSTS:
        for req_id in iter_request_ids(msg_id, block_idx, qty):
            cur.execute(
                "SELECT item, canonical_item FROM public.auction_requests WHERE request_id = %s",
                (req_id,),
            )
            row = cur.fetchone()
            if not row:
                logger.warning(f"  [missing] {req_id} not found in Supabase (skipped).")
                continue
            cur_item, cur_canon = row
            src = (cur_canon or cur_item or "").strip()
            new_canon = canonicalize_item_name(src, "Relic")
            if new_canon == src:
                logger.info(f"  [skip] {req_id} already normalized | {src}")
                continue
            if not live:
                logger.info(f"  [dry-run] Wing-normalize {req_id}: '{src}' -> '{new_canon}'")
                changed += 1
                continue
            cur.execute(
                """
                UPDATE public.auction_requests
                SET item = %s, canonical_item = %s, updated_at = now()
                WHERE request_id = %s
                """,
                (new_canon, new_canon, req_id),
            )
            changed += cur.rowcount
    return changed


# --------------------------------------------------------------------------- #
# Local SQLite mirror (bot-side)
# --------------------------------------------------------------------------- #
def sqlite_backfill(units: list, live: bool) -> int:
    if not _SQLITE_AVAILABLE:
        logger.warning(f"  Local SQLite unavailable ({_SQLITE_IMPORT_ERROR}); skipping local mirror.")
        return 0
    applied = 0
    for u in units:
        try:
            existing = _get_auction_request_by_id(u["request_id"])
        except Exception as exc:
            logger.warning(f"  Local SQLite unavailable ({exc}); skipping local mirror.")
            return applied
        if existing:
            logger.info(f"  [skip] {u['request_id']} already in local SQLite.")
            continue
        if not live:
            logger.info(f"  [dry-run] SQLite INSERT {u['request_id']} | {u['category']} | {u['canonical_item']}")
            applied += 1
            continue
        _save_auction_request_units([u])
        applied += 1
    return applied


def sqlite_migrate(posts, target_category, live: bool) -> int:
    """Re-canonicalizes existing rows; sets target_category when provided (Chest)."""
    if not _SQLITE_AVAILABLE:
        logger.warning(f"  Local SQLite unavailable ({_SQLITE_IMPORT_ERROR}); skipping local mirror.")
        return 0
    changed = 0
    for (msg_id, block_idx, qty, note) in posts:
        for req_id in iter_request_ids(msg_id, block_idx, qty):
            try:
                row = _get_auction_request_by_id(req_id)
            except Exception as exc:
                logger.warning(f"  Local SQLite unavailable ({exc}); skipping local mirror.")
                return changed
            if not row:
                logger.warning(f"  [missing] {req_id} not in local SQLite (skipped).")
                continue
            src = (row.get("canonical_item") or row.get("item") or "").strip()
            cat_for_canon = target_category or row.get("category") or "Relic"
            new_canon = canonicalize_item_name(src, cat_for_canon)
            already = (row.get("canonical_item") or "") == new_canon and (
                not target_category or (row.get("category") or "") == target_category
            )
            if already:
                logger.info(f"  [skip] {req_id} already correct locally | {new_canon}")
                continue
            if not live:
                logger.info(
                    f"  [dry-run] SQLite update {req_id}: '{row.get('category')}/{src}' -> "
                    f"'{target_category or row.get('category')}/{new_canon}'"
                )
                changed += 1
                continue
            _update_auction_request_item(req_id, new_canon, new_canon, target_category)
            changed += 1
    return changed


# --------------------------------------------------------------------------- #
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backfill/migrate pre-catalog #guild-auction posts into the Chest + Ymir catalog."
    )
    parser.add_argument("--live", action="store_true", help="Commit mutations (default is dry-run).")
    parser.add_argument("--supabase-only", action="store_true", help="Skip the local SQLite mirror.")
    args = parser.parse_args()
    live = args.live

    logger.info("=" * 78)
    logger.info("Auction channel backfill / migration  [%s]", "LIVE" if live else "DRY-RUN")
    logger.info("=" * 78)

    conn = get_pg_connection()
    if not conn:
        logger.error("Could not connect to Supabase PostgreSQL. Aborting.")
        sys.exit(1)

    cur = conn.cursor()
    try:
        guild_uuid = get_guild_id(cur) or "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0"
        logger.info(f"Canonical guild: {guild_uuid}")

        member_map = load_member_map(cur)
        logger.info(f"Loaded {len(member_map)} member identities from Supabase.")

        backfill_units = build_backfill_units(member_map)

        logger.info("-" * 78)
        logger.info(
            f"STEP 1/3 - Backfill {len(BACKFILL_BIDS)} pre-catalog bid(s) [{len(backfill_units)} unit row(s)]"
        )
        sb_ins = supabase_backfill(cur, backfill_units, live)
        sqlite_ins = 0
        if not args.supabase_only:
            if live and _SQLITE_AVAILABLE:
                _init_auction_tables()
            sqlite_ins = sqlite_backfill(backfill_units, live)

        logger.info("-" * 78)
        logger.info("STEP 2/3 - Migrate 'Ymir's Radiant Orange Chest' from Relic to Chest (flat)")
        sb_chest = supabase_migrate_chest(cur, live)
        sqlite_chest = 0 if args.supabase_only else sqlite_migrate(MIGRATE_CHEST_POSTS, "Chest", live)

        logger.info("-" * 78)
        logger.info("STEP 3/3 - Normalize 'Ymir's Wing' base to 'Ymir's Wings'")
        sb_wing = supabase_normalize_wings(cur, live)
        sqlite_wing = 0 if args.supabase_only else sqlite_migrate(NORMALIZE_WING_POSTS, None, live)

        if live:
            conn.commit()
            logger.info("Committed all Supabase mutations.")
        else:
            conn.rollback()
            logger.info("DRY-RUN complete - nothing committed. Re-run with --live to apply.")
    except Exception as exc:
        conn.rollback()
        logger.error(f"Aborted and rolled back Supabase transaction: {exc}", exc_info=True)
        sys.exit(1)
    finally:
        try:
            cur.close()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass

    logger.info("=" * 78)
    logger.info(f"Supabase - backfilled {sb_ins}, chest-migrated {sb_chest}, wing-normalized {sb_wing}")
    if not args.supabase_only:
        logger.info(f"SQLite   - backfilled {sqlite_ins}, chest-migrated {sqlite_chest}, wing-normalized {sqlite_wing}")
        logger.info(
            "Sheets   - changed rows flagged sheet_synced=0; the running bot reconciles them within ~30s."
        )
    logger.info("=" * 78)


if __name__ == "__main__":
    main()
