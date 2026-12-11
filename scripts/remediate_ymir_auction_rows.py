#!/usr/bin/env python3
"""
scripts/remediate_ymir_auction_rows.py

One-off remediation for Ymir relic / chest auction rows whose stored tier is
either unrecoverable or mis-filed. Fully idempotent; DRY-RUN by default.

Invariant: a Ymir relic takes EXACTLY one tier, and only PHY or Magic, and
PHY / Magic are DISTINCT items -- so an unknown tier can never be inferred. A
batch of #guild-auction posts predated the rule and stored bogus tiers ("Sage",
"Omniverse") or glued the tier into the base ("Ymir's Crown PHY: Sage").

Classification, applied to every auction_requests row whose item / canonical_item
mentions "ymir":

  SKIP     already correct: trailing tier is PHY / Magic, or an already-canonical
           Chest. Also skipped: 'Awarded' (protected) and already-'Cancelled' rows.
  CHEST    item text mentions "chest" -> category 'Chest', item & canonical_item
           'Ymir's Radiant Orange Chest' (flat, tier-less category).
  RECOVER  relic base embeds a PHY / Magic token ("Ymir's Crown PHY: <bogus>")
           -> "<canonical base>: PHY|Magic" (the tier IS knowable from the base).
  CANCEL   relic whose trailing tier is neither PHY nor Magic and whose base has
           no embedded token -> the real tier is unknowable, so the row is
           cancelled (status='Cancelled'). Rows are NEVER deleted: deletes do not
           propagate (both stores sync with INSERT ... ON CONFLICT DO UPDATE).

Self-contained on purpose: this one-off embeds its own copy of the parser tier
rules so it behaves identically regardless of which services.auction_parser.py
revision happens to be deployed on the target host.

Mirrors every change into the bot-local SQLite unless --supabase-only is given.
Run the live pass ON THE VM so both Supabase and the bot's live SQLite are updated.

Usage:
    python scripts/remediate_ymir_auction_rows.py                   # dry-run
    python scripts/remediate_ymir_auction_rows.py --supabase-only   # dry-run, Supabase only
    python scripts/remediate_ymir_auction_rows.py --live            # apply
    python scripts/remediate_ymir_auction_rows.py --live --supabase-only
"""

import os
import re
import sys
import argparse
import logging
from collections import Counter

from dotenv import load_dotenv

# Ensure repo root is importable
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

from services.supabase_service import get_pg_connection

try:
    from db.guild_auction import (
        init_auction_tables as _init_auction_tables,
        get_auction_request_by_id as _get_auction_request_by_id,
        update_auction_request_item as _update_auction_request_item,
        update_auction_request_status as _update_auction_request_status,
    )
    _SQLITE_AVAILABLE = True
    _SQLITE_IMPORT_ERROR = ""
except Exception as _err:  # pragma: no cover - environment dependent
    _SQLITE_AVAILABLE = False
    _SQLITE_IMPORT_ERROR = str(_err)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("RemediateYmir")


# --------------------------------------------------------------------------- #
# Parser constants (mirrored verbatim from services/auction_parser.py)
# --------------------------------------------------------------------------- #
MULTI_WORD_RELIC_TIERS = [
    "ice coffin",
    "sword tomb",
    "shadow shackle",
]

SINGLE_WORD_RELIC_TIERS = [
    "sage", "divine", "devine", "aurora", "celestial", "omniverse", "destiny",
    "reflection", "edgefall", "anchor", "plague", "evernight", "shadow",
    "eclipse", "purity", "ignis", "lithos", "injunction", "awakened",
    "lucidity", "eternal", "gloom", "judex", "dictum", "chrono", "axis",
    "sanctum", "runewheel", "mythic", "legendary", "ancient", "phy", "magic",
]

ALL_RELIC_TIERS = sorted(
    MULTI_WORD_RELIC_TIERS + SINGLE_WORD_RELIC_TIERS, key=lambda s: len(s), reverse=True
)

RE_RELIC_TIER_PATTERN = re.compile(
    r"(?i)(?:[:\-\s]+)\b(" + "|".join(re.escape(t) for t in ALL_RELIC_TIERS) + r")\b\s*$"
)

# A PHY / Magic token glued to the end of a base name (e.g. the "PHY" in
# "Ymir's Crown PHY"), used to detect double-tier inputs such as "Ymir's Crown PHY: Sage".
RE_YIMIR_TIER_SUFFIX = re.compile(r"(?i)(?:[:\-\s]+)(phy|magic)\s*$")

YMIR_RELIC_TIERS = ("PHY", "Magic")
_YMIR_TIER_SET = {t.lower() for t in YMIR_RELIC_TIERS}

YMIR_BASE_ALIAS_MAP = {
    "ymir's crown": "Ymir's Crown",
    "ymirs crown": "Ymir's Crown",
    "ymir crown": "Ymir's Crown",
    "ymir's wing": "Ymir's Wings",
    "ymir's wings": "Ymir's Wings",
    "ymirs wing": "Ymir's Wings",
    "ymirs wings": "Ymir's Wings",
    "ymir wing": "Ymir's Wings",
    "ymir wings": "Ymir's Wings",
    "ymir's emblem": "Ymir's Emblem",
    "ymirs emblem": "Ymir's Emblem",
    "ymir emblem": "Ymir's Emblem",
    "ymir's pendant": "Ymir's Pendant",
    "ymirs pendant": "Ymir's Pendant",
    "ymir pendant": "Ymir's Pendant",
}

CHEST_CANONICAL = "Ymir's Radiant Orange Chest"


def normalize_relic_tier(raw_tier):
    """Canonicalizes a raw relic tier token (e.g. 'phy' -> 'PHY', 'devine' -> 'Divine')."""
    rt = (raw_tier or "").lower().strip()
    if rt in ("divine", "devine"):
        return "Divine"
    if rt == "phy":
        return "PHY"
    if rt in ("ice coffin", "sword tomb", "shadow shackle"):
        return " ".join(w.capitalize() for w in rt.split())
    return rt.capitalize()


def normalize_ymir_base(base_name):
    """Returns the canonical Ymir base name if the input is a recognized Ymir base, else None."""
    if not base_name:
        return None
    b = base_name.replace("\u2019", "'").replace("`", "'")
    b = re.sub(r"[:\-_~|]+$", "", b)
    key = re.sub(r"\s+", " ", b).strip().lower()
    return YMIR_BASE_ALIAS_MAP.get(key)


def classify_row(category, item, canonical_item, status):
    """
    Classifies one auction_requests row.

    Returns (action, target_item, target_category, reason) where action is one of
    'skip' | 'chest' | 'recover' | 'cancel'.
    """
    src = (canonical_item or item or "").strip()
    low = src.replace("\u2019", "'").lower()
    if "ymir" not in low:
        return ("skip", None, None, "not a Ymir row")

    st = (status or "").strip().lower()
    if st == "awarded":
        return ("skip", None, None, "Awarded (protected)")
    if st == "cancelled":
        return ("skip", None, None, "already Cancelled")

    # R1 - Chest is a flat, tier-less category; "chest" anywhere in the item text.
    if "chest" in low:
        if (category or "").strip().lower() == "chest" and (canonical_item or "").strip() == CHEST_CANONICAL:
            return ("skip", None, None, "already canonical Chest")
        return ("chest", CHEST_CANONICAL, "Chest", "Chest item mis-filed under another category")

    # Relic rows.
    tier_match = RE_RELIC_TIER_PATTERN.search(src)
    if not tier_match:
        return ("cancel", None, None, "no recognized tier")

    tier_norm = normalize_relic_tier(tier_match.group(1))
    base = re.sub(r"[:\-_~|()\[\]]+$", "", src[: tier_match.start()].strip()).strip()

    # R2 - the base itself carries a PHY / Magic token (double-tier input).
    embedded = RE_YIMIR_TIER_SUFFIX.search(base)
    if embedded:
        canonical_base = normalize_ymir_base(base[: embedded.start()].strip(" :-_~|"))
        if canonical_base:
            recovered = f"{canonical_base}: {normalize_relic_tier(embedded.group(1))}"
            if (canonical_item or "").strip() == recovered and (item or "").strip() == recovered:
                return ("skip", None, None, "already recovered")
            return ("recover", recovered, "Relic", f"tier recoverable from base token '{embedded.group(1)}'")

    # Already valid: canonical Ymir base + PHY / Magic tier.
    if normalize_ymir_base(base) and tier_norm.lower() in _YMIR_TIER_SET:
        return ("skip", None, None, "already valid PHY/Magic")

    # R3 - unknowable tier.
    return ("cancel", None, None, f"unknowable tier '{tier_norm}'")


# --------------------------------------------------------------------------- #
# Supabase (SSOT)
# --------------------------------------------------------------------------- #
def supabase_has_column(cur, table, column):
    cur.execute(
        """
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s AND column_name = %s
        """,
        (table, column),
    )
    return cur.fetchone() is not None


def load_supabase_rows(cur):
    cur.execute(
        """
        SELECT request_id, category, item, canonical_item, status
        FROM public.auction_requests
        WHERE item ILIKE %s OR canonical_item ILIKE %s
        ORDER BY request_id ASC
        """,
        ("%ymir%", "%ymir%"),
    )
    return cur.fetchall()


def build_plan(rows):
    plan = []
    for request_id, category, item, canonical_item, status in rows:
        action, target_item, target_category, reason = classify_row(category, item, canonical_item, status)
        plan.append({
            "request_id": request_id,
            "category": category,
            "item": item,
            "canonical_item": canonical_item,
            "status": status,
            "action": action,
            "target_item": target_item,
            "target_category": target_category,
            "reason": reason,
        })
    return plan


def report_plan(plan):
    actionable = [e for e in plan if e["action"] != "skip"]
    grouped = Counter(e["action"] for e in actionable)

    logger.info("-" * 78)
    logger.info("PLAN  total Ymir rows scanned: %d", len(plan))
    logger.info("      actionable: CHEST=%d  RECOVER=%d  CANCEL=%d  (skipped=%d)",
                grouped.get("chest", 0), grouped.get("recover", 0),
                grouped.get("cancel", 0), len(plan) - len(actionable))

    for action, title in (("chest", "CHEST  (reclassify -> Chest / %s)" % CHEST_CANONICAL),
                          ("recover", "RECOVER (relic tier recoverable)"),
                          ("cancel", "CANCEL (unknowable tier -> status='Cancelled')")):
        entries = [e for e in actionable if e["action"] == action]
        if not entries:
            continue
        logger.info("-" * 78)
        logger.info("%s  [%d]", title, len(entries))
        for e in entries:
            cur_desc = "%s | %s" % (e["category"], e["canonical_item"] or e["item"])
            if action == "cancel":
                logger.info("  %-40s %s  -> Cancelled   (%s)", e["request_id"], cur_desc, e["reason"])
            else:
                logger.info("  %-40s %s  -> %s | %s", e["request_id"], cur_desc,
                            e["target_category"], e["target_item"])

    skips = [e for e in plan if e["action"] == "skip"]
    if skips:
        logger.info("-" * 78)
        logger.info("SKIP  [%d]", len(skips))
        for e in skips:
            logger.info("  %-40s %s | %s  (%s)", e["request_id"], e["category"],
                        e["canonical_item"] or e["item"], e["reason"])


def supabase_apply(cur, plan, live, has_sheet_synced):
    counts = Counter()
    for e in plan:
        action = e["action"]
        if action == "skip":
            continue
        request_id = e["request_id"]
        if not live:
            counts[action] += 1
            continue
        if action == "chest":
            cur.execute(
                """
                UPDATE public.auction_requests
                SET category = 'Chest', item = %s, canonical_item = %s, updated_at = now()
                WHERE request_id = %s AND status <> 'Awarded'
                """,
                (e["target_item"], e["target_item"], request_id),
            )
        elif action == "recover":
            cur.execute(
                """
                UPDATE public.auction_requests
                SET item = %s, canonical_item = %s, updated_at = now()
                WHERE request_id = %s AND status <> 'Awarded'
                """,
                (e["target_item"], e["target_item"], request_id),
            )
        elif action == "cancel":
            sync_clause = ", sheet_synced = 0" if has_sheet_synced else ""
            cur.execute(
                f"""
                UPDATE public.auction_requests
                SET status = 'Cancelled', updated_at = now(){sync_clause}
                WHERE request_id = %s AND status <> 'Awarded'
                """,
                (request_id,),
            )
        counts[action] += int(cur.rowcount or 0)
    return counts


# --------------------------------------------------------------------------- #
# Local SQLite mirror (bot-side; live DB resolves to <repo>/data/onboarding.db)
# --------------------------------------------------------------------------- #
def sqlite_apply(plan, live):
    if not _SQLITE_AVAILABLE:
        logger.warning("  Local SQLite unavailable (%s); skipping local mirror.", _SQLITE_IMPORT_ERROR)
        return Counter()
    counts = Counter()
    for e in plan:
        action = e["action"]
        if action == "skip":
            continue
        request_id = e["request_id"]
        try:
            row = _get_auction_request_by_id(request_id)
        except Exception as exc:
            logger.warning("  Local SQLite unavailable (%s); skipping local mirror.", exc)
            return counts
        if not row:
            logger.info("  [missing] %s not in local SQLite (skipped).", request_id)
            continue
        if (row.get("status") or "").strip().lower() == "awarded":
            logger.info("  [skip] %s is Awarded locally (protected).", request_id)
            continue
        if not live:
            counts[action] += 1
            continue
        if action == "cancel":
            _update_auction_request_status(request_id, "Cancelled")
        else:
            _update_auction_request_item(request_id, e["target_item"], e["target_item"], e["target_category"])
        counts[action] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(
        description="Remediate Ymir auction rows: reclassify mis-filed Chests, recover embedded PHY/Magic tiers, cancel unknowable tiers."
    )
    parser.add_argument("--live", action="store_true", help="Commit mutations (default is dry-run).")
    parser.add_argument("--supabase-only", action="store_true", help="Skip the local SQLite mirror.")
    args = parser.parse_args()
    live = args.live

    logger.info("=" * 78)
    logger.info("Ymir auction row remediation  [%s]", "LIVE" if live else "DRY-RUN")
    logger.info("=" * 78)

    conn = get_pg_connection()
    if not conn:
        logger.error("Could not connect to Supabase PostgreSQL. Aborting.")
        sys.exit(1)

    cur = conn.cursor()
    try:
        has_sheet_synced = supabase_has_column(cur, "auction_requests", "sheet_synced")

        rows = load_supabase_rows(cur)
        logger.info("Scanned %d Ymir auction row(s) in Supabase.", len(rows))

        plan = build_plan(rows)
        report_plan(plan)

        logger.info("-" * 78)
        sb_counts = supabase_apply(cur, plan, live, has_sheet_synced)
        sqlite_counts = Counter()
        if not args.supabase_only:
            if live and _SQLITE_AVAILABLE:
                _init_auction_tables()
            sqlite_counts = sqlite_apply(plan, live)

        if live:
            conn.commit()
            logger.info("Committed Supabase mutations.")
        else:
            conn.rollback()
            logger.info("DRY-RUN complete - nothing committed. Re-run with --live to apply.")
    except Exception as exc:
        conn.rollback()
        logger.error("Aborted and rolled back Supabase transaction: %s", exc, exc_info=True)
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
    logger.info("Supabase - chest: %d, recover: %d, cancel: %d",
                sb_counts.get("chest", 0), sb_counts.get("recover", 0), sb_counts.get("cancel", 0))
    if not args.supabase_only:
        logger.info("SQLite   - chest: %d, recover: %d, cancel: %d",
                    sqlite_counts.get("chest", 0), sqlite_counts.get("recover", 0), sqlite_counts.get("cancel", 0))
        logger.info("Sheets   - changed rows flagged sheet_synced=0; the running bot reconciles them within ~30s.")
    logger.info("=" * 78)


if __name__ == "__main__":
    main()
