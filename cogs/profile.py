import os
import re
import time
from datetime import datetime, timezone, timedelta
import logging
import json
import asyncio
from collections import Counter
from typing import Optional, List, Any, Dict, Union, Tuple, Callable, Literal
import discord
from discord import app_commands
from discord.ext import commands, tasks

import database
import config
from services import ai_vision, sheets as sheets_service, supabase_service
from cogs.attendance import find_class_role
from services.discord_utils import (
    is_officer,
    revalidate_guild_member,
    enforce_bot_channel,
    EphemeralAutoCloseView,
    UserEphemeralManager,
    get_attachment_size_bytes,
    ResilientView,
)

logger = logging.getLogger("ProfileCog")


CLASS_EMBLEMS = {
    # Swordsman line
    "lord knight": "<:knight:1556167006279962695>",
    "knight": "<:knight:1556167006279962695>",
    "swordsman": "<:knight:1556167006279962695>",
    "paladin": "<:crusader:1556167007815204935>",
    "crusader": "<:crusader:1556167007815204935>",
    # Mage / Sage line
    "high wizard": "<:wizard:1556167010222739477>",
    "wizard": "<:wizard:1556167010222739477>",
    "mage": "<:wizard:1556167010222739477>",
    "warlock": "<:wizard:1556167010222739477>",
    "professor": "<:prof:1558548705374634045>",
    "prof": "<:prof:1558548705374634045>",
    "sage": "<:prof:1558548705374634045>",
    "sorcerer": "<:prof:1558548705374634045>",
    # Druid line
    "druid": "<:kanos:1556167012097589340>",
    # Archer line
    "sniper": "<:hunter:1556167024848412672>",
    "hunter": "<:hunter:1556167024848412672>",
    "archer": "<:hunter:1556167024848412672>",
    "ranger": "<:hunter:1556167024848412672>",
    "bard": "<:bard:1556167026752618496>",
    "clown": "<:bard:1556167026752618496>",
    "minstrel": "<:bard:1556167026752618496>",
    "dancer": "<:dancer:1556167029814202388>",
    "gypsy": "<:dancer:1556167029814202388>",
    "wanderer": "<:dancer:1556167029814202388>",
    # Acolyte line
    "high priest": "<:priest:1556167014488346634>",
    "priest": "<:priest:1556167014488346634>",
    "acolyte": "<:priest:1556167014488346634>",
    "archbishop": "<:priest:1556167014488346634>",
    "champion": "<:monk:1556167016803733525>",
    "monk": "<:monk:1556167016803733525>",
    "shura": "<:monk:1556167016803733525>",
    # Thief line
    "assassin cross": "<:assassin:1556167031756165152>",
    "assassin x": "<:assassin:1556167031756165152>",
    "sinx": "<:assassin:1556167031756165152>",
    "sin x": "<:assassin:1556167031756165152>",
    "assassin": "<:assassin:1556167031756165152>",
    "thief": "<:assassin:1556167031756165152>",
    "guillotine cross": "<:assassin:1556167031756165152>",
    "stalker": "<:stalker:1558548709657022575>",
    "shadow chaser": "<:stalker:1558548709657022575>",
    "rogue": "<:stalker:1558548709657022575>",
    # Merchant line
    "whitesmith": "<:blacksmith:1556167020431675403>",
    "blacksmith": "<:blacksmith:1556167020431675403>",
    "merchant": "<:blacksmith:1556167020431675403>",
    "mechanic": "<:blacksmith:1556167020431675403>",
    "creator": "<:alchemist:1556167022558187522>",
    "alchemist": "<:alchemist:1556167022558187522>",
    "genetic": "<:alchemist:1556167022558187522>",
    # Gunslinger line
    "rebel": "<:rebel:1556167033706774641>",
    "nightwatch": "<:rebel:1556167033706774641>",
    "gunslinger": "<:rebel:1556167033706774641>",
}


# B22-F04: Module-level compiled regexes for Ult Skill and Revert keyword detection
RE_REVERT_KEYWORD = re.compile(r"\b(revert|reverting)\b", re.IGNORECASE)
RE_ULT_KEYWORD = re.compile(r"\b(ult|ultimate|ult\s*skill|ultimate\s*skill|for\s*ult)\b", re.IGNORECASE)

HOSTED_CLASS_ICONS = {
    "lord knight": "https://cdn.discordapp.com/emojis/1556167006279962695.png",
    "paladin": "https://cdn.discordapp.com/emojis/1556167007815204935.png",
    "high wizard": "https://cdn.discordapp.com/emojis/1556167010222739477.png",
    "professor": "https://cdn.discordapp.com/emojis/1558548705374634045.png",
    "prof": "https://cdn.discordapp.com/emojis/1558548705374634045.png",
    "sage": "https://cdn.discordapp.com/emojis/1558548705374634045.png",
    "druid": "https://cdn.discordapp.com/emojis/1556167012097589340.png",
    "high priest": "https://cdn.discordapp.com/emojis/1556167014488346634.png",
    "champion": "https://cdn.discordapp.com/emojis/1556167016803733525.png",
    "whitesmith": "https://cdn.discordapp.com/emojis/1556167020431675403.png",
    "creator": "https://cdn.discordapp.com/emojis/1556167022558187522.png",
    "sniper": "https://cdn.discordapp.com/emojis/1556167024848412672.png",
    "bard": "https://cdn.discordapp.com/emojis/1556167026752618496.png",
    "dancer": "https://cdn.discordapp.com/emojis/1556167029814202388.png",
    "assassin x": "https://cdn.discordapp.com/emojis/1556167031756165152.png",
    "stalker": "https://cdn.discordapp.com/emojis/1558548709657022575.png",
    "rogue": "https://cdn.discordapp.com/emojis/1558548709657022575.png",
    "rebel": "https://cdn.discordapp.com/emojis/1556167033706774641.png",
}


def get_class_icon_url(class_name: Optional[str]) -> Optional[str]:
    """Returns hosted CDN URL for the circular class emblem icon."""
    if not class_name:
        return None
    c_lower = str(class_name).strip().lower()
    for key, url in HOSTED_CLASS_ICONS.items():
        if key in c_lower:
            return url
    return None


def sanitize_class_name(val: Any) -> Optional[str]:
    """
    Returns cleaned single class name, or None if empty, N/A, None, or Adventurer.
    Strictly enforces single-class rule: if input contains multiple classes (e.g. 'Whitesmith, Champion'
    or 'Lord Knight / Druid'), it extracts the primary valid single class.
    """
    if not val:
        return None
    s = str(val).strip()
    if s.lower() in ("n/a", "none", "adventurer", "null", ""):
        return None
    if any(sep in s for sep in (",", "/", "&")):
        parts = [p.strip() for p in re.split(r"[,/&]+", s) if p.strip()]
        for p in parts:
            if p.lower() not in ("n/a", "none", "adventurer", "null", ""):
                return p
        return None
    return s


def get_class_badge(class_name: Optional[str]) -> str:
    """Returns stylized Ragnarok job emblem emoji and formatted job name."""
    clean_cls = sanitize_class_name(class_name)
    if not clean_cls:
        return "🔰 Adventurer"
    c_lower = clean_cls.lower()
    emblem = "🔰"
    for key, emo in CLASS_EMBLEMS.items():
        if key in c_lower:
            emblem = emo
            break
    formatted = clean_cls.title()
    return f"{emblem} {formatted}"


WEAPON_ONLY_CLASSES = {
    "archer", "hunter", "sniper",
    "wizard", "high wizard", "mage",
    "rebel", "gunslinger",
    "bard", "dancer", "clown", "gypsy"
}


def is_weapon_only_class(class_name: Optional[str]) -> bool:
    """
    Returns True if the class exclusively uses two-handed weapons and cannot equip a shield (e.g. HW, Sniper, Rebel).
    Classes that can equip shields or off-hand weapons (Paladin, Priest, Champion, LK, Whitesmith, Druid, Assassin, etc.) return False.
    """
    if not class_name:
        return False
    clean = str(class_name).strip().lower()
    return any(w_cls in clean for w_cls in WEAPON_ONLY_CLASSES)


def render_stat_bar(val: float, max_val: float, length: int = 10) -> str:
    """Renders a sleek unicode progress gauge (e.g. ██████░░░░)."""
    if max_val <= 0 or val <= 0:
        return "░" * length
    ratio = min(max(val / max_val, 0.0), 1.0)
    filled = int(round(ratio * length))
    filled = min(max(filled, 0), length)
    return "█" * filled + "░" * (length - filled)


def get_prestige_tier(gear_rating: int, rank: Any = None) -> dict:
    """
    Evaluates player's prestige combat tier calibrated strictly to real guild gear ratings:
    - Mythic S-Tier: gear >= 50,000 -> Radiant Gold (#F59E0B)
    - Diamond A-Tier: gear >= 40,000 -> Cyan Diamond (#06B6D4)
    - Veteran B-Tier: gear >= 30,000 -> Royal Sapphire (#3B82F6)
    - Member C-Tier: gear < 30,000 -> Slate Indigo (#6366F1)
    """
    if gear_rating >= 50000:
        return {
            "tier_name": "MYTHIC S-TIER",
            "tier_badge": "👑 **`[MYTHIC S-TIER]`**",
            "color": discord.Color.from_rgb(245, 158, 11),  # Radiant Gold
            "pct_label": "Top Tier"
        }
    elif gear_rating >= 40000:
        return {
            "tier_name": "DIAMOND A-TIER",
            "tier_badge": "💎 **`[DIAMOND A-TIER]`**",
            "color": discord.Color.from_rgb(6, 182, 212),   # Cyan Diamond
            "pct_label": "A-Tier Elite"
        }
    elif gear_rating >= 30000:
        return {
            "tier_name": "VETERAN B-TIER",
            "tier_badge": "⚔️ **`[VETERAN B-TIER]`**",
            "color": discord.Color.from_rgb(59, 130, 246),  # Royal Sapphire
            "pct_label": "B-Tier Veteran"
        }
    else:
        return {
            "tier_name": "MEMBER C-TIER",
            "tier_badge": "🛡️ **`[MEMBER C-TIER]`**",
            "color": discord.Color.from_rgb(99, 102, 241),  # Slate Indigo
            "pct_label": "Active Member"
        }


def resolve_stat_value(
    primary: Optional[dict],
    secondary: Optional[dict],
    key: str,
    default: Any = 0,
    parser: Optional[Callable[[Any], Any]] = None,
    aliases: Optional[tuple[str, ...]] = None
) -> Any:
    """
    Resolves a stat value with strict precedence (primary > secondary) preserving explicit 0 (B08-F18).
    Distinguishes missing/None/empty string from explicit 0.
    """
    keys = (key,) + (aliases or ())
    if primary and isinstance(primary, dict):
        for k in keys:
            if k in primary and primary[k] is not None:
                val = primary[k]
                if str(val).strip() != "":
                    if parser:
                        try:
                            return parser(val)
                        except (ValueError, TypeError):
                            continue
                    return val

    if secondary and isinstance(secondary, dict):
        for k in keys:
            if k in secondary and secondary[k] is not None:
                val = secondary[k]
                if str(val).strip() != "":
                    if parser:
                        try:
                            return parser(val)
                        except (ValueError, TypeError):
                            continue
                    return val

    return default


def resolve_hybrid_modifier(
    result: Optional[dict],
    existing: Optional[dict],
    sheet_data: Optional[dict],
    field_keys: tuple[str, ...],
    aggregate_val: float,
    is_primary_aggregate_side: bool
) -> float:
    """
    Resolves a hybrid typed modifier (e.g. pdmg_bonus, mdmg_bonus, patk_percent, matk_percent) (B08-F13):
    1. Checks if field was explicitly observed in OCR result (is not None and not empty).
    2. If not observed in result, checks existing saved profile (is not None and not empty).
    3. If not in existing, checks sheet_data (is not None and not empty).
    4. Only if missing from all sources, falls back to aggregate inference:
       (aggregate_val if is_primary_aggregate_side else 0.0).
    """
    if result and isinstance(result, dict):
        for k in field_keys:
            if k in result and result[k] is not None and str(result[k]).strip() != "":
                try:
                    return float(str(result[k]).replace("%", "").strip())
                except (ValueError, TypeError):
                    pass

    if existing and isinstance(existing, dict):
        for k in field_keys:
            if k in existing and existing[k] is not None and str(existing[k]).strip() != "":
                try:
                    return float(str(existing[k]).replace("%", "").strip())
                except (ValueError, TypeError):
                    pass

    if sheet_data and isinstance(sheet_data, dict):
        for k in field_keys:
            if k in sheet_data and sheet_data[k] is not None and str(sheet_data[k]).strip() != "":
                try:
                    return float(str(sheet_data[k]).replace("%", "").strip())
                except (ValueError, TypeError):
                    pass

    return aggregate_val if is_primary_aggregate_side else 0.0


def build_scanned_profile_data(
    result: dict,
    sheet_data: Optional[dict] = None,
    existing: Optional[dict] = None,
    app_mem: Optional[dict] = None,
    mapped_ign: Optional[str] = None,
    author: Optional[Any] = None,
    known_class: Optional[str] = None,
    map_entry: Optional[dict] = None,
) -> dict:
    """
    Authoritative builder for scanned character profile payloads across DM, #stat-check, and /profile.
    Preserves:
    - Member identity and IGN mapping
    - OCR-extracted title precedence (B08-F16)
    - Independent hybrid modifier resolution without aggregate overwrites (B08-F13)
    - All 9 secondary PvP fields across all scan channels (B08-F17)
    - Legitimate zero values and explicit resets
    """
    sheet_data = sheet_data or {}
    existing = existing or {}
    app_mem = app_mem or {}
    map_entry = map_entry or {}
    display_name = getattr(author, "display_name", str(author)) if author else ""

    ign = mapped_ign or app_mem.get("ign") or result.get("ign") or existing.get("ign") or display_name
    cls_name = (
        sanitize_class_name(result.get("class")) or
        sanitize_class_name(sheet_data.get("class")) or
        sanitize_class_name(known_class) or
        sanitize_class_name(map_entry.get("class")) or
        sanitize_class_name(existing.get("game_class")) or
        sanitize_class_name(existing.get("class")) or
        "Adventurer"
    )

    has_combat = bool(
        result.get("hp") or
        result.get("base_atk") or
        result.get("base_matk") or
        result.get("dmg_bonus") or
        result.get("atk_matk_percent") or
        result.get("pdmg_bonus") or
        result.get("mdmg_bonus") or
        result.get("patk_percent") or
        result.get("matk_percent") or
        result.get("def") or
        result.get("mdef")
    )
    combat_source = result if has_combat else {}

    # Resilient stat resolution: New OCR values > 0 take priority, while omitted/zero OCR defaults preserve existing valid stats
    res_hp = 0
    try:
        raw_hp = combat_source.get("hp")
        if raw_hp:
            res_hp = int(float(str(raw_hp).replace(",", "")))
    except Exception:
        res_hp = 0
    hp = res_hp if res_hp > 0 else resolve_stat_value(existing, sheet_data, "hp", default=0, parser=lambda v: int(float(str(v).replace(",", ""))))

    res_batk = 0
    try:
        raw_batk = combat_source.get("base_atk")
        if raw_batk:
            res_batk = int(float(str(raw_batk).replace(",", "")))
    except Exception:
        res_batk = 0

    res_bmatk = 0
    try:
        raw_bmatk = combat_source.get("base_matk")
        if raw_bmatk:
            res_bmatk = int(float(str(raw_bmatk).replace(",", "")))
    except Exception:
        res_bmatk = 0

    res_pdef = 0
    try:
        raw_pdef = combat_source.get("p_def") or combat_source.get("def")
        if raw_pdef:
            res_pdef = int(float(str(raw_pdef).replace(",", "")))
    except Exception:
        res_pdef = 0
    p_def = res_pdef if res_pdef > 0 else resolve_stat_value(existing, sheet_data, "p_def", default=0, parser=lambda v: int(float(str(v).replace(",", ""))), aliases=("def",))

    res_mdef = 0
    try:
        raw_mdef = combat_source.get("m_def") or combat_source.get("mdef")
        if raw_mdef:
            res_mdef = int(float(str(raw_mdef).replace(",", "")))
    except Exception:
        res_mdef = 0
    m_def = res_mdef if res_mdef > 0 else resolve_stat_value(existing, sheet_data, "m_def", default=0, parser=lambda v: int(float(str(v).replace(",", ""))), aliases=("mdef",))

    has_dmg_bonus_in_result = bool(result.get("dmg_bonus") or result.get("pdmg_bonus") or result.get("mdmg_bonus"))
    if has_dmg_bonus_in_result:
        dmg_b = resolve_stat_value(combat_source, existing, "dmg_bonus", default=0.0, parser=lambda v: float(str(v).replace("%", "").strip()))
    else:
        dmg_b = resolve_stat_value(existing, sheet_data, "dmg_bonus", default=0.0, parser=lambda v: float(str(v).replace("%", "").strip()))

    has_atk_pct_in_result = bool(result.get("atk_matk_percent") or result.get("patk_percent") or result.get("matk_percent") or result.get("atk_percent"))
    if has_atk_pct_in_result:
        atk_pct = resolve_stat_value(combat_source, existing, "atk_matk_percent", default=0.0, parser=lambda v: float(str(v).replace("%", "").strip()))
    else:
        atk_pct = resolve_stat_value(existing, sheet_data, "atk_matk_percent", default=0.0, parser=lambda v: float(str(v).replace("%", "").strip()))

    res_gear = 0
    try:
        raw_g = result.get("gear_rating") if result.get("gear_rating") is not None else result.get("gear")
        if raw_g:
            res_gear = int(float(str(raw_g).replace(",", "")))
    except Exception:
        res_gear = 0
    gear_rating = res_gear if res_gear > 0 else resolve_stat_value(existing, sheet_data, "gear_rating", default=0, parser=lambda v: int(float(str(v).replace(",", ""))), aliases=("gear",))

    res_agg = 0
    try:
        raw_agg = result.get("aggressive")
        if raw_agg:
            res_agg = int(raw_agg)
    except Exception:
        res_agg = 0
    aggressive = res_agg if res_agg > 0 else resolve_stat_value(existing, sheet_data, "aggressive", default=0, parser=int)

    res_def_rating = 0
    try:
        raw_def_rating = result.get("defensive")
        if raw_def_rating:
            res_def_rating = int(raw_def_rating)
    except Exception:
        res_def_rating = 0
    defensive = res_def_rating if res_def_rating > 0 else resolve_stat_value(existing, sheet_data, "defensive", default=0, parser=int)

    is_magic_cls = ai_vision.is_magic_class(cls_name)
    is_hybrid_cls = not is_magic_cls and ai_vision.is_hybrid_class(cls_name)

    if is_magic_cls:
        pdmg_val = 0.0
        if has_dmg_bonus_in_result:
            mdmg_val = resolve_stat_value(combat_source, existing, "mdmg_bonus", default=dmg_b, parser=float, aliases=("dmg_bonus",))
        else:
            mdmg_val = resolve_stat_value(existing, sheet_data, "mdmg_bonus", default=dmg_b, parser=float, aliases=("dmg_bonus",))
        patk_p_val = 0.0
        if has_atk_pct_in_result:
            matk_p_val = resolve_stat_value(combat_source, existing, "matk_percent", default=atk_pct, parser=float, aliases=("atk_matk_percent",))
        else:
            matk_p_val = resolve_stat_value(existing, sheet_data, "matk_percent", default=atk_pct, parser=float, aliases=("atk_matk_percent",))
        base_atk = 0
        base_matk = resolve_stat_value(combat_source, existing, "base_matk", default=0, parser=lambda v: int(float(str(v).replace(",", ""))))
    elif is_hybrid_cls:
        base_atk = resolve_stat_value(combat_source, existing, "base_atk", default=0, parser=lambda v: int(float(str(v).replace(",", ""))))
        base_matk = resolve_stat_value(combat_source, existing, "base_matk", default=0, parser=lambda v: int(float(str(v).replace(",", ""))))
        source_for_hybrid = combat_source if (has_dmg_bonus_in_result or has_atk_pct_in_result) else existing
        pdmg_val = resolve_hybrid_modifier(
            source_for_hybrid, existing, sheet_data,
            field_keys=("pdmg_bonus",),
            aggregate_val=dmg_b,
            is_primary_aggregate_side=(base_atk >= base_matk)
        )
        mdmg_val = resolve_hybrid_modifier(
            source_for_hybrid, existing, sheet_data,
            field_keys=("mdmg_bonus",),
            aggregate_val=dmg_b,
            is_primary_aggregate_side=(base_matk > base_atk)
        )
        # B06-F06: result.get("patk_percent") or result.get("atk_percent")
        patk_p_val = resolve_hybrid_modifier(
            source_for_hybrid, existing, sheet_data,
            field_keys=("patk_percent", "atk_percent"),
            aggregate_val=atk_pct,
            is_primary_aggregate_side=(base_atk >= base_matk)
        )
        matk_p_val = resolve_hybrid_modifier(
            source_for_hybrid, existing, sheet_data,
            field_keys=("matk_percent",),
            aggregate_val=atk_pct,
            is_primary_aggregate_side=(base_matk > base_atk)
        )
    else:  # pure physical
        if has_dmg_bonus_in_result:
            pdmg_val = resolve_stat_value(combat_source, existing, "pdmg_bonus", default=dmg_b, parser=float, aliases=("dmg_bonus",))
        else:
            pdmg_val = resolve_stat_value(existing, sheet_data, "pdmg_bonus", default=dmg_b, parser=float, aliases=("dmg_bonus",))
        mdmg_val = 0.0

        if has_atk_pct_in_result:
            patk_p_val = resolve_stat_value(combat_source, existing, "patk_percent", default=atk_pct, parser=float, aliases=("atk_percent", "atk_matk_percent"))
        else:
            patk_p_val = resolve_stat_value(existing, sheet_data, "patk_percent", default=atk_pct, parser=float, aliases=("atk_percent", "atk_matk_percent"))
        matk_p_val = 0.0
        base_matk = 0
        base_atk = resolve_stat_value(combat_source, existing, "base_atk", default=0, parser=lambda v: int(float(str(v).replace(",", ""))))

    existing_role = existing.get("role")
    role = existing_role or sheet_data.get("role") or ("DPS" if base_atk >= 3800 or base_matk >= 3800 else "UTILITY")

    # Title resolution: result > sheet_data > existing (B08-F16)
    title = (
        sheets_service.sanitize_title(result.get("title")) or
        sheets_service.sanitize_title(sheet_data.get("title")) or
        sheets_service.sanitize_title(existing.get("title")) or
        ""
    )

    is_refine = bool(result.get("is_refine_screen", False))
    has_extracted_enh = bool(result.get("enhancement_weapon") or result.get("enhancement_accessories") or result.get("enhancement_armor"))
    if is_refine and not has_extracted_enh:
        wep_enh = str(existing.get("enhancement_weapon") or sheet_data.get("enhancement_weapon") or "").strip()
        acce_enh = str(existing.get("enhancement_accessories") or sheet_data.get("enhancement_accessories") or "").strip()
        arm_enh = str(existing.get("enhancement_armor") or sheet_data.get("enhancement_armor") or "").strip()
    else:
        wep_enh = str(result.get("enhancement_weapon") or existing.get("enhancement_weapon") or sheet_data.get("enhancement_weapon") or "").strip()
        acce_enh = str(result.get("enhancement_accessories") or existing.get("enhancement_accessories") or sheet_data.get("enhancement_accessories") or "").strip()
        arm_enh = str(result.get("enhancement_armor") or existing.get("enhancement_armor") or sheet_data.get("enhancement_armor") or "").strip()

    # All 9 secondary PvP fields (B08-F17) - preserve existing/sheet when not visible in this upload
    has_sec_in_result = any(
        result.get(k) is not None and float(str(result.get(k, 0)).replace("%", "").strip() or 0) > 0
        for k in (
            "demi_human_dmg", "medium_dmg", "reduction_druid", "reduction_merchant",
            "reduction_mage", "pdmg_reduction", "mdmg_reduction", "medium_reduction",
            "demi_human_reduction"
        )
    )
    sec_source = result if has_sec_in_result else existing
    sec_fallback = existing if has_sec_in_result else sheet_data

    demi_human_dmg = resolve_stat_value(sec_source, sec_fallback, "demi_human_dmg", default=0.0, parser=float)
    medium_dmg = resolve_stat_value(sec_source, sec_fallback, "medium_dmg", default=0.0, parser=float)
    reduction_druid = resolve_stat_value(sec_source, sec_fallback, "reduction_druid", default=0.0, parser=float)
    reduction_merchant = resolve_stat_value(sec_source, sec_fallback, "reduction_merchant", default=0.0, parser=float)
    reduction_mage = resolve_stat_value(sec_source, sec_fallback, "reduction_mage", default=0.0, parser=float)
    pdmg_reduction = resolve_stat_value(sec_source, sec_fallback, "pdmg_reduction", default=0.0, parser=float)
    mdmg_reduction = resolve_stat_value(sec_source, sec_fallback, "mdmg_reduction", default=0.0, parser=float)
    medium_reduction = resolve_stat_value(sec_source, sec_fallback, "medium_reduction", default=0.0, parser=float)
    demi_human_reduction = resolve_stat_value(sec_source, sec_fallback, "demi_human_reduction", default=0.0, parser=float)

    previous_ign = existing.get("previous_ign") or app_mem.get("previous_ign") or ""
    build = sheet_data.get("build") or existing.get("build") or ""

    return {
        "ign": ign,
        "class": cls_name,
        "hp": hp,
        "base_atk": base_atk,
        "base_matk": base_matk,
        "p_def": p_def,
        "m_def": m_def,
        "def": p_def,
        "mdef": m_def,
        "pdmg_bonus": pdmg_val,
        "mdmg_bonus": mdmg_val,
        "patk_percent": patk_p_val,
        "matk_percent": matk_p_val,
        "dmg_bonus": dmg_b,
        "atk_matk_percent": atk_pct,
        "gear_rating": gear_rating,
        "gear": gear_rating,
        "aggressive": aggressive,
        "defensive": defensive,
        "role": role,
        "title": title,
        "previous_ign": previous_ign,
        "build": build,
        "enhancement_weapon": wep_enh,
        "enhancement_accessories": acce_enh,
        "enhancement_armor": arm_enh,
        "demi_human_dmg": demi_human_dmg,
        "medium_dmg": medium_dmg,
        "reduction_druid": reduction_druid,
        "reduction_merchant": reduction_merchant,
        "reduction_mage": reduction_mage,
        "pdmg_reduction": pdmg_reduction,
        "mdmg_reduction": mdmg_reduction,
        "medium_reduction": medium_reduction,
        "demi_human_reduction": demi_human_reduction,
    }


def build_profile_embed(
    target: discord.User,
    guild_id: int,
    profile_data: dict,
    sheet_data: Optional[dict] = None,
    growth_deltas: Optional[dict] = None
) -> discord.Embed:
    """Builds the Prestige Edition Character Card embed with dynamic tier coloring, RPG gauges, and diff-glow growth."""
    activity = database.get_member_activity(target.id, guild_id)
    sheet_data = sheet_data or {}

    ign = profile_data.get("ign") or getattr(target, "display_name", str(target))
    game_class = (
        sanitize_class_name(profile_data.get("class")) or
        sanitize_class_name(profile_data.get("game_class")) or
        sanitize_class_name(sheet_data.get("class")) or
        "Adventurer"
    )
    class_badge = get_class_badge(game_class)
    title = sheets_service.sanitize_title(profile_data.get("title")) or sheets_service.sanitize_title(sheet_data.get("title")) or "Ragnarok Member"
    raw_gear = profile_data.get("gear_rating") if profile_data.get("gear_rating") is not None else profile_data.get("gear")
    try:
        parsed_gear = int(float(str(raw_gear).replace(",", ""))) if raw_gear else 0
    except Exception:
        parsed_gear = 0

    if parsed_gear > 0:
        gear_int = parsed_gear
    else:
        gear_int = resolve_stat_value(sheet_data, {}, "gear_rating", default=0, parser=lambda v: int(float(str(v).replace(",", ""))), aliases=("gear",))

    build = profile_data.get("build") or sheet_data.get("build")

    # 1. Division badge
    division = profile_data.get("division") or sheet_data.get("division") or ""
    div_str = ""
    if division:
        if "elite" in str(division).lower():
            div_str = "⚔️ **Elite Division**"
        elif "sub" in str(division).lower():
            div_str = "🛡️ **Sub Division**"
        else:
            div_str = f"🏛️ **{division}**"

    # 2. Role badge
    role_str = profile_data.get("role") or sheet_data.get("role")
    if role_str and str(role_str).strip().upper() in ("DPS", "UTILITY"):
        role_clean = str(role_str).strip().upper()
        role_badge = f"⚔️ **`DPS`**" if role_clean == "DPS" else f"🛡️ **`UTILITY`**"
    else:
        role_badge = "*Role Unset*"

    # 3. Build badge
    if build and str(build).strip().lower() not in ("n/a", "none", ""):
        build_display = f"🔮 **Build**: `{str(build).strip()}`"
    else:
        build_display = "🔮 **Build**: *Standard*"

    # Prestige Tier (strictly for border color)
    server_rank = activity.get("rank")
    tier_info = get_prestige_tier(gear_int, server_rank)

    # Line 1: Badges (Class Emblem • Division • Role • Build)
    line1_parts = [class_badge]
    if div_str:
        line1_parts.append(div_str)
    line1_parts.append(role_badge)
    line1_parts.append(build_display)
    line1 = "  •  ".join(line1_parts)

    # Line 2: Title Rank & Gear Rating Gauge
    gear_gauge = render_stat_bar(gear_int, 80000, length=10)
    if gear_int > 0:
        line2 = f"🎖️ *{title}*  •  🌟 **Gear Rating**: **`{gear_int:,}`**  `{gear_gauge}`"
    else:
        line2 = f"🎖️ *{title}*"

    # Option 1: Subtle previous IGN line under Line 2
    prev_ign = str(
        profile_data.get("previous_ign") or
        sheet_data.get("previous_ign") or
        ""
    ).strip()

    desc_lines = [line1, line2]
    if prev_ign and prev_ign.lower() != ign.strip().lower():
        desc_lines.append(f"*(Prev IGN: {prev_ign})*")

    embed = discord.Embed(
        title=f"{game_class.title()}  •  {ign}",
        description="\n".join(desc_lines),
        color=tier_info["color"]
    )

    if hasattr(target, "display_avatar") and target.display_avatar:
        embed.set_thumbnail(url=target.display_avatar.url)
    elif getattr(target, "avatar", None):
        embed.set_thumbnail(url=target.avatar.url)

    hp = resolve_stat_value(profile_data, sheet_data, "hp", default=0, parser=lambda v: int(float(str(v).replace(",", ""))))
    base_atk = resolve_stat_value(profile_data, sheet_data, "base_atk", default=0, parser=lambda v: int(float(str(v).replace(",", ""))))
    base_matk = resolve_stat_value(profile_data, sheet_data, "base_matk", default=0, parser=lambda v: int(float(str(v).replace(",", ""))))
    p_def = resolve_stat_value(profile_data, sheet_data, "p_def", default=0, parser=lambda v: int(float(str(v).replace(",", ""))), aliases=("def",))
    m_def = resolve_stat_value(profile_data, sheet_data, "m_def", default=0, parser=lambda v: int(float(str(v).replace(",", ""))), aliases=("mdef",))
    pdmg_b = resolve_stat_value(profile_data, sheet_data, "pdmg_bonus", default=0.0, parser=lambda v: float(str(v).replace("%", "").strip()))
    mdmg_b = resolve_stat_value(profile_data, sheet_data, "mdmg_bonus", default=0.0, parser=lambda v: float(str(v).replace("%", "").strip()))
    patk_p = resolve_stat_value(profile_data, sheet_data, "patk_percent", default=0.0, parser=lambda v: float(str(v).replace("%", "").strip()), aliases=("atk_percent",))
    matk_p = resolve_stat_value(profile_data, sheet_data, "matk_percent", default=0.0, parser=lambda v: float(str(v).replace("%", "").strip()))
    legacy_dmg = resolve_stat_value(profile_data, sheet_data, "dmg_bonus", default=0.0, parser=lambda v: float(str(v).replace("%", "").strip()))
    legacy_pct = resolve_stat_value(profile_data, sheet_data, "atk_matk_percent", default=0.0, parser=lambda v: float(str(v).replace("%", "").strip()))

    # 1. Vitality & Defense Field (length=6 to prevent orphan wrapping)
    hp_str = f"**HP**: `{hp:,}`" if hp else "**HP**: *Not set*"
    def_str = f"**P.DEF**: `{p_def:,}`\n**M.DEF**: `{m_def:,}`" if (p_def or m_def) else "**DEF**: *Not set*"
    hp_meter = render_stat_bar(hp, 200000, length=6)
    embed.add_field(
        name="❤️ Vitality & Defense",
        value=f"{hp_str}\n{def_str}\n`{hp_meter}`",
        inline=True
    )

    # 2. Combat Offense & 3. Damage & Modifiers Fields
    is_magic = ai_vision.is_magic_class(game_class)
    is_hybrid = not is_magic and ai_vision.is_hybrid_class(game_class)

    if is_hybrid:
        atk_p_str = f"`{base_atk:,}`" if base_atk else "`0`"
        atk_m_str = f"`{base_matk:,}`" if base_matk else "`0`"
        offense_gauge = render_stat_bar(max(base_atk, base_matk), 5000, length=6)
        pct_display = f"**PATK%**: `+{patk_p:.2f}%` • **MATK%**: `+{matk_p:.2f}%`"
        embed.add_field(
            name="⚔️ Combat Offense",
            value=f"**P.ATK**: {atk_p_str}\n**M.ATK**: {atk_m_str}\n{pct_display}\n`{offense_gauge}`",
            inline=True
        )

        pdmg_val = pdmg_b if pdmg_b else (legacy_dmg if not is_magic else 0.0)
        mdmg_val = mdmg_b if mdmg_b else 0.0
        dmg_header = f"**PDMG**: `+{pdmg_val:.2f}%` • **MDMG**: `+{mdmg_val:.2f}%`"
        dmg_val_for_bar = max(pdmg_val, mdmg_val)
        dmg_meter = render_stat_bar(dmg_val_for_bar, 75.0, length=6)

        embed.add_field(
            name="💥 Damage & Modifiers",
            value=f"{dmg_header}\n`{dmg_meter}`",
            inline=True
        )

    elif is_magic:
        atk_str = f"`{base_matk:,}`" if base_matk else "`0`"
        pct_str = f"`+{matk_p:.2f}%`" if matk_p else (f"`+{legacy_pct:.2f}%`" if legacy_pct else "`0.00%`")
        offense_gauge = render_stat_bar(base_matk, 5000, length=6)
        embed.add_field(
            name="⚔️ Combat Offense",
            value=f"**M.ATK**: {atk_str}\n**M.ATK%**: {pct_str}\n`{offense_gauge}`",
            inline=True
        )

        mdmg_val = mdmg_b if mdmg_b else legacy_dmg
        dmg_str = f"**MDMG Bonus**:\n`+{mdmg_val:.2f}%`" if mdmg_val else "**MDMG Bonus**: *0.00%*"
        dmg_meter = render_stat_bar(mdmg_val, 75.0, length=6)
        embed.add_field(
            name="💥 Damage & Modifiers",
            value=f"{dmg_str}\n`{dmg_meter}`",
            inline=True
        )

    else: # pure physical
        atk_str = f"`{base_atk:,}`" if base_atk else "`0`"
        pct_str = f"`+{patk_p:.2f}%`" if patk_p else (f"`+{legacy_pct:.2f}%`" if legacy_pct else "`0.00%`")
        offense_gauge = render_stat_bar(base_atk, 5000, length=6)
        embed.add_field(
            name="⚔️ Combat Offense",
            value=f"**P.ATK**: {atk_str}\n**ATK%**: {pct_str}\n`{offense_gauge}`",
            inline=True
        )

        pdmg_val = pdmg_b if pdmg_b else legacy_dmg
        dmg_str = f"**PDMG Bonus**:\n`+{pdmg_val:.2f}%`" if pdmg_val else "**PDMG Bonus**: *0.00%*"
        dmg_meter = render_stat_bar(pdmg_val, 75.0, length=6)
        embed.add_field(
            name="💥 Damage & Modifiers",
            value=f"{dmg_str}\n`{dmg_meter}`",
            inline=True
        )

    # 4. Equipment Enhancements
    wep_enh = profile_data.get("enhancement_weapon") or sheet_data.get("enhancement_weapon") or ""
    acce_enh = profile_data.get("enhancement_accessories") or sheet_data.get("enhancement_accessories") or ""
    arm_enh = profile_data.get("enhancement_armor") or sheet_data.get("enhancement_armor") or ""

    def format_badge_enh(val: Any) -> str:
        if not val:
            return ""
        s = str(val).strip()
        if not s or s.lower() in ("none", "n/a", "0"):
            return ""
        parts = [p.strip() for p in re.split(r"[\/,]+", s) if p.strip()]
        nums = [re.sub(r"[^\d]", "", p) for p in parts]
        valid_nums = [n for n in nums if n and int(n) > 0]
        if not valid_nums:
            return ""
        return " / ".join(f"+{n}" for n in valid_nums)

    wep_display = format_badge_enh(wep_enh)
    acce_display = format_badge_enh(acce_enh)
    arm_display = format_badge_enh(arm_enh)

    if wep_display or acce_display or arm_display:
        enh_parts = []
        if wep_display:
            wep_label = "⚔️ **Weapon**" if is_weapon_only_class(game_class) else "⚔️ **Weapon / Shield**"
            enh_parts.append(f"{wep_label}: `{wep_display}`")
        if acce_display:
            enh_parts.append(f"💍 **Accessories**: `{acce_display}`")
        if arm_display:
            enh_parts.append(f"🛡️ **Armor**: `{arm_display}`")
        embed.add_field(
            name="🔨 Gear Enhancements",
            value="   •   ".join(enh_parts),
            inline=False
        )

    # 4. Secondary PvP Modifiers & Reductions (B08-F17, B08-F18)
    demi_human_dmg = resolve_stat_value(profile_data, sheet_data, "demi_human_dmg", default=0.0, parser=float)
    medium_dmg = resolve_stat_value(profile_data, sheet_data, "medium_dmg", default=0.0, parser=float)
    pdmg_red = resolve_stat_value(profile_data, sheet_data, "pdmg_reduction", default=0.0, parser=float)
    mdmg_red = resolve_stat_value(profile_data, sheet_data, "mdmg_reduction", default=0.0, parser=float)
    medium_red = resolve_stat_value(profile_data, sheet_data, "medium_reduction", default=0.0, parser=float)
    demi_human_red = resolve_stat_value(profile_data, sheet_data, "demi_human_reduction", default=0.0, parser=float)
    red_druid = resolve_stat_value(profile_data, sheet_data, "reduction_druid", default=0.0, parser=float)
    red_merchant = resolve_stat_value(profile_data, sheet_data, "reduction_merchant", default=0.0, parser=float)
    red_mage = resolve_stat_value(profile_data, sheet_data, "reduction_mage", default=0.0, parser=float)

    has_sec_stats = any(v > 0 for v in (demi_human_dmg, medium_dmg, pdmg_red, mdmg_red, medium_red, demi_human_red, red_druid, red_merchant, red_mage))
    if has_sec_stats:
        sec_lines = [
            f"🎯 **PvP Offense**: Demi-Human: `+{demi_human_dmg:.2f}%` • Medium: `+{medium_dmg:.2f}%`",
            f"🛡️ **Mitigation**: P.RED: `+{pdmg_red:.2f}%` • M.RED: `+{mdmg_red:.2f}%` • Med: `+{medium_red:.2f}%` • D.Human: `+{demi_human_red:.2f}%`",
            f"⚔️ **Class Red.**: Merchant: `+{red_merchant:.2f}%` • Druid: `+{red_druid:.2f}%` • Mage: `+{red_mage:.2f}%`"
        ]
        embed.add_field(
            name="⚔️ Secondary PvP Modifiers",
            value="\n".join(sec_lines),
            inline=False
        )

    # 4b. Combat Ratings (Aggressive & Defensive)
    aggressive = resolve_stat_value(profile_data, sheet_data, "aggressive", default=0, parser=int)
    defensive = resolve_stat_value(profile_data, sheet_data, "defensive", default=0, parser=int)
    if aggressive > 0 or defensive > 0:
        embed.add_field(
            name="⚔️ Combat Ratings",
            value=f"**Aggressive**: `{aggressive:,}`  •  **Defensive**: `{defensive:,}`",
            inline=False
        )

    # 5. Stat Gains / Upgrade Growth Delta Section (Wrapped in diff code block for native green glow)
    if growth_deltas and any(growth_deltas.values()):
        diff_lines = []
        if growth_deltas.get("hp"):
            diff_lines.append(f"+ ❤️ Max HP: +{growth_deltas['hp']['diff']:,}")
        if growth_deltas.get("atk"):
            diff_lines.append(f"+ ⚔️ {growth_deltas['atk']['label']}: +{growth_deltas['atk']['diff']:,}")
        if growth_deltas.get("dmg_bonus"):
            diff_lines.append(f"+ 💥 DMG Bonus: +{growth_deltas['dmg_bonus']['diff']:.2f}%")
        if growth_deltas.get("atk_pct"):
            diff_lines.append(f"+ ⚡ ATK/M.ATK %: +{growth_deltas['atk_pct']['diff']:.2f}%")
        if growth_deltas.get("gear"):
            diff_lines.append(f"+ 🌟 Gear Rating: +{growth_deltas['gear']['diff']:,}")
        if growth_deltas.get("wep_enh"):
            label_name = "Weapon" if is_weapon_only_class(game_class) else "Weapon / Shield"
            diff_lines.append(f"+ ⚔️ {label_name} Enhancement: +{growth_deltas['wep_enh']['diff']}")

        if diff_lines:
            embed.add_field(
                name="📈 Stat Growth (Since Last Scan)",
                value=f"```diff\n" + "\n".join(diff_lines) + "\n```",
                inline=False
            )

    # Dynamic Data Freshness Timestamp
    updated_at_val = profile_data.get("updated_at")
    if updated_at_val:
        try:
            if isinstance(updated_at_val, (int, float)):
                embed.timestamp = datetime.fromtimestamp(updated_at_val, tz=timezone.utc)
            else:
                dt = datetime.strptime(str(updated_at_val)[:19], "%Y-%m-%d %H:%M:%S")
                embed.timestamp = dt.replace(tzinfo=timezone.utc)
        except Exception:
            pass

    embed.set_footer(text="LUNARIS Profile • Choose Role & Edit Stats below")
    return embed


class StatEditModal(discord.ui.Modal):
    def __init__(
        self,
        user_id: int,
        guild_id: int,
        current_profile: Optional[dict] = None,
        target_user: Optional[discord.User] = None,
        sheet_data: Optional[dict] = None,
        parent_view: Optional["ProfileView"] = None
    ):
        super().__init__(title="⚔️ Edit Character Combat Stats")
        self.user_id = user_id
        self.guild_id = guild_id
        self.current_profile = current_profile or {}
        self.target_user = target_user
        self.sheet_data = sheet_data or {}
        self.parent_view = parent_view

        app_mem = database.get_member_by_user_id(self.user_id) or {}
        sheet_mapping = sheets_service.get_sheet_mapping_members()
        map_entry = sheet_mapping.get(str(self.user_id)) or {}
        game_class = (
            sanitize_class_name(self.sheet_data.get("class")) or
            sanitize_class_name(map_entry.get("class")) or
            sanitize_class_name(self.current_profile.get("class")) or
            sanitize_class_name(self.current_profile.get("game_class")) or
            sanitize_class_name(app_mem.get("current_class")) or
            ""
        )
        self.game_class = game_class

        is_hybrid = ai_vision.is_hybrid_class(game_class)
        is_magic = not is_hybrid and ai_vision.is_magic_class(game_class)
        self.is_hybrid = is_hybrid
        self.is_magic = is_magic

        # 1. Max HP Input
        hp = resolve_stat_value(self.current_profile, self.sheet_data, "hp", default=0, parser=int)
        self.hp_input = discord.ui.TextInput(
            label="Max HP",
            placeholder="e.g. 80529",
            default=str(hp) if hp else "",
            required=False,
            max_length=10
        )
        self.add_item(self.hp_input)

        # 2. Attack Input (M.ATK for Magic, ATK for Physical, ATK / M.ATK for Hybrid) (B08-F14)
        b_atk = resolve_stat_value(self.current_profile, self.sheet_data, "base_atk", default=0, parser=int)
        b_matk = resolve_stat_value(self.current_profile, self.sheet_data, "base_matk", default=0, parser=int)

        if is_magic:
            self.atk_input = discord.ui.TextInput(
                label="Base M.ATK",
                placeholder="e.g. 3162",
                default=str(b_matk) if b_matk else "",
                required=False,
                max_length=15
            )
        elif is_hybrid:
            default_atk = f"{b_atk} / {b_matk}" if (b_atk or b_matk) else ""
            self.atk_input = discord.ui.TextInput(
                label="Base ATK / M.ATK (e.g. 3318 / 1572 or single)",
                placeholder="e.g. 3318 / 1572",
                default=default_atk,
                required=False,
                max_length=25
            )
        else:
            self.atk_input = discord.ui.TextInput(
                label="Base ATK",
                placeholder="e.g. 2850",
                default=str(b_atk) if b_atk else "",
                required=False,
                max_length=15
            )
        self.add_item(self.atk_input)

        # 3. Defense Input
        p_def = resolve_stat_value(self.current_profile, self.sheet_data, "p_def", default=0, parser=int, aliases=("def",))
        m_def = resolve_stat_value(self.current_profile, self.sheet_data, "m_def", default=0, parser=int, aliases=("mdef",))
        def_default = f"{p_def} / {m_def}" if (p_def or m_def) else ""
        self.defense_input = discord.ui.TextInput(
            label="DEF / M.DEF (separated by /)",
            placeholder="e.g. 515 / 362",
            default=def_default,
            required=False,
            max_length=20
        )
        self.add_item(self.defense_input)

        # 4. Damage Bonus Input (B08-F14)
        pdmg = resolve_stat_value(self.current_profile, self.sheet_data, "pdmg_bonus", default=0.0, parser=float, aliases=(("dmg_bonus",) if not is_magic else ()))
        mdmg = resolve_stat_value(self.current_profile, self.sheet_data, "mdmg_bonus", default=0.0, parser=float, aliases=(("dmg_bonus",) if is_magic else ()))

        if is_magic:
            self.bonus_input = discord.ui.TextInput(
                label="MDMG Bonus %",
                placeholder="e.g. 41.02%",
                default=f"{mdmg:.2f}%" if mdmg else "",
                required=False,
                max_length=15
            )
        elif is_hybrid:
            default_bonus = f"{pdmg:.2f}% / {mdmg:.2f}%" if (pdmg or mdmg) else ""
            self.bonus_input = discord.ui.TextInput(
                label="PDMG% / MDMG% Bonus (e.g. 31.15 / 15.00)",
                placeholder="e.g. 31.15 / 15.00",
                default=default_bonus,
                required=False,
                max_length=25
            )
        else:
            self.bonus_input = discord.ui.TextInput(
                label="PDMG Bonus %",
                placeholder="e.g. 31.70%",
                default=f"{pdmg:.2f}%" if pdmg else "",
                required=False,
                max_length=15
            )
        self.add_item(self.bonus_input)

        # 5. ATK% / MATK% Input (B08-F14)
        patk_pct = resolve_stat_value(self.current_profile, self.sheet_data, "patk_percent", default=0.0, parser=float, aliases=(("atk_percent", "atk_matk_percent") if not is_magic else ()))
        matk_pct = resolve_stat_value(self.current_profile, self.sheet_data, "matk_percent", default=0.0, parser=float, aliases=(("atk_matk_percent",) if is_magic else ()))

        if is_magic:
            self.pct_input = discord.ui.TextInput(
                label="M.ATK %",
                placeholder="e.g. 18.50%",
                default=f"{matk_pct:.2f}%" if matk_pct else "",
                required=False,
                max_length=15
            )
        elif is_hybrid:
            default_pct = f"{patk_pct:.2f}% / {matk_pct:.2f}%" if (patk_pct or matk_pct) else ""
            self.pct_input = discord.ui.TextInput(
                label="PATK% / MATK% (e.g. 20.52 / 10.00 or single)",
                placeholder="e.g. 20.52 / 10.00",
                default=default_pct,
                required=False,
                max_length=25
            )
        else:
            self.pct_input = discord.ui.TextInput(
                label="ATK %",
                placeholder="e.g. 13.00%",
                default=f"{patk_pct:.2f}%" if patk_pct else "",
                required=False,
                max_length=15
            )
        self.add_item(self.pct_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            hp_val = int("".join(c for c in self.hp_input.value if c.isdigit()) or 0)

            # Parse Attack (B08-F14)
            if self.is_magic:
                atk_val = 0
                matk_val = int("".join(c for c in self.atk_input.value if c.isdigit()) or 0)
            elif self.is_hybrid:
                raw_atk = str(self.atk_input.value or "")
                if "/" in raw_atk:
                    atk_parts = [p.strip() for p in raw_atk.split("/")]
                    atk_val = int("".join(c for c in atk_parts[0] if c.isdigit()) or 0) if atk_parts[0] else 0
                    matk_val = int("".join(c for c in atk_parts[1] if c.isdigit()) or 0) if len(atk_parts) > 1 and atk_parts[1] else 0
                else:
                    tokens = [p.strip() for p in raw_atk.split() if p.strip()]
                    atk_val = int("".join(c for c in tokens[0] if c.isdigit()) or 0) if len(tokens) > 0 else 0
                    matk_val = int("".join(c for c in tokens[1] if c.isdigit()) or 0) if len(tokens) > 1 else 0
            else:
                atk_val = int("".join(c for c in self.atk_input.value if c.isdigit()) or 0)
                matk_val = 0

            # Parse DEF / MDEF
            raw_def = str(self.defense_input.value or "")
            if "/" in raw_def:
                def_parts = [p.strip() for p in raw_def.split("/")]
                p_def = int("".join(c for c in def_parts[0] if c.isdigit()) or 0) if def_parts[0] else 0
                m_def = int("".join(c for c in def_parts[1] if c.isdigit()) or 0) if len(def_parts) > 1 and def_parts[1] else 0
            else:
                def_tokens = [p.strip() for p in raw_def.split() if p.strip()]
                p_def = int("".join(c for c in def_tokens[0] if c.isdigit()) or 0) if len(def_tokens) > 0 else 0
                m_def = int("".join(c for c in def_tokens[1] if c.isdigit()) or 0) if len(def_tokens) > 1 else 0

            # Parse DMG Bonus (B08-F14)
            if self.is_magic:
                pdmg_val = 0.0
                bonus_nums = re.findall(r"\d+(?:\.\d+)?", self.bonus_input.value or "")
                mdmg_val = float(bonus_nums[0]) if bonus_nums else 0.0
            elif self.is_hybrid:
                raw_bonus = str(self.bonus_input.value or "")
                if "/" in raw_bonus:
                    parts = raw_bonus.split("/")
                    b0 = re.findall(r"\d+(?:\.\d+)?", parts[0])
                    b1 = re.findall(r"\d+(?:\.\d+)?", parts[1]) if len(parts) > 1 else []
                    pdmg_val = float(b0[0]) if b0 else 0.0
                    mdmg_val = float(b1[0]) if b1 else 0.0
                else:
                    bonus_nums = re.findall(r"\d+(?:\.\d+)?", raw_bonus)
                    pdmg_val = float(bonus_nums[0]) if len(bonus_nums) > 0 else 0.0
                    mdmg_val = float(bonus_nums[1]) if len(bonus_nums) > 1 else 0.0
            else:
                bonus_nums = re.findall(r"\d+(?:\.\d+)?", self.bonus_input.value or "")
                pdmg_val = float(bonus_nums[0]) if bonus_nums else 0.0
                mdmg_val = 0.0

            # Parse ATK% / MATK% (B08-F14)
            if self.is_magic:
                patk_pct_val = 0.0
                pct_nums = re.findall(r"\d+(?:\.\d+)?", self.pct_input.value or "")
                matk_pct_val = float(pct_nums[0]) if pct_nums else 0.0
            elif self.is_hybrid:
                raw_pct = str(self.pct_input.value or "")
                if "/" in raw_pct:
                    parts = raw_pct.split("/")
                    p0 = re.findall(r"\d+(?:\.\d+)?", parts[0])
                    p1 = re.findall(r"\d+(?:\.\d+)?", parts[1]) if len(parts) > 1 else []
                    patk_pct_val = float(p0[0]) if p0 else 0.0
                    matk_pct_val = float(p1[0]) if p1 else 0.0
                else:
                    pct_nums = re.findall(r"\d+(?:\.\d+)?", raw_pct)
                    patk_pct_val = float(pct_nums[0]) if len(pct_nums) > 0 else 0.0
                    matk_pct_val = float(pct_nums[1]) if len(pct_nums) > 1 else 0.0
            else:
                pct_nums = re.findall(r"\d+(?:\.\d+)?", self.pct_input.value or "")
                patk_pct_val = float(pct_nums[0]) if pct_nums else 0.0
                matk_pct_val = 0.0

            # Get player info
            app_mem = database.get_member_by_user_id(self.user_id) or {}
            ign_map = database.get_member_ign_map()
            mapped_info = ign_map.get(str(self.user_id)) or {}
            mapped_ign = mapped_info.get("ign") or database.get_setting(f"user_ign_map_{self.user_id}")
            final_ign = self.current_profile.get("ign") or app_mem.get("ign") or mapped_ign or (self.sheet_data.get("ign") if self.sheet_data else None) or interaction.user.display_name
            game_class = self.game_class or "Adventurer"
            existing_role = self.current_profile.get("role") or self.sheet_data.get("role")
            existing_gear = int(self.current_profile.get("gear_rating") or self.sheet_data.get("gear_rating") or self.sheet_data.get("gear") or 0)
            existing_title = self.current_profile.get("title") or self.sheet_data.get("title") or ""
            existing_build = self.current_profile.get("build") or self.sheet_data.get("build")
            existing_wep = str(self.current_profile.get("enhancement_weapon") or self.sheet_data.get("enhancement_weapon") or "").strip()
            existing_acce = str(self.current_profile.get("enhancement_accessories") or self.sheet_data.get("enhancement_accessories") or "").strip()
            existing_arm = str(self.current_profile.get("enhancement_armor") or self.sheet_data.get("enhancement_armor") or "").strip()

            profile_data = {
                "ign": final_ign,
                "class": game_class,
                "hp": hp_val,
                "base_atk": atk_val,
                "base_matk": matk_val,
                "p_def": p_def,
                "m_def": m_def,
                "pdmg_bonus": pdmg_val,
                "mdmg_bonus": mdmg_val,
                "patk_percent": patk_pct_val,
                "matk_percent": matk_pct_val,
                "dmg_bonus": mdmg_val if self.is_magic else (pdmg_val if pdmg_val > 0 else mdmg_val),
                "atk_matk_percent": matk_pct_val if self.is_magic else (patk_pct_val if patk_pct_val > 0 else matk_pct_val),
                "gear_rating": existing_gear,
                "gear": existing_gear,
                "role": existing_role,
                "title": existing_title,
                "build": existing_build,
                "enhancement_weapon": existing_wep,
                "enhancement_accessories": existing_acce,
                "enhancement_armor": existing_arm
            }

            # Preserve existing 9 secondary PvP fields (B08-F17)
            for pvp_key in (
                "demi_human_dmg", "medium_dmg", "reduction_druid", "reduction_merchant",
                "reduction_mage", "pdmg_reduction", "mdmg_reduction", "medium_reduction",
                "demi_human_reduction"
            ):
                profile_data[pvp_key] = resolve_stat_value(self.current_profile, self.sheet_data, pvp_key, default=0.0, parser=float)

            database.save_member_profile(self.user_id, self.guild_id, profile_data)

            # Background sync to Google Sheets
            if final_ign:
                asyncio.create_task(
                    asyncio.to_thread(sheets_service.update_sheet_member_stats, final_ign, profile_data)
                )

            # Update view state and sheet_data cache (B08-F18)
            self.current_profile.update(profile_data)
            self.sheet_data.update(profile_data)
            if self.parent_view:
                self.parent_view.profile_data.update(profile_data)
                if hasattr(self.parent_view, "sheet_data") and isinstance(self.parent_view.sheet_data, dict):
                    self.parent_view.sheet_data.update(profile_data)
                if hasattr(self.parent_view, "on_modal_submit"):
                    self.parent_view.on_modal_submit(interaction)
                if hasattr(self.parent_view, "role_select"):
                    for opt in self.parent_view.role_select.options:
                        opt.default = (opt.value == (existing_role or "").upper())
                if hasattr(self.parent_view, "class_select"):
                    cur_c = (self.parent_view.profile_data.get("class") or "").lower()
                    for opt in self.parent_view.class_select.options:
                        opt.default = (opt.value.lower() in cur_c or cur_c in opt.value.lower()) if cur_c else False

            target = self.target_user or interaction.user
            rendered_data = self.parent_view.profile_data if self.parent_view else profile_data
            new_embed = build_profile_embed(
                target=target,
                guild_id=self.guild_id,
                profile_data=rendered_data,
                sheet_data=self.sheet_data
            )

            cid = interaction.channel_id or (interaction.channel.id if interaction.channel else 0)
            sticky_id = database.get_setting(f"sticky_tutorial_msg_{cid}", "") if cid else ""
            is_sticky = bool(interaction.message and str(interaction.message.id) == str(sticky_id))

            if interaction.message and not is_sticky:
                edit_kwargs = {"embed": new_embed}
                if self.parent_view is not None:
                    edit_kwargs["view"] = self.parent_view
                await interaction.response.edit_message(**edit_kwargs)
                await interaction.followup.send("✅ Character Combat Stats updated!", ephemeral=True)
            else:
                await interaction.response.send_message(embed=new_embed, ephemeral=True)
        except Exception as e:
            logger.error(f"Error submitting stat edit modal: {e}", exc_info=True)
            if interaction.response.is_done():
                await interaction.followup.send(f"❌ Error saving stats: {e}", ephemeral=True)
            else:
                await interaction.response.send_message(f"❌ Error saving stats: {e}", ephemeral=True)


def normalize_enhancement_input(raw: str, expected_count: int = 1, min_val: int = 0, max_val: int = 200) -> str:
    """
    Parses user input like '60', '60/60', '50 50 51', '+50 / +50 / +51', 'Lv.50, Lv.50, Lv.51'.
    Supports single space, comma, and slash delimiters (B08-F15).
    Removes only explicitly supported prefixes: 'Lv.', 'Level', '+'.
    Validates that each token is a valid non-negative integer within [min_val, max_val].
    Rejects malformed, negative, out-of-range, or ambiguous component counts.
    If a single valid number is given and expected_count > 1, auto-replicates it (e.g. 60 -> 60 / 60).
    Is idempotent: normalize_enhancement_input('50 / 50 / 51', 3) == '50 / 50 / 51'.
    """
    if not raw or not str(raw).strip():
        return ""

    raw_str = str(raw).strip()
    tokens = [t.strip() for t in re.split(r"[/,\s]+", raw_str) if t.strip()]
    if not tokens:
        return ""

    cleaned_nums = []
    for tok in tokens:
        cleaned_tok = re.sub(r"^(?:lv\.?|level|\+)\s*", "", tok, flags=re.IGNORECASE)
        if not cleaned_tok.isdigit():
            return ""
        val = int(cleaned_tok)
        if val < min_val or val > max_val:
            return ""
        cleaned_nums.append(str(val))

    if not cleaned_nums:
        return ""

    if len(cleaned_nums) == 1 and expected_count > 1:
        cleaned_nums = cleaned_nums * expected_count
    elif len(cleaned_nums) != expected_count:
        return ""

    return " / ".join(cleaned_nums)


class GearEditModal(discord.ui.Modal):
    """Interactive Modal for editing Title Rank, Combat Gear Rating, and Enhancements directly."""
    def __init__(
        self,
        user_id: int,
        guild_id: int,
        current_profile: dict,
        target_user: discord.User,
        sheet_data: Optional[dict] = None,
        parent_view: Optional[Any] = None
    ):
        super().__init__(title="🛡️ Edit Gear Rating, Title & Enhancements")
        self.user_id = user_id
        self.guild_id = guild_id
        self.current_profile = current_profile or {}
        self.target_user = target_user
        self.sheet_data = sheet_data or {}
        self.parent_view = parent_view

        # 1. Title Input (Restricted to official DB!D153:D titles)
        cur_title = sheets_service.sanitize_title(self.sheet_data.get("title")) or sheets_service.sanitize_title(self.current_profile.get("title")) or ""
        self.title_input = discord.ui.TextInput(
            label="Title Rank",
            placeholder="e.g. Pathfinder II, Trailblazer I, Explorer V",
            default=cur_title,
            required=False,
            max_length=40
        )
        self.add_item(self.title_input)

        # 2. Combat Gear Rating Input
        cur_gear = self.current_profile.get("gear_rating") or self.sheet_data.get("gear_rating") or self.sheet_data.get("gear") or 0
        self.gear_input = discord.ui.TextInput(
            label="Combat Gear Rating",
            placeholder="e.g. 47493",
            default=str(cur_gear) if cur_gear else "",
            required=False,
            max_length=12
        )
        self.add_item(self.gear_input)

        # 3. Weapon Enhancement Input
        cur_wep = self.current_profile.get("enhancement_weapon") or self.sheet_data.get("enhancement_weapon") or ""
        modal_class = (
            sanitize_class_name(self.sheet_data.get("class")) or
            sanitize_class_name(self.current_profile.get("class")) or
            sanitize_class_name(self.current_profile.get("game_class")) or
            ""
        )
        if is_weapon_only_class(modal_class):
            wep_label = "Weapon Enhancement (+)"
            wep_placeholder = "e.g. 60"
        else:
            wep_label = "Weapon / Shield Enhancement (+)"
            wep_placeholder = "e.g. 60 or 60/50 (Weapon / Shield)"

        self.wep_input = discord.ui.TextInput(
            label=wep_label,
            placeholder=wep_placeholder,
            default=str(cur_wep) if cur_wep and str(cur_wep) != "0" else "",
            required=False,
            max_length=25
        )
        self.add_item(self.wep_input)

        # 4. Accessories Enhancement Input
        cur_acce = self.current_profile.get("enhancement_accessories") or self.sheet_data.get("enhancement_accessories") or ""
        self.acce_input = discord.ui.TextInput(
            label="Accessories Enhancement (+)",
            placeholder="e.g. 60/60 or 60",
            default=str(cur_acce) if cur_acce and str(cur_acce) != "0" else "",
            required=False,
            max_length=25
        )
        self.add_item(self.acce_input)

        # 5. Armor Enhancement Input
        cur_arm = self.current_profile.get("enhancement_armor") or self.sheet_data.get("enhancement_armor") or ""
        self.arm_input = discord.ui.TextInput(
            label="Armor / Cape / Shoes (+)",
            placeholder="e.g. 50/50/51 or 50",
            default=str(cur_arm) if cur_arm and str(cur_arm) != "0" else "",
            required=False,
            max_length=30
        )
        self.add_item(self.arm_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            raw_title = str(self.title_input.value).strip()
            clean_title = sheets_service.sanitize_title(raw_title)
            if raw_title and not clean_title and raw_title.lower() not in ("none", "n/a", ""):
                await interaction.response.send_message(
                    "❌ **Invalid Title**: Title must be an official game rank title from the roster (e.g. Explorer I-V, Pathfinder I-V, Trailblazer I-V, Pioneer I-V, Dawnbringer I-V).",
                    ephemeral=True
                )
                return

            cur_t = sheets_service.sanitize_title(self.sheet_data.get("title")) or sheets_service.sanitize_title(self.current_profile.get("title")) or ""
            title_val = clean_title or cur_t
            gear_clean = "".join(c for c in self.gear_input.value if c.isdigit())
            gear_val = int(gear_clean) if gear_clean else 0

            modal_class = (
                sanitize_class_name(self.sheet_data.get("class")) or
                sanitize_class_name(self.current_profile.get("class")) or
                sanitize_class_name(self.current_profile.get("game_class")) or
                ""
            )
            expected_wep = 1 if is_weapon_only_class(modal_class) else 2
            wep_val = normalize_enhancement_input(self.wep_input.value, expected_count=expected_wep)
            if not wep_val and not is_weapon_only_class(modal_class):
                # Allow single input auto-replication or single slot input for shield-capable classes
                wep_val = normalize_enhancement_input(self.wep_input.value, expected_count=1)
            acce_val = normalize_enhancement_input(self.acce_input.value, expected_count=2)
            arm_val = normalize_enhancement_input(self.arm_input.value, expected_count=3)

            app_mem = database.get_member_by_user_id(self.user_id) or {}
            ign_map = database.get_member_ign_map()
            mapped_info = ign_map.get(str(self.user_id)) or {}
            mapped_ign = mapped_info.get("ign") or database.get_setting(f"user_ign_map_{self.user_id}")
            final_ign = self.current_profile.get("ign") or app_mem.get("ign") or mapped_ign or (self.sheet_data.get("ign") if self.sheet_data else None) or interaction.user.display_name

            update_dict = {
                "ign": final_ign,
                "title": title_val,
                "gear_rating": gear_val,
                "gear": gear_val,
                "enhancement_weapon": wep_val,
                "enhancement_accessories": acce_val,
                "enhancement_armor": arm_val
            }

            database.save_member_profile(self.user_id, self.guild_id, update_dict)

            # Background sync to Google Sheet DB tab (Cols C, E, Q, R, S)
            if final_ign:
                asyncio.create_task(
                    asyncio.to_thread(sheets_service.update_sheet_member_stats, final_ign, update_dict)
                )

            # Update cache and parent view profile_data in place (B08-F18)
            self.current_profile.update(update_dict)
            self.sheet_data.update(update_dict)
            if self.parent_view:
                self.parent_view.profile_data.update(update_dict)
                if hasattr(self.parent_view, "sheet_data") and isinstance(self.parent_view.sheet_data, dict):
                    self.parent_view.sheet_data.update(update_dict)
                if hasattr(self.parent_view, "on_modal_submit"):
                    self.parent_view.on_modal_submit(interaction)

            target = self.target_user or interaction.user
            rendered_data = self.parent_view.profile_data if self.parent_view else update_dict
            new_embed = build_profile_embed(
                target=target,
                guild_id=self.guild_id,
                profile_data=rendered_data,
                sheet_data=self.sheet_data
            )

            cid = interaction.channel_id or (interaction.channel.id if interaction.channel else 0)
            sticky_id = database.get_setting(f"sticky_tutorial_msg_{cid}", "") if cid else ""
            is_sticky = bool(interaction.message and str(interaction.message.id) == str(sticky_id))

            if interaction.message and self.parent_view is not None and not is_sticky:
                await interaction.response.edit_message(embed=new_embed, view=self.parent_view)
                await interaction.followup.send("✅ Gear, Enhancements & Title updated successfully!", ephemeral=True)
            else:
                await interaction.response.send_message(embed=new_embed, ephemeral=True)
        except Exception as e:
            logger.error(f"Error submitting gear edit modal: {e}", exc_info=True)
            if interaction.response.is_done():
                await interaction.followup.send(f"❌ Error saving gear stats: {e}", ephemeral=True)
            else:
                await interaction.response.send_message(f"❌ Error saving gear stats: {e}", ephemeral=True)


class BuildEditModal(discord.ui.Modal):
    """Interactive Modal for editing Character Build Specialization directly."""
    def __init__(
        self,
        user_id: int,
        guild_id: int,
        current_build: str,
        target_user: discord.User,
        current_profile: dict,
        sheet_data: Optional[dict] = None,
        parent_view: Optional[Any] = None
    ):
        super().__init__(title="🔮 Set Character Build")
        self.user_id = user_id
        self.guild_id = guild_id
        self.current_build = current_build or ""
        self.target_user = target_user
        self.current_profile = current_profile or {}
        self.sheet_data = sheet_data or {}
        self.parent_view = parent_view

        self.build_input = discord.ui.TextInput(
            label="Character Build Specialization",
            placeholder="e.g. LOV / Meteor, Falcon (ADL), Cart Build, FS / ME",
            default=self.current_build,
            required=True,
            max_length=40
        )
        self.add_item(self.build_input)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            new_build = str(self.build_input.value).strip()
            app_mem = database.get_member_by_user_id(self.user_id) or {}
            ign_map = database.get_member_ign_map()
            mapped_info = ign_map.get(str(self.user_id)) or {}
            mapped_ign = mapped_info.get("ign") or database.get_setting(f"user_ign_map_{self.user_id}")
            final_ign = self.current_profile.get("ign") or app_mem.get("ign") or mapped_ign or (self.sheet_data.get("ign") if self.sheet_data else None) or interaction.user.display_name

            update_dict = {
                "ign": final_ign,
                "build": new_build
            }

            database.save_member_profile(self.user_id, self.guild_id, update_dict)

            # Background sync to Google Sheet Column D (build)
            if final_ign:
                asyncio.create_task(
                    asyncio.to_thread(sheets_service.update_sheet_member_build, final_ign, new_build)
                )

            # Update parent view profile_data & sheet_data in place
            if self.parent_view:
                self.parent_view.profile_data["build"] = new_build
                if hasattr(self.parent_view, "on_modal_submit"):
                    self.parent_view.on_modal_submit(interaction)
                if self.sheet_data:
                    self.sheet_data["build"] = new_build

            target = self.target_user or interaction.user
            rendered_data = self.parent_view.profile_data if self.parent_view else update_dict
            new_embed = build_profile_embed(
                target=target,
                guild_id=self.guild_id,
                profile_data=rendered_data,
                sheet_data=self.sheet_data
            )

            cid = interaction.channel_id or (interaction.channel.id if interaction.channel else 0)
            sticky_id = database.get_setting(f"sticky_tutorial_msg_{cid}", "") if cid else ""
            is_sticky = bool(interaction.message and str(interaction.message.id) == str(sticky_id))

            if interaction.message and self.parent_view is not None and not is_sticky:
                await interaction.response.edit_message(embed=new_embed, view=self.parent_view)
                await interaction.followup.send(f"✅ Character build updated to **{new_build}**!", ephemeral=True)
            else:
                await interaction.response.send_message(embed=new_embed, ephemeral=True)
        except Exception as e:
            logger.error(f"Error submitting build edit modal: {e}", exc_info=True)
            if interaction.response.is_done():
                await interaction.followup.send(f"❌ Error saving build: {e}", ephemeral=True)
            else:
                await interaction.response.send_message(f"❌ Error saving build: {e}", ephemeral=True)


class ClassSelect(discord.ui.Select):
    """Interactive Ragnarok Class Dropdown allowing members to switch jobs anytime."""
    CLASS_OPTIONS = [
        ("Lord Knight", "knight", 1556167006279962695, "Frontline Tank & Burst DPS"),
        ("Paladin", "crusader", 1556167007815204935, "Frontline Tank / Devotion / Sacrifice"),
        ("High Wizard", "wizard", 1556167010222739477, "AoE Magic Damage & Crowd Control"),
        ("Professor", "prof", 1558548705374634045, "Dispel, Land Protector & Magic Support"),
        ("Druid", "kanos", 1556167012097589340, "Nature Magic, Support & Crowd Control"),
        ("High Priest", "priest", 1556167014488346634, "Full Support, Healing & Buffs"),
        ("Champion", "monk", 1556167016803733525, "Single-Target Burst (Asura Strike)"),
        ("Whitesmith", "blacksmith", 1556167020431675403, "Melee DPS, Cart Boost & Buffs"),
        ("Creator", "alchemist", 1556167022558187522, "Acid Demonstration & Homunculus"),
        ("Sniper", "hunter", 1556167024848412672, "Long-Range Physical DPS & Falcon"),
        ("Bard", "bard", 1556167026752618496, "Ranged Support & Song Buffs"),
        ("Dancer", "dancer", 1556167029814202388, "Ranged Support & Dance Debuffs"),
        ("Assassin X", "assassin", 1556167031756165152, "Stealth, Criticals & Poison Burst"),
        ("Stalker", "stalker", 1558548709657022575, "Stealth, Strip & Skill Copy"),
        ("Rebel", "rebel", 1556167033706774641, "Firearms DPS (Gatling / Desperado)"),
    ]

    def __init__(self, current_class: Optional[str] = None):
        cur = (current_class or "").lower().strip()
        options = []
        for cls_name, emo_name, emo_id, desc in self.CLASS_OPTIONS:
            is_def = (cls_name.lower() in cur or cur in cls_name.lower()) if cur else False
            options.append(
                discord.SelectOption(
                    label=cls_name,
                    value=cls_name,
                    description=desc,
                    emoji=discord.PartialEmoji(name=emo_name, id=emo_id),
                    default=is_def
                )
            )
        super().__init__(
            placeholder="⚔️ Change Class (Select your Ragnarok job)",
            min_values=1,
            max_values=1,
            options=options,
            row=0
        )

    async def callback(self, interaction: discord.Interaction):
        view: ProfileView = self.view
        target = view.target_user
        is_owner = (interaction.user.id == target.id)
        if not is_owner and not is_officer(interaction):
            await interaction.response.send_message(
                "❌ **Access Denied**: Only Guild Officers can change another member's class. You can only change your own class!",
                ephemeral=True
            )
            return

        selected_class = self.values[0].strip()
        current_class = view.profile_data.get("class") or "Adventurer"
        ign = view.profile_data.get("ign") or getattr(target, "display_name", str(target))

        # B08-F02: Non-officer members changing their own class must go through the JobChangeReasonModal workflow
        if not is_officer(interaction):
            if selected_class.lower() == current_class.lower():
                await interaction.response.send_message(
                    f"ℹ️ Your job class is already set to **{selected_class}**.",
                    ephemeral=True
                )
                return
            await interaction.response.send_modal(
                JobChangeReasonModal(current_class=current_class, requested_class=selected_class, ign=ign)
            )
            return

        # Officers: direct class update permitted
        # 1. Update local view state
        view.profile_data["class"] = selected_class
        view.profile_data["game_class"] = selected_class
        if view.sheet_data:
            view.sheet_data["class"] = selected_class

        # 2. Update database (member_profiles & applications)
        database.save_member_profile(target.id, view.guild_id, {"class": selected_class, "ign": ign})

        # 3. Background sync to Google Sheet Column B in DB tab
        if ign:
            asyncio.create_task(
                asyncio.to_thread(sheets_service.update_sheet_member_class, ign, selected_class)
            )

        # 4. Update dropdown default indicator
        for opt in self.options:
            opt.default = (opt.value == selected_class)

        # 5. Re-render embed with new class in place (zero extra messages spawned)
        new_embed = build_profile_embed(
            target=target,
            guild_id=view.guild_id,
            profile_data=view.profile_data,
            sheet_data=view.sheet_data
        )

        await interaction.response.edit_message(embed=new_embed, view=view)


class RoleSelect(discord.ui.Select):
    """Interactive Combat Role Dropdown (DPS / UTILITY) syncing silently in background."""
    def __init__(self, current_role: Optional[str] = None):
        cur = (current_role or "").upper().strip()
        options = [
            discord.SelectOption(
                label="DPS",
                description="Damage Dealer (P.ATK / M.ATK burst)",
                emoji="⚔️",
                value="DPS",
                default=(cur == "DPS")
            ),
            discord.SelectOption(
                label="UTILITY",
                description="Crowd Control, Debuffs, Buffs, Support",
                emoji="🛡️",
                value="UTILITY",
                default=(cur == "UTILITY")
            )
        ]
        super().__init__(
            placeholder="🎯 Select Combat Role: DPS or UTILITY",
            min_values=1,
            max_values=1,
            options=options,
            row=1
        )

    async def callback(self, interaction: discord.Interaction):
        view: ProfileView = self.view
        target = view.target_user
        is_owner = (interaction.user.id == target.id)
        if not is_owner and not is_officer(interaction):
            await interaction.response.send_message(
                "❌ **Access Denied**: Only Guild Officers can change another member's combat role. You can only set your own role!",
                ephemeral=True
            )
            return

        selected_role = self.values[0].strip().upper()
        ign = view.profile_data.get("ign") or getattr(target, "display_name", str(target))

        # Update local profile_data and database
        view.profile_data["role"] = selected_role
        database.update_member_profile_role(target.id, selected_role)

        # Background sync to Google Sheet Column G in DB tab
        if ign:
            asyncio.create_task(
                asyncio.to_thread(sheets_service.update_sheet_member_role, ign, selected_role)
            )

        # Update select options default indicator
        for opt in self.options:
            opt.default = (opt.value == selected_role)

        # Re-render embed with new role in place (zero extra messages spawned)
        new_embed = build_profile_embed(
            target=target,
            guild_id=view.guild_id,
            profile_data=view.profile_data,
            sheet_data=view.sheet_data
        )

        await interaction.response.edit_message(embed=new_embed, view=view)


class ProfileView(EphemeralAutoCloseView):
    def __init__(
        self,
        target_user: discord.User,
        guild_id: int,
        profile_data: Optional[dict] = None,
        sheet_data: Optional[dict] = None,
        interaction: Optional[discord.Interaction] = None,
        timeout: float = 60.0
    ):
        super().__init__(timeout=timeout, interaction=interaction)
        self.target_user = target_user
        self.guild_id = guild_id
        self.profile_data = profile_data or {}
        self.sheet_data = sheet_data or {}

        current_class = (
            sanitize_class_name(self.profile_data.get("class")) or
            sanitize_class_name(self.profile_data.get("game_class")) or
            sanitize_class_name(self.sheet_data.get("class")) or
            ""
        )
        self.class_select = ClassSelect(current_class=current_class)
        self.add_item(self.class_select)

        current_role = self.profile_data.get("role") or self.sheet_data.get("role")
        self.role_select = RoleSelect(current_role=current_role)
        self.add_item(self.role_select)

    @discord.ui.button(label="Set Build", style=discord.ButtonStyle.secondary, emoji="🔮", row=2)
    async def build_edit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        is_owner = interaction.user.id == self.target_user.id
        can_edit = is_owner or is_officer(interaction)
        if not can_edit:
            await interaction.response.send_message(
                "❌ **Access Denied**: Only Guild Officers can edit other members' profiles. You can only edit your own profile!",
                ephemeral=True
            )
            return

        cur_build = self.profile_data.get("build") or self.sheet_data.get("build") or ""
        modal = BuildEditModal(
            user_id=self.target_user.id,
            guild_id=self.guild_id,
            current_build=cur_build,
            target_user=self.target_user,
            current_profile=self.profile_data,
            sheet_data=self.sheet_data,
            parent_view=self
        )
        await self.on_modal_open(interaction, modal)

    @discord.ui.button(label="Edit Combat Stats", style=discord.ButtonStyle.primary, emoji="⚔️", row=2)
    async def edit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        is_owner = interaction.user.id == self.target_user.id
        can_edit = is_owner or is_officer(interaction)
        if not can_edit:
            await interaction.response.send_message(
                "❌ **Access Denied**: Only Guild Officers can edit other members' profiles. You can only edit your own profile!",
                ephemeral=True
            )
            return

        modal = StatEditModal(
            user_id=self.target_user.id,
            guild_id=self.guild_id,
            current_profile=self.profile_data,
            target_user=self.target_user,
            sheet_data=self.sheet_data,
            parent_view=self
        )
        await self.on_modal_open(interaction, modal)

    @discord.ui.button(label="Edit Gear & Title", style=discord.ButtonStyle.success, emoji="🛡️", row=2)
    async def gear_edit_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        is_owner = interaction.user.id == self.target_user.id
        can_edit = is_owner or is_officer(interaction)
        if not can_edit:
            await interaction.response.send_message(
                "❌ **Access Denied**: Only Guild Officers can edit other members' profiles. You can only edit your own profile!",
                ephemeral=True
            )
            return

        modal = GearEditModal(
            user_id=self.target_user.id,
            guild_id=self.guild_id,
            current_profile=self.profile_data,
            target_user=self.target_user,
            sheet_data=self.sheet_data,
            parent_view=self
        )
        await self.on_modal_open(interaction, modal)

    @discord.ui.button(label="How to Scan", style=discord.ButtonStyle.secondary, emoji="📸", row=2)
    async def scan_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        view = HowToScanView()
        view.interaction = interaction
        await interaction.response.send_message(
            "💡 **How to Auto-Scan Character Stats**:\n"
            "Use `/profile` to attach up to five screenshots of your stats, gear, title or enhancements.\n"
            "The scanner will automatically read your HP, ATK, MATK, DEF, MDEF, DMG Bonus%, and ATK/MATK% to update your profile card!\n"
            "You can also choose your combat role (**DPS** or **UTILITY**) using the dropdown menu on your profile card.",
            view=view,
            ephemeral=True
        )
        await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)

    @discord.ui.button(label="Dismiss", style=discord.ButtonStyle.danger, emoji="🗑️", row=2)
    async def dismiss_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        is_owner = interaction.user.id == self.target_user.id
        can_dismiss = is_owner or is_officer(interaction)
        if not can_dismiss:
            await interaction.response.send_message("❌ You can only dismiss your own profile view.", ephemeral=True)
            return
        try:
            await interaction.message.delete()
        except Exception:
            try:
                await interaction.response.edit_message(content="🗑️ *Profile view dismissed.*", embed=None, view=None)
            except Exception:
                pass


class HowToScanView(EphemeralAutoCloseView):
    def __init__(self):
        super().__init__(timeout=60)

    @discord.ui.button(label="✖️ Close Instructions", style=discord.ButtonStyle.secondary)
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        await self.on_timeout()


class ScannerMetricsView(EphemeralAutoCloseView):
    def __init__(self):
        super().__init__(timeout=60)

    @discord.ui.button(label="✖️ Close", style=discord.ButtonStyle.secondary)
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.defer()
        await self.on_timeout()


def build_scanner_progress_embed(pct: int, status_text: str, attachment_count: int = 1) -> discord.Embed:
    """Builds an active progress embed with visual bar and layman's terms milestone text."""
    pct = max(0, min(100, pct))
    filled = round(pct / 10)
    empty = 10 - filled
    bar = f"[{'▰' * filled}{'▱' * empty}]"

    count_str = f"{attachment_count} screenshot{'s' if attachment_count != 1 else ''}"
    embed = discord.Embed(
        title="📸 Character Stat Scanner",
        description=(
            f"⏳ **Scanning Character Stats...**\n"
            f"`{bar} {pct}%`\n\n"
            f"{status_text}"
        ),
        color=discord.Color.from_rgb(52, 152, 219)
    )
    embed.set_footer(text=f"LUNARIS • Processing {count_str}")
    return embed


def build_leaderboard_embed(guild_id: Optional[int], category: str) -> discord.Embed:
    """Builds a formatted Top 10 leaderboard embed for the given category."""
    titles = {
        "patk": ("⚔️ Highest Physical Attack (P.ATK)", discord.Color.from_rgb(239, 68, 68)),
        "matk": ("🔮 Highest Magic Attack (M.ATK)", discord.Color.from_rgb(168, 85, 247)),
        "gear": ("🌟 Highest Combat Gear Rating", discord.Color.from_rgb(245, 158, 11)),
        "hp": ("❤️ Tankiest Members (Max HP)", discord.Color.from_rgb(16, 185, 129)),
        "pdmg": ("💥 Highest Physical DMG Bonus (P.DMG %)", discord.Color.from_rgb(249, 115, 22)),
        "mdmg": ("✨ Highest Magic DMG Bonus (M.DMG %)", discord.Color.from_rgb(147, 51, 234)),
        "dmg": ("💥 Highest Damage Bonus %", discord.Color.from_rgb(249, 115, 22)),
        "def": ("🛡️ Highest Total Defense (P.DEF + M.DEF)", discord.Color.from_rgb(59, 130, 246))
    }
    title_text, color = titles.get(category, ("🏆 Guild Leaderboard", discord.Color.gold()))
    members = database.get_stat_leaderboard(guild_id, category, 10)

    if not members:
        embed = discord.Embed(
            title=f"🏆 Top 10 • {title_text}",
            description=f"ℹ️ No stats recorded yet for **{title_text}**.\nMembers can scan character stats using `/profile`!",
            color=color
        )
        embed.set_footer(text="LUNARIS Guild Rankings • Update via /profile")
        return embed

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = []
    for m in members:
        rank = m.get("rank", 1)
        medal = medals.get(rank, f"`#{rank}`")
        ign = m.get("ign") or f"User #{m.get('user_id')}"
        cls_name = m.get("game_class") or m.get("class") or "Adventurer"
        cls_badge = get_class_badge(cls_name)
        role_str = str(m.get("role") or "").strip().upper()
        role_badge = f"• `{role_str}`" if role_str in ("DPS", "UTILITY") else ""

        if category in ("patk", "atk"):
            val_str = f"**{int(m.get('base_atk') or 0):,}** P.ATK"
        elif category in ("matk", "magic"):
            val_str = f"**{int(m.get('base_matk') or 0):,}** M.ATK"
        elif category == "hp":
            val_str = f"**{int(m.get('hp') or 0):,}** HP"
        elif category in ("pdmg", "pdmg_bonus", "p_dmg"):
            val = float(m.get("pdmg_bonus") or 0.0)
            if val == 0.0 and not ai_vision.is_magic_class(cls_name):
                val = float(m.get("dmg_bonus") or 0.0)
            val_str = f"**{val:.2f}%** P.DMG Bonus"
        elif category in ("mdmg", "mdmg_bonus", "m_dmg"):
            val = float(m.get("mdmg_bonus") or 0.0)
            if val == 0.0 and ai_vision.is_magic_class(cls_name):
                val = float(m.get("dmg_bonus") or 0.0)
            val_str = f"**{val:.2f}%** M.DMG Bonus"
        elif category == "dmg":
            val_str = f"**{float(m.get('dmg_bonus') or 0.0):.2f}%** DMG Bonus"
        elif category == "def":
            p_d = int(m.get('p_def') or 0)
            m_d = int(m.get('m_def') or 0)
            val_str = f"**{(p_d + m_d):,}** (P.DEF: {p_d:,} • M.DEF: {m_d:,})"
        elif category in ("gear", "gear_rating"):
            val_str = f"**{int(m.get('gear_rating') or 0):,}** Gear Rating"
        else:
            val_str = "0"

        line = f"{medal} **{ign}** • {cls_badge} {role_badge}\n     └─ {val_str}"
        lines.append(line)

    embed = discord.Embed(
        title=f"🏆 Top 10 • {title_text}",
        description="\n\n".join(lines),
        color=color
    )
    embed.set_footer(text="LUNARIS Guild Rankings • Update via /profile")
    return embed


class TopLeaderboardView(discord.ui.View):
    """Interactive category buttons allowing instant 1-click switching between guild leaderboards."""
    def __init__(self, guild_id: Optional[int], current_category: Optional[str] = None):
        super().__init__(timeout=180)
        self.guild_id = guild_id
        self.current_category = current_category
        self._sync_styles()

    def _sync_styles(self):
        btn_map = {
            "patk": self.patk_button,
            "matk": self.matk_button,
            "gear": self.gear_button,
            "hp": self.hp_button,
            "pdmg": self.pdmg_button,
            "mdmg": self.mdmg_button,
            "def": self.def_button,
        }
        for cat, btn in btn_map.items():
            if cat == self.current_category:
                btn.style = discord.ButtonStyle.primary
            else:
                btn.style = discord.ButtonStyle.secondary

    async def _handle_category(self, interaction: discord.Interaction, category: str):
        self.current_category = category
        self._sync_styles()
        embed = await asyncio.to_thread(build_leaderboard_embed, self.guild_id, category)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="⚔️ P.ATK", style=discord.ButtonStyle.secondary, row=0)
    async def patk_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_category(interaction, "patk")

    @discord.ui.button(label="🔮 M.ATK", style=discord.ButtonStyle.secondary, row=0)
    async def matk_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_category(interaction, "matk")

    @discord.ui.button(label="🌟 Gear Rating", style=discord.ButtonStyle.secondary, row=0)
    async def gear_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_category(interaction, "gear")

    @discord.ui.button(label="❤️ Max HP", style=discord.ButtonStyle.secondary, row=0)
    async def hp_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_category(interaction, "hp")

    @discord.ui.button(label="💥 P.DMG %", style=discord.ButtonStyle.secondary, row=1)
    async def pdmg_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_category(interaction, "pdmg")

    @discord.ui.button(label="✨ M.DMG %", style=discord.ButtonStyle.secondary, row=1)
    async def mdmg_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_category(interaction, "mdmg")

    @discord.ui.button(label="🛡️ Defenses", style=discord.ButtonStyle.secondary, row=1)
    async def def_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._handle_category(interaction, "def")


class StickyTutorialView(discord.ui.View):
    """Persistent 1-click interaction buttons for #stat-check sticky tutorial."""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="👤 View My Profile",
        style=discord.ButtonStyle.primary,
        custom_id="sticky_tutorial_view_my_profile"
    )
    async def view_my_profile_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        cog = interaction.client.get_cog("ProfileCog")
        if cog and hasattr(cog, "display_member_profile"):
            await cog.display_member_profile(interaction, interaction.user)
        else:
            await interaction.response.send_message("❌ Profile service currently unavailable.", ephemeral=True)

    @discord.ui.button(
        label="📸 How to Upload",
        style=discord.ButtonStyle.secondary,
        custom_id="sticky_tutorial_how_to_upload"
    )
    async def how_to_upload_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        guide_embed = discord.Embed(
            title="📸 How to Upload Character Screenshots",
            description=(
                "You can drop up to **5 screenshots** directly into this channel or run `/profile`:\n\n"
                "• 1️⃣ **Base Stats** *(HP, ATK, M.ATK, DEF, M.DEF, CRIT)*\n"
                "• 2️⃣ **Other Attributes** *(P.DMG & M.DMG Bonus, ASPD, Pen)*\n"
                "• 3️⃣ **Specials** *(ATK% & M.ATK%)*\n"
                "• 4️⃣ **Combat Gear Rating & Title Rank**\n"
                "• 5️⃣ **Enhancements** *(Weapon, Shield, Armor, Accessories)*\n\n"
                "🔒 *For private uploads, send screenshots to the bot in a DM. Screenshots posted here are visible until the bot deletes them.*"
            ),
            color=discord.Color.from_rgb(245, 158, 11)
        )
        await interaction.response.send_message(embed=guide_embed, ephemeral=True)

    @discord.ui.button(
        label="✏️ Edit My Stats",
        style=discord.ButtonStyle.secondary,
        custom_id="sticky_tutorial_edit_stats"
    )
    async def edit_my_stats_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        profile = database.get_member_profile(interaction.user.id) or {}
        ign_map = database.get_member_ign_map()
        mapped_info = ign_map.get(str(interaction.user.id)) or ign_map.get(interaction.user.name.lower()) or {}
        mapped_ign = mapped_info.get("ign") or profile.get("ign") or interaction.user.display_name
        # Use fast in-memory cache to guarantee modal responds in < 50ms without 3-second interaction timeout
        cached_db = getattr(sheets_service, "_db_cache", {}) or {}
        sheet_data = cached_db.get(mapped_ign.lower()) or {}
        modal = StatEditModal(
            user_id=interaction.user.id,
            guild_id=interaction.guild_id or 0,
            current_profile=profile,
            target_user=interaction.user,
            sheet_data=sheet_data
        )
        await interaction.response.send_modal(modal)


class StatCheckActionPromptView(discord.ui.View):
    """Temporary interactive action prompt for uploaded screenshots or chat messages in #stat-check."""
    def __init__(self, target_user_id: int, guild_id: int = 0, show_guide: bool = False, timeout: float = 30.0):
        super().__init__(timeout=timeout)
        self.target_user_id = target_user_id
        self.guild_id = guild_id
        self.message: Optional[discord.Message] = None
        if not show_guide:
            self.remove_item(self.guide_button)

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.delete()
            except Exception:
                pass

    @discord.ui.button(label="👤 View My Profile", style=discord.ButtonStyle.primary, custom_id="action_prompt_view_profile")
    async def view_profile_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        cog = interaction.client.get_cog("ProfileCog")
        if cog and hasattr(cog, "display_member_profile"):
            await cog.display_member_profile(interaction, interaction.user)
        else:
            await interaction.response.send_message("❌ Profile service currently unavailable.", ephemeral=True)

    @discord.ui.button(label="📸 Upload Guide", style=discord.ButtonStyle.secondary, custom_id="action_prompt_guide")
    async def guide_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        guide_embed = discord.Embed(
            title="📸 How to Upload Character Screenshots",
            description=(
                "You can drop up to **5 screenshots** directly into this channel or run `/profile`:\n\n"
                "• 1️⃣ **Base Stats** *(HP, ATK, M.ATK, DEF, M.DEF, CRIT)*\n"
                "• 2️⃣ **Other Attributes** *(P.DMG & M.DMG Bonus, ASPD, Pen)*\n"
                "• 3️⃣ **Specials** *(ATK% & M.ATK%)*\n"
                "• 4️⃣ **Combat Gear Rating & Title Rank**\n"
                "• 5️⃣ **Enhancements** *(Weapon, Shield, Armor, Accessories)*\n\n"
                "🔒 *For private uploads, send screenshots to the bot in a DM. Screenshots posted here are visible until the bot deletes them.*"
            ),
            color=discord.Color.from_rgb(245, 158, 11)
        )
        await interaction.response.send_message(embed=guide_embed, ephemeral=True)

    @discord.ui.button(label="✏️ Edit Stats", style=discord.ButtonStyle.secondary, custom_id="action_prompt_edit_stats")
    async def edit_stats_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        profile = database.get_member_profile(interaction.user.id) or {}
        ign_map = database.get_member_ign_map()
        mapped_info = ign_map.get(str(interaction.user.id)) or ign_map.get(interaction.user.name.lower()) or {}
        mapped_ign = mapped_info.get("ign") or profile.get("ign") or interaction.user.display_name
        cached_db = getattr(sheets_service, "_db_cache", {}) or {}
        sheet_data = cached_db.get(mapped_ign.lower()) or {}
        modal = StatEditModal(
            user_id=interaction.user.id,
            guild_id=interaction.guild_id or self.guild_id,
            current_profile=profile,
            target_user=interaction.user,
            sheet_data=sheet_data
        )
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="🗑️ Dismiss", style=discord.ButtonStyle.secondary, custom_id="action_prompt_dismiss")
    async def dismiss_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id == self.target_user_id or is_officer(interaction):
            try:
                await interaction.message.delete()
            except Exception:
                pass
        else:
            await interaction.response.send_message("❌ Only the message recipient or an officer can dismiss this prompt.", ephemeral=True)


def resolve_member_current_ign(user_id: int) -> Optional[str]:
    """Resolves member's current active In-Game Name across profiles, applications, and settings."""
    if not user_id:
        return None
    try:
        # 1. Member profiles table
        prof = database.get_member_profile(user_id)
        if prof and prof.get("ign") and str(prof.get("ign")).strip():
            return str(prof.get("ign")).strip()
        # 2. Approved applications table
        app = database.get_member_by_user_id(user_id)
        if app and app.get("ign") and str(app.get("ign")).strip():
            return str(app.get("ign")).strip()
        # 3. KV settings fallback
        kv_ign = database.get_setting(f"user_ign_map_{user_id}", "")
        if kv_ign and str(kv_ign).strip():
            return str(kv_ign).strip()
        # 4. Supabase active member lookup
        sb_mem = supabase_service.get_active_member_by_discord_id(str(user_id))
        if sb_mem and sb_mem.get("ign") and str(sb_mem.get("ign")).strip():
            return str(sb_mem.get("ign")).strip()
    except Exception as e:
        logger.debug(f"Error resolving current IGN for user {user_id}: {e}")
    return None


def resolve_member_current_class(user_id: int) -> Optional[str]:
    """Resolves member's current active Job Class across profiles and applications."""
    if not user_id:
        return None
    try:
        prof = database.get_member_profile(user_id)
        if prof:
            c = prof.get("class") or prof.get("game_class")
            if c and str(c).strip():
                return sanitize_class_name(str(c).strip()) or str(c).strip()
        app = database.get_member_by_user_id(user_id)
        if app and app.get("current_class") and str(app.get("current_class")).strip():
            c = str(app.get("current_class")).strip()
            return sanitize_class_name(c) or c
    except Exception as e:
        logger.debug(f"Error resolving current class for user {user_id}: {e}")
    return None


def is_ign_already_taken(new_ign: str, current_user_id: int) -> bool:
    """Checks if an in-game name is already registered by another guild member."""
    clean = str(new_ign).strip().lower()
    if not clean:
        return False
    try:
        row_app = database.execute_query(
            "SELECT user_id FROM applications WHERE LOWER(ign) = LOWER(?) AND user_id != ? AND status = 'approved'",
            (clean, current_user_id),
            fetch_one=True
        )
        if row_app:
            return True
        row_prof = database.execute_query(
            "SELECT user_id FROM member_profiles WHERE LOWER(ign) = LOWER(?) AND user_id != ?",
            (clean, current_user_id),
            fetch_one=True
        )
        if row_prof:
            return True
    except Exception as e:
        logger.warning(f"Error checking if IGN {new_ign} is taken: {e}")
    return False


class MemberRenameModal(discord.ui.Modal, title="✏️ Change In-Game Name (IGN)"):
    new_ign_input = discord.ui.TextInput(
        label="New In-Game Name",
        placeholder="Enter your exact new IGN (e.g. meowi)",
        min_length=2,
        max_length=32,
        required=True
    )

    def __init__(self, current_ign: str):
        super().__init__()
        self.current_ign = current_ign
        self.new_ign_input.default = current_ign

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        new_ign = str(self.new_ign_input.value).strip()
        user = interaction.user

        check = await revalidate_guild_member(
            interaction.client,
            user.id,
            guild=interaction.guild,
            prefer_live_fetch=True,
        )
        if not check.ok:
            await interaction.followup.send(check.message, ephemeral=True)
            return

        guild = check.guild
        live_member = check.member if isinstance(check.member, discord.Member) else (user if isinstance(user, discord.Member) else None)

        if not new_ign:
            await interaction.followup.send("❌ In-Game Name cannot be blank.", ephemeral=True)
            return

        authoritative_ign = resolve_member_current_ign(user.id)
        if not authoritative_ign or authoritative_ign.lower() != self.current_ign.lower():
            await interaction.followup.send(
                "⚠️ Your character profile changed or is no longer active since opening this form. Please reopen the Self-Service Desk.",
                ephemeral=True,
            )
            return

        if new_ign.lower() == authoritative_ign.lower() and new_ign == authoritative_ign:
            await interaction.followup.send(f"ℹ️ Your IGN is already set to **{authoritative_ign}**.", ephemeral=True)
            return

        # Check if already taken by another member
        if is_ign_already_taken(new_ign, user.id):
            await interaction.followup.send(
                f"❌ The In-Game Name **{new_ign}** is already registered by another guild member.\n"
                "If you believe this is an error, please contact an Officer.",
                ephemeral=True
            )
            return

        # 1. Update SQLite database atomically
        database.sync_member_name_change(user.id, new_ign, authoritative_ign)

        # 1.5 Update Supabase PostgreSQL synchronously/awaited with Outbox fallback
        sb_ign_ok = False
        try:
            sb_ign_ok = bool(
                await asyncio.to_thread(
                    supabase_service.update_member_ign_in_supabase,
                    authoritative_ign,
                    new_ign,
                    str(user.id),
                )
            )
        except Exception as sb_err:
            logger.warning(f"Direct Supabase IGN update failed for {user.id} ({authoritative_ign} -> {new_ign}): {sb_err}")

        if not sb_ign_ok:
            logger.warning(
                f"Supabase IGN update did not confirm update for {user.id} ({authoritative_ign} -> {new_ign}); "
                "enqueuing MEMBER_IGN_SYNC to outbox."
            )
            try:
                from db.outbox import enqueue_outbox_event
                enqueue_outbox_event(
                    "MEMBER_IGN_SYNC",
                    {
                        "old_ign": authoritative_ign,
                        "new_ign": new_ign,
                        "discord_id": str(user.id),
                    },
                )
            except Exception as ob_err:
                logger.error(f"Failed to enqueue MEMBER_IGN_SYNC outbox event for {user.id}: {ob_err}")

        # 2. Update Discord Nickname safely (handling role hierarchy and permissions)
        nick_updated = False
        if guild and live_member:
            try:
                if guild.me.guild_permissions.manage_nicknames:
                    if live_member.top_role < guild.me.top_role and live_member.id != guild.owner_id:
                        await live_member.edit(nick=new_ign, reason="LUNARIS Self-Service Rename")
                        nick_updated = True
            except discord.Forbidden:
                pass
            except Exception as ne:
                logger.debug(f"Could not change nickname for {user}: {ne}")

        # 3. Google Sheets Master Roster update in background
        asyncio.create_task(
            asyncio.to_thread(sheets_service.rename_member_in_master_roster, authoritative_ign, new_ign)
        )

        # 4. Audit Log
        if guild:
            audit_embed = discord.Embed(
                title="🏷️ Member Name Change",
                description=f"{user.mention} (`{user.id}`) updated their In-Game Name.",
                color=discord.Color.blue(),
                timestamp=datetime.now(timezone.utc)
            )
            audit_embed.add_field(name="Previous IGN", value=f"`{self.current_ign}`", inline=True)
            audit_embed.add_field(name="New IGN", value=f"**`{new_ign}`**", inline=True)
            audit_embed.add_field(name="Discord Nickname", value="✅ Synchronized" if nick_updated else "—", inline=True)

            log_channel = None
            for ch in guild.text_channels:
                if ch.name in ("bot-logs", "officer-logs", "mod-logs"):
                    log_channel = ch
                    break
            if log_channel:
                try:
                    await log_channel.send(embed=audit_embed)
                except Exception:
                    pass

        # 5. Ephemeral confirmation
        msg = f"✅ **IGN Successfully Updated!**\n\n• Previous IGN: `{self.current_ign}`\n• New IGN: **`{new_ign}`**"
        if nick_updated:
            msg += "\n• Discord Nickname: **Updated**"
        msg += "\n• Roster update: pending (until verified)"

        await interaction.followup.send(msg, ephemeral=True)


class MemberJobChangeSelect(discord.ui.Select):
    def __init__(self, current_class: Optional[str] = None):
        cur = (current_class or "").lower().strip()
        options = []
        for cls_name, emo_name, emo_id, desc in ClassSelect.CLASS_OPTIONS:
            is_cur = (cls_name.lower() in cur or cur in cls_name.lower()) if cur else False
            label_text = f"{cls_name} (Current)" if is_cur else cls_name
            desc_text = "Your currently assigned class" if is_cur else desc
            options.append(
                discord.SelectOption(
                    label=label_text,
                    value=cls_name,
                    description=desc_text,
                    emoji=discord.PartialEmoji(name=emo_name, id=emo_id),
                    default=False
                )
            )
        super().__init__(
            placeholder="👉 Choose the new Ragnarok class to switch to...",
            min_values=1,
            max_values=1,
            options=options
        )

    async def callback(self, interaction: discord.Interaction):
        selected_class = self.values[0].strip()
        user = interaction.user

        ign = resolve_member_current_ign(user.id) or getattr(user, "display_name", str(user))
        old_class = resolve_member_current_class(user.id) or "Unassigned"

        if selected_class.lower() == old_class.lower():
            await interaction.response.send_message(
                f"ℹ️ Your class is already set to **{selected_class}**.\n"
                "Please choose a different class from the dropdown to initiate a change.",
                ephemeral=True
            )
            return

        active_req = database.get_active_job_request(user.id)
        if active_req:
            thread_mention = f"<#{active_req['thread_id']}>" if active_req.get("thread_id") else "an existing open thread"
            await interaction.response.send_message(
                f"⚠️ **Pending Request Already Active**: You already have an open job change request being reviewed by officers in {thread_mention}.\n"
                "Please wait for officers to review or close that request before submitting a new one.",
                ephemeral=True
            )
            return

        modal = JobChangeReasonModal(current_class=old_class, requested_class=selected_class, ign=ign)
        await interaction.response.send_modal(modal)


async def send_job_change_approval_dm(
    member: Optional[Union[discord.Member, discord.User]],
    ign: str,
    old_class: str,
    new_class: str,
    reviewer: str,
    guild_name: str,
    is_ult: bool = False
) -> bool:
    """
    Sends a rich private DM (PM) to the applicant notifying them of their job change.
    Returns True if sent successfully, False if DMs are disabled or delivery fails.
    """
    if not member:
        return False

    if is_ult:
        embed = discord.Embed(
            title="⚡ Ultimate Skill Job Change Confirmed",
            description=(
                f"Hello **{ign}**, your Ragnarok Job Class in **{guild_name}** has been updated for **Ultimate Skill usage**!\n\n"
                f"• **Previous Job**: `{old_class}`\n"
                f"• **Active Job**: **`{new_class}`**\n"
                f"• **Status**: `⚡ Auto-Approved (Ult Skill)`\n\n"
                f"✅ Your Discord Class Role and the Guild Database have been updated.\n"
                f"⚡ Your Ultimate Skill has been recorded in the Master Roster.\n\n"
                f"💡 **Revert Reminder**: In 3 days, the bot will send you a reminder asking if you wish to revert back to `{old_class}`. You can also return to the Self-Service Desk in <#{config.JOB_AND_NAME_CHANGE_CHANNEL_ID}> anytime!"
            ),
            color=discord.Color.gold(),
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_footer(text="LUNARIS Guild Management • Self-Service Desk")
    else:
        embed = discord.Embed(
            title="⚔️ Job Change Request Approved!",
            description=(
                f"Hello **{ign}**, your request to switch your active Ragnarok Job Class in **{guild_name}** has been officially approved!\n\n"
                f"• **Previous Job**: `{old_class}`\n"
                f"• **New Job**: **`{new_class}`**\n"
                f"• **Approved By**: `{reviewer}`\n\n"
                f"✅ Your Discord Class Role and the Guild Database / Master Roster have been updated."
            ),
            color=discord.Color.brand_green(),
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_footer(text="LUNARIS Guild Management • Character Desk")

    try:
        await member.send(embed=embed)
        return True
    except discord.Forbidden:
        logger.info(f"Could not send DM to {member} (user has server DMs disabled).")
        return False
    except Exception as e:
        logger.warning(f"Error sending job change DM to {member}: {e}")
        return False


async def execute_member_job_change(
    guild: Optional[discord.Guild],
    member: Optional[Union[discord.Member, discord.User]],
    ign: str,
    old_class: str,
    new_class: str,
    reason: str,
    reviewer: Optional[str] = None,
    is_ult: bool = False
) -> Tuple[bool, str]:
    """
    Executes the multi-system sync for a member job change:
    1. Updates SQLite database (profile and IGN mapping).
    2. Updates Google Sheet DB tab Col B in the background.
    3. Swaps Discord class roles on the member.
    4. Posts an audit embed to #guild-management (1556057601622544415).
    """
    user_id = member.id if member else 0
    role_updated_msg = ""

    if not guild:
        logger.warning("Blocked execute_member_job_change: missing verified guild context.")
        return False, ""

    guild_id = getattr(guild, "id", None)
    allowed_guilds = config.get_allowed_guild_ids()
    if isinstance(guild_id, int) and not isinstance(guild_id, bool):
        if not allowed_guilds or guild_id not in allowed_guilds:
            logger.warning("Blocked execute_member_job_change in unauthorized guild %s.", guild_id)
            return False, ""
    elif not allowed_guilds:
        return False, ""

    if isinstance(user_id, int) and not isinstance(user_id, bool) and user_id > 0 and ign and is_ign_already_taken(ign, user_id):
        logger.warning(
            "Blocked execute_member_job_change for user %s: IGN '%s' is registered to another member.",
            user_id,
            ign,
        )
        return False, ""

    # 1. Update SQLite database
    prof_payload = {"class": new_class, "ign": ign}
    if is_ult:
        prof_payload["has_ultimate"] = True
        prof_payload["ultimate_skill"] = True
    if user_id and guild:
        database.save_member_profile(user_id, guild.id, prof_payload)
    if ign:
        database.update_member_class_by_ign(ign, new_class)
        try:
            loop = asyncio.get_running_loop()
            discord_name_val = getattr(member, "name", None) if member else None

            def _sync_class_or_full_profile() -> None:
                updated = supabase_service.update_member_class_in_supabase(ign, new_class)
                if not updated:
                    full_prof: Dict[str, Any] = {}
                    if user_id:
                        try:
                            local_prof = database.get_member_by_user_id(user_id)
                            if isinstance(local_prof, dict):
                                full_prof.update(local_prof)
                        except Exception:
                            pass
                    full_prof["ign"] = ign
                    full_prof["class"] = new_class
                    if is_ult:
                        full_prof["has_ultimate"] = True
                        full_prof["ultimate_skill"] = True
                    supabase_service.sync_member_profile_to_supabase(
                        ign,
                        full_prof,
                        discord_id=str(user_id) if user_id else None,
                        discord_name=discord_name_val,
                    )

            loop.create_task(asyncio.to_thread(_sync_class_or_full_profile))
        except RuntimeError:
            pass

    # 2. Update Google Sheet DB Tab Col B (and Col AC/AD for Ult) in background
    if ign:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(
                asyncio.to_thread(sheets_service.update_sheet_member_class, ign, new_class)
            )
            if is_ult:
                loop.create_task(
                    asyncio.to_thread(sheets_service.update_sheet_member_ultimate_skill, ign, True)
                )
        except RuntimeError:
            pass

    # 3. Swap Discord Class Roles (B08-F03: support bare names, -ROW suffix, and configured mappings)
    if guild and member and isinstance(member, discord.Member) and guild.me.guild_permissions.manage_roles:
        try:
            target_role = find_class_role(guild, new_class)
            roles_to_remove = []
            for opt in ClassSelect.CLASS_OPTIONS:
                c_name = opt[0]
                if c_name.lower() == new_class.lower():
                    continue
                r_obj = find_class_role(guild, c_name)
                if r_obj and r_obj in member.roles and r_obj != target_role and r_obj not in roles_to_remove:
                    roles_to_remove.append(r_obj)

            if roles_to_remove:
                await member.remove_roles(*roles_to_remove, reason=f"LUNARIS Job Change to {new_class}")
            if target_role and target_role not in member.roles:
                if target_role < guild.me.top_role:
                    await member.add_roles(target_role, reason=f"LUNARIS Job Change to {new_class}")
                    role_updated_msg = f"\n• Discord Role: Assigned **@{target_role.name}**"
        except Exception as re:
            logger.debug(f"Could not update Discord class role for {member}: {re}")

    # 4. Audit Log to #guild-management (1556057601622544415)
    if guild:
        applicant_display = member.mention if member else (f"`{ign}`" if ign else str(user_id))
        if is_ult:
            audit_embed = discord.Embed(
                title=f"⚡ Ult Skill Job Change — {ign}",
                description=f"{applicant_display} (`{ign}`) switched class for Ultimate Skill usage.",
                color=discord.Color.gold(),
                timestamp=datetime.now(timezone.utc)
            )
            audit_embed.add_field(name="Previous Job", value=f"`{old_class}`", inline=True)
            audit_embed.add_field(name="Active Job", value=f"**`{new_class}`**", inline=True)
            audit_embed.add_field(name="Type", value="⚡ `Ultimate Skill Usage`", inline=True)
            audit_embed.add_field(name="Ultimate Skill", value="Ultimate skill recorded", inline=True)
            if reason:
                audit_embed.add_field(name="Reason", value=f"_{reason}_", inline=False)
            if role_updated_msg:
                audit_embed.add_field(name="Role Update", value="✅ Synchronized", inline=True)
            audit_embed.set_footer(text="LUNARIS Guild Management • Ult Skill Log")
        else:
            audit_embed = discord.Embed(
                title=f"⚔️ Job Change Approved — {ign}",
                description=f"{applicant_display} (`{ign}`) changed their Ragnarok Job Class.",
                color=discord.Color.brand_green(),
                timestamp=datetime.now(timezone.utc)
            )
            audit_embed.add_field(name="Previous Job", value=f"`{old_class}`", inline=True)
            audit_embed.add_field(name="New Job", value=f"**`{new_class}`**", inline=True)
            if reviewer:
                audit_embed.add_field(name="Approved By", value=f"`{reviewer}`", inline=True)
            if reason:
                audit_embed.add_field(name="Reason", value=f"_{reason}_", inline=False)
            if role_updated_msg:
                audit_embed.add_field(name="Role Update", value="✅ Synchronized", inline=True)
            audit_embed.set_footer(text="LUNARIS Guild Management • Audit Log")

        log_channel = guild.get_channel(config.GUILD_MANAGEMENT_CHANNEL_ID)
        if not log_channel:
            try:
                log_channel = await guild.fetch_channel(config.GUILD_MANAGEMENT_CHANNEL_ID)
            except Exception:
                log_channel = None
        if not log_channel:
            for ch in guild.text_channels:
                if ch.name in ("guild-management", "bot-logs", "officer-logs", "mod-logs"):
                    log_channel = ch
                    break

        if log_channel:
            try:
                await log_channel.send(embed=audit_embed)
            except Exception as e:
                logger.warning(f"Could not send job change audit embed to {log_channel}: {e}")

    return True, role_updated_msg


class JobChangeReasonModal(discord.ui.Modal, title="⚔️ Reason for Job Class Change"):
    reason_input = discord.ui.TextInput(
        label="Why are you changing job class?",
        style=discord.TextStyle.paragraph,
        placeholder="e.g. Ult skill usage, switching main for GvG/WoE...",
        required=True,
        min_length=3,
        max_length=300
    )

    def __init__(self, current_class: str, requested_class: str, ign: str):
        super().__init__()
        self.current_class = current_class
        self.requested_class = requested_class
        self.ign = ign

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        reason = self.reason_input.value.strip()
        user = interaction.user

        if not interaction.guild:
            await interaction.followup.send("❌ This action can only be performed within the guild server.", ephemeral=True)
            return

        check = await revalidate_guild_member(
            interaction.client,
            user.id,
            guild=interaction.guild,
            prefer_live_fetch=True,
        )
        if not check.ok:
            await interaction.followup.send(check.message, ephemeral=True)
            return

        guild = check.guild
        live_member = check.member or user
        bound_ign = resolve_member_current_ign(user.id) or self.ign
        if not bound_ign or is_ign_already_taken(bound_ign, user.id):
            await interaction.followup.send(
                "❌ **Access Denied**: Your character IGN binding could not be verified or conflicts with another member.",
                ephemeral=True,
            )
            return
        self.ign = bound_ign

        # B08-F02: Guard against duplicate active pending requests BEFORE checking ult/revert bypass
        active_req = database.get_active_job_request(user.id)
        if active_req:
            thread_mention = f"<#{active_req['thread_id']}>" if active_req.get("thread_id") else "an existing open thread"
            await interaction.followup.send(
                f"⚠️ **Pending Request Already Active**: You already have an open job change request being reviewed by officers in {thread_mention}.\n"
                "Please wait for officers to review or close that request before submitting a new one.",
                ephemeral=True
            )
            return

        is_revert_keyword = bool(RE_REVERT_KEYWORD.search(reason))
        is_ult_keyword = bool(RE_ULT_KEYWORD.search(reason))

        is_ult = False
        if is_revert_keyword:
            # B08-F02: Validate temporary/revert eligibility against recorded job-change state
            prior_ult = database.execute_query(
                "SELECT * FROM job_change_requests WHERE user_id = ? AND status = 'auto_approved_ult' ORDER BY id DESC LIMIT 1;",
                (user.id,),
                fetch_one=True
            )
            if prior_ult and prior_ult.get("current_class", "").lower() == self.requested_class.lower():
                is_ult = True
                database.execute_query(
                    "UPDATE job_change_requests SET status = 'reverted_ult', revert_reminder_sent = 2 WHERE id = ? AND user_id = ? AND status = 'auto_approved_ult';",
                    (prior_ult["id"], user.id),
                    commit=True
                )
        elif is_ult_keyword:
            is_ult = True

        if is_ult:
            # Auto-approved immediately
            database.create_job_change_request(
                user_id=user.id,
                ign=self.ign,
                current_class=self.current_class,
                requested_class=self.requested_class,
                reason=reason,
                status="auto_approved_ult",
                reviewed_by="⚡ Auto-Approved (Ult Skill)"
            )
            success, role_msg = await execute_member_job_change(
                guild=guild,
                member=live_member,
                ign=self.ign,
                old_class=self.current_class,
                new_class=self.requested_class,
                reason=reason,
                reviewer="⚡ Auto-Approved (Ult Skill)",
                is_ult=True
            )
            # Send confirmation PM to the applicant
            await send_job_change_approval_dm(
                member=live_member,
                ign=self.ign,
                old_class=self.current_class,
                new_class=self.requested_class,
                reviewer="⚡ Auto-Approved (Ult Skill)",
                guild_name=guild.name,
                is_ult=True
            )
            msg = (
                f"⚡ **Ultimate Skill Job Change Auto-Approved!**\n\n"
                f"• Previous Job: `{self.current_class}`\n"
                f"• New Job: **`{self.requested_class}`**{role_msg}\n"
                f"• Roster update: pending (until verified)\n\n"
                f"📩 A private confirmation has been sent to your DMs.\n"
                f"_You can return to the Self-Service Desk anytime to revert back to your main class._"
            )
            await interaction.followup.send(msg, ephemeral=True)
            return

        # Permanent Respec Path: Discussion Thread & Officer Approval
        # 2. Query recent 30-day history for frequency warning
        past_changes = database.get_user_job_history(user.id, days=30)
        recent_count = len(past_changes)

        # B08-F04: Verify channel existence BEFORE creating pending DB record
        target_id = getattr(config, "JOB_AND_NAME_CHANGE_CHANNEL_ID", 1556069573168726096)
        channel = guild.get_channel(target_id)
        if not channel:
            try:
                channel = await guild.fetch_channel(target_id)
            except Exception:
                channel = None

        if not channel or not isinstance(channel, discord.TextChannel):
            await interaction.followup.send(
                "❌ Could not find `#change-job-ign` channel to open an approval thread. Please contact an Officer.",
                ephemeral=True
            )
            return

        # 3. Create pending record in DB (Authoritative Supabase + SQLite mirror, B14-F02)
        sb_req_id = None
        try:
            from services import supabase_service
            sb_req_id = await asyncio.to_thread(
                supabase_service.create_supabase_job_change_request,
                discord_id=str(user.id),
                ign=self.ign,
                current_class=self.current_class,
                requested_class=self.requested_class,
                reason=reason,
                status="pending"
            )
        except Exception as sbe:
            logger.warning(f"Could not persist job change in Supabase: {sbe}")

        req_id = database.create_job_change_request(
            user_id=user.id,
            ign=self.ign,
            current_class=self.current_class,
            requested_class=self.requested_class,
            reason=reason,
            status="pending"
        )

        # 4. Open discussion thread with rollback on failure (B08-F04)
        thread_name = f"⚔️-job-{self.ign[:15]}-{self.requested_class[:12]}"
        try:
            thread = await channel.create_thread(
                name=thread_name,
                auto_archive_duration=1440,
                type=discord.ChannelType.private_thread,
                invitable=False,
                reason=f"Job Change request for {self.ign}"
            )
        except Exception as te:
            logger.error(f"Failed to create thread for job change request {req_id}: {te}")
            database.execute_query("DELETE FROM job_change_requests WHERE id = ?;", (req_id,), commit=True)
            await interaction.followup.send(
                f"❌ Could not create discussion thread: {te}. Please ask an officer for assistance.",
                ephemeral=True
            )
            return

        # Update thread_id in DB
        database.update_job_change_thread_id(req_id, thread.id)
        if sb_req_id:
            try:
                from services import supabase_service
                await asyncio.to_thread(
                    supabase_service.update_supabase_job_change_thread_id,
                    sb_req_id,
                    str(thread.id)
                )
            except Exception as sbe2:
                logger.warning(f"Could not update thread_id in Supabase: {sbe2}")

        # 6. Format History text
        if recent_count == 0:
            history_text = "✅ *First job change in the past 30 days.*"
        else:
            history_lines = [f"⚠️ **Frequent Change Alert**: `{recent_count}` change(s) in past 30 days:"]
            for h in past_changes[:3]:
                created_raw = h.get("created_at", "")[:10]
                status_label = h.get("status", "")
                reviewer_label = f" (by @{h.get('reviewed_by')})" if h.get("reviewed_by") else ""
                history_lines.append(f"• `{created_raw}`: `{h.get('current_class')}` ➔ `{h.get('requested_class')}` [{status_label}]{reviewer_label}")
            history_text = "\n".join(history_lines)

        # 7. Build Embed
        reviewer_role_id = getattr(config, "JOB_CHANGE_REVIEWER_ROLE_ID", 1559808903665946634)
        embed = discord.Embed(
            title=f"⚔️ Job Change Request — {self.ign}",
            description=(
                f"**Applicant**: {user.mention} (`{self.ign}`)\n"
                f"**Requested Change**: `{self.current_class}` ➔ **`{self.requested_class}`**\n\n"
                f"**Stated Reason**:\n> {reason}\n\n"
                f"**30-Day History**:\n{history_text}\n\n"
                f"💬 *Officers and applicant may discuss lineup and squad balance in this thread before approving or discarding.*"
            ),
            color=discord.Color.gold(),
            timestamp=datetime.now(timezone.utc)
        )
        embed.set_footer(text=f"Request ID: #{req_id} • LUNARIS Guild Management")

        content = f"<@&{reviewer_role_id}> {user.mention}" if reviewer_role_id else f"@Officer {user.mention}"
        view = JobChangeThreadApprovalView()
        try:
            await thread.send(content=content, embed=embed, view=view)
        except Exception as send_err:
            logger.error(f"Failed to send starter message in thread {thread.id} for request {req_id}: {send_err}")
            database.execute_query("DELETE FROM job_change_requests WHERE id = ?;", (req_id,), commit=True)
            try:
                await thread.delete()
            except Exception:
                pass
            await interaction.followup.send(
                f"❌ Could not initialize discussion thread message: {send_err}. Please ask an officer for assistance.",
                ephemeral=True
            )
            return

        await interaction.followup.send(
            f"📩 **Job Change Request Submitted!**\n\n"
            f"Because this is a permanent class change, an officer review thread has been opened in {thread.mention}.\n"
            f"Please check the thread and discuss any lineup requirements with officers.",
            ephemeral=True
        )


class JobChangeThreadApprovalView(discord.ui.View):
    """
    Persistent view posted in job change discussion threads.
    Officers can approve or discard the request.
    """
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Approve Job Change",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="lunaris:job_change_approve"
    )
    async def approve_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_approval(interaction)

    async def handle_approval(self, interaction: discord.Interaction):
        """Handle officer approval of job change requests.
        
        Architectural Boundary (B14-F02):
        Job change requests can originate either from Discord interaction UI or via the Next.js
        Member Portal (`POST /api/member/job-change`). Both write to public.job_change_requests
        in Supabase (and local SQLite). Reconciliation is asynchronous:
        - When an officer approves via this Discord thread view, Supabase is checked first.
        - Successful approval atomically transitions status to 'approved', updates members/profiles,
          and logs audit provenance before archiving the thread.
        """
        officer_check = await revalidate_guild_member(
            interaction.client,
            interaction.user.id,
            guild=interaction.guild,
            prefer_live_fetch=True,
            require_officer=True,
        )
        if not officer_check.ok:
            msg = (
                officer_check.message
                if officer_check.is_temporary_failure or officer_check.status == "unauthorized_guild"
                else "❌ Only active Officers can approve job change requests."
            )
            await interaction.response.send_message(msg, ephemeral=True)
            return

        await interaction.response.defer()

        # Find request by thread id: authoritative Supabase check first (B14-F02)
        thread_id = interaction.channel.id if interaction.channel else 0
        req = None
        is_supabase_req = False
        try:
            from services import supabase_service
            req = await asyncio.to_thread(supabase_service.get_supabase_job_change_by_thread_id, thread_id)
            if req:
                is_supabase_req = True
        except Exception as e:
            logger.warning(f"Supabase unavailable for job change thread {thread_id}: {e}")
            await interaction.followup.send(
                "⚠️ Database connection unavailable. Cannot verify or resolve class change request right now. Please retry in a moment.",
                ephemeral=True
            )
            return

        # Fallback to local SQLite only if not found in Supabase
        if not req:
            req = database.get_job_change_request_by_thread_id(thread_id)

        if not req or req.get("status") != "pending":
            await interaction.followup.send("⚠️ This request has already been processed or is no longer pending.", ephemeral=True)
            return

        guild = officer_check.guild
        user_id = int(req.get("discord_id") or req.get("user_id") or 0)
        req["user_id"] = user_id
        applicant_check = await revalidate_guild_member(
            interaction.client,
            user_id,
            guild=guild,
            prefer_live_fetch=True,
        )
        if not applicant_check.ok:
            if applicant_check.is_temporary_failure:
                await interaction.followup.send(applicant_check.message, ephemeral=True)
            else:
                await interaction.followup.send(
                    "❌ Cannot approve job change: the applicant is no longer an active member of this Discord server.",
                    ephemeral=True,
                )
            return

        member = applicant_check.member
        target_ign = resolve_member_current_ign(user_id) or req["ign"]
        if is_ign_already_taken(target_ign, user_id):
            await interaction.followup.send(
                f"❌ Cannot approve job change: IGN **{target_ign}** is registered to a different guild member.",
                ephemeral=True,
            )
            return

        reviewer_name = getattr(interaction.user, "display_name", str(interaction.user))
        resolved = False
        if is_supabase_req:
            try:
                from services import supabase_service
                resolved = await asyncio.to_thread(supabase_service.resolve_supabase_job_change_request, req["id"], "approved", reviewer_name)
            except Exception as e:
                logger.error(f"Failed to resolve job change in Supabase: {e}")
                await interaction.followup.send(
                    "⚠️ Database error occurred while resolving class change. Request remains pending.",
                    ephemeral=True
                )
                return
        else:
            resolved = database.resolve_job_change_request(req["id"], "approved", reviewer_name)

        if not resolved:
            await interaction.followup.send("⚠️ This request has already been processed or is no longer pending.", ephemeral=True)
            return

        if is_supabase_req:
            try:
                sqlite_req = database.get_job_change_request_by_thread_id(thread_id)
                if sqlite_req:
                    database.resolve_job_change_request(sqlite_req["id"], "approved", reviewer_name)
            except Exception:
                pass

        # 1. Execute job change
        success, role_msg = await execute_member_job_change(
            guild=guild,
            member=member,
            ign=target_ign,
            old_class=req["current_class"],
            new_class=req["requested_class"],
            reason=req["reason"],
            reviewer=reviewer_name,
            is_ult=False
        )

        # 3. Update original starter message
        if interaction.message and interaction.message.embeds:
            old_embed = interaction.message.embeds[0]
            new_embed = discord.Embed(
                title=f"✅ Job Change Approved — {req['ign']}",
                description=old_embed.description,
                color=discord.Color.green(),
                timestamp=datetime.now(timezone.utc)
            )
            new_embed.add_field(name="Resolution", value=f"✅ Approved by {interaction.user.mention}\n{role_msg}".strip(), inline=False)
            new_embed.set_footer(text=old_embed.footer.text if old_embed.footer else "LUNARIS Guild Management")
            try:
                await interaction.message.edit(embed=new_embed, view=None)
            except Exception as e:
                logger.warning(f"Could not update thread starter message: {e}")

        # 4. Direct message to applicant (PM)
        guild_name = guild.name if guild else "LUNARIS"
        dm_sent = await send_job_change_approval_dm(
            member=member,
            ign=req["ign"],
            old_class=req["current_class"],
            new_class=req["requested_class"],
            reviewer=reviewer_name,
            guild_name=guild_name,
            is_ult=False
        )

        # 5. Thread notification
        applicant_mention = member.mention if member else f"`{req['ign']}`"
        dm_status_note = "📩 Private message (PM) sent to applicant." if dm_sent else "⚠️ Could not send private PM (applicant has server DMs disabled)."
        await interaction.channel.send(
            f"🎉 **Job Change Approved!**\n"
            f"{applicant_mention} has been switched from `{req['current_class']}` to **`{req['requested_class']}`** by {interaction.user.mention}.\n"
            f"{dm_status_note}"
        )

        # 6. Lock and archive the thread
        if isinstance(interaction.channel, discord.Thread):
            try:
                await asyncio.sleep(4)
                await interaction.channel.edit(locked=True, archived=True)
            except Exception as e:
                logger.debug(f"Could not lock/archive thread: {e}")

    @discord.ui.button(
        label="Close & Discard Request",
        emoji="🔒",
        style=discord.ButtonStyle.secondary,
        custom_id="lunaris:job_change_close"
    )
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_closure(interaction)

    async def handle_closure(self, interaction: discord.Interaction):
        officer_check = await revalidate_guild_member(
            interaction.client,
            interaction.user.id,
            guild=interaction.guild,
            prefer_live_fetch=True,
            require_officer=True,
        )
        if not officer_check.ok:
            msg = (
                officer_check.message
                if officer_check.is_temporary_failure or officer_check.status == "unauthorized_guild"
                else "❌ Only active Officers can discard or close job change requests."
            )
            await interaction.response.send_message(msg, ephemeral=True)
            return

        await interaction.response.defer()

        # Find request by thread id: authoritative Supabase check first (B14-F02)
        thread_id = interaction.channel.id if interaction.channel else 0
        req = None
        is_supabase_req = False
        try:
            from services import supabase_service
            req = await asyncio.to_thread(supabase_service.get_supabase_job_change_by_thread_id, thread_id)
            if req:
                is_supabase_req = True
        except Exception as e:
            logger.warning(f"Supabase unavailable for job change thread {thread_id}: {e}")
            await interaction.followup.send(
                "⚠️ Database connection unavailable. Cannot verify or resolve class change request right now. Please retry in a moment.",
                ephemeral=True
            )
            return

        # Fallback to local SQLite only if not found in Supabase
        if not req:
            req = database.get_job_change_request_by_thread_id(thread_id)

        if not req or req.get("status") != "pending":
            await interaction.followup.send("⚠️ This request has already been processed or is no longer pending.", ephemeral=True)
            return

        guild = officer_check.guild
        user_id = int(req.get("discord_id") or req.get("user_id") or 0)
        req["user_id"] = user_id
        member = guild.get_member(user_id) if guild else None
        if not member and guild:
            try:
                member = await guild.fetch_member(user_id)
            except Exception:
                member = None

        reviewer_name = getattr(interaction.user, "display_name", str(interaction.user))

        # 1. Atomically mark DB request as closed if still pending (B08-F05, B14-F02)
        resolved = False
        if is_supabase_req:
            try:
                from services import supabase_service
                resolved = await asyncio.to_thread(supabase_service.resolve_supabase_job_change_request, req["id"], "closed", reviewer_name)
            except Exception as e:
                logger.error(f"Failed to close job change in Supabase: {e}")
                await interaction.followup.send(
                    "⚠️ Database error occurred while closing class change. Request remains pending.",
                    ephemeral=True
                )
                return
        else:
            resolved = database.resolve_job_change_request(req["id"], "closed", reviewer_name)

        if not resolved:
            await interaction.followup.send("⚠️ This request has already been processed or is no longer pending.", ephemeral=True)
            return

        if is_supabase_req:
            try:
                sqlite_req = database.get_job_change_request_by_thread_id(thread_id)
                if sqlite_req:
                    database.resolve_job_change_request(sqlite_req["id"], "closed", reviewer_name)
            except Exception:
                pass

        # 2. Update original starter message
        if interaction.message and interaction.message.embeds:
            old_embed = interaction.message.embeds[0]
            new_embed = discord.Embed(
                title=f"🔒 Job Change Discarded — {req['ign']}",
                description=old_embed.description,
                color=discord.Color.dark_grey(),
                timestamp=datetime.now(timezone.utc)
            )
            new_embed.add_field(name="Resolution", value=f"🔒 Discarded / Closed by {interaction.user.mention}", inline=False)
            new_embed.set_footer(text=old_embed.footer.text if old_embed.footer else "LUNARIS Guild Management")
            try:
                await interaction.message.edit(embed=new_embed, view=None)
            except Exception as e:
                logger.warning(f"Could not update thread starter message: {e}")

        # 3. Thread notification
        applicant_mention = member.mention if member else f"`{req['ign']}`"
        await interaction.channel.send(
            f"🔒 **Job Change Request Discarded.**\n"
            f"The request for {applicant_mention} to switch to `{req['requested_class']}` was closed by {interaction.user.mention}."
        )

        # 4. Direct message to applicant
        if member:
            try:
                await member.send(
                    f"ℹ️ **Job Change Request Closed**\n"
                    f"Your request to change class to **`{req['requested_class']}`** in **{guild.name}** was closed by **{reviewer_name}**."
                )
            except Exception:
                pass

        # 5. Lock and archive the thread
        if isinstance(interaction.channel, discord.Thread):
            try:
                await asyncio.sleep(4)
                await interaction.channel.edit(locked=True, archived=True)
            except Exception as e:
                logger.debug(f"Could not lock/archive thread: {e}")


class LegacyJobChangeThreadApprovalView(discord.ui.View):
    """Backward-compatible listener for historical thread buttons with ahc: namespace (B08-F21)."""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Approve Job Change",
        emoji="✅",
        style=discord.ButtonStyle.success,
        custom_id="ahc:job_change_approve"
    )
    async def approve_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        v = JobChangeThreadApprovalView()
        await v.handle_approval(interaction)

    @discord.ui.button(
        label="Close & Discard Request",
        emoji="🔒",
        style=discord.ButtonStyle.secondary,
        custom_id="ahc:job_change_close"
    )
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        v = JobChangeThreadApprovalView()
        await v.handle_closure(interaction)


class JobRevertDMView(discord.ui.View):
    """
    Persistent view attached to the 3-day job revert reminder direct message.
    Allows members to revert to their original class with 1 click directly from DMs (B08-F06).
    """
    def __init__(self, original_class: str = "", current_class: str = "", request_id: Optional[int] = None):
        super().__init__(timeout=None)
        self.request_id = request_id
        if original_class:
            self.revert_button.label = f"⚔️ Yes, Revert to {original_class}"
        if current_class:
            self.keep_button.label = f"⏳ Keep {current_class} for Now"

    @discord.ui.button(
        label="⚔️ Revert to Main Job",
        style=discord.ButtonStyle.success,
        custom_id="job_revert_confirm_btn"
    )
    async def revert_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_id = interaction.user.id

        # 1. Revalidate live guild membership in an explicitly allowed guild BEFORE any DB/Supabase/Sheets/role mutation (B04-F01)
        check = await revalidate_guild_member(
            interaction.client,
            user_id,
            guild=interaction.guild,
            prefer_live_fetch=True,
        )
        if not check.ok:
            await interaction.response.send_message(check.message, ephemeral=True)
            return

        guild = check.guild
        member = check.member

        # 2. Enforce roster eligibility when Supabase is configured (blocking Inactive/Retired non-officers)
        pg_enabled = bool(getattr(config, "ENABLE_POSTGRES", False) and getattr(config, "DATABASE_URL", ""))
        if not check.is_officer and pg_enabled:
            roster_member = await asyncio.to_thread(
                supabase_service.get_member_by_discord_id,
                str(user_id),
                include_inactive=True,
            )
            if roster_member is not None:
                roster_status = str(roster_member.get("status") or "").strip().lower()
                if roster_status in ("inactive", "retired"):
                    await interaction.response.send_message(
                        "❌ **Access Denied**: Inactive or retired guild roster members cannot execute job changes.",
                        ephemeral=True,
                    )
                    return

        if self.request_id:
            req = database.execute_query(
                "SELECT * FROM job_change_requests WHERE id = ? AND user_id = ? AND status = 'auto_approved_ult';",
                (self.request_id, user_id),
                fetch_one=True
            )
        else:
            req = database.execute_query(
                "SELECT * FROM job_change_requests WHERE user_id = ? AND status = 'auto_approved_ult' AND revert_reminder_sent = 1 ORDER BY id DESC LIMIT 1;",
                (user_id,),
                fetch_one=True
            )
        if not req:
            await interaction.response.send_message(
                "⚠️ Could not find an active Ult Skill job change record. Please visit the Self-Service Desk in the guild server to change jobs.",
                ephemeral=True
            )
            return

        # 3. Verify immutable user_id -> IGN binding so a departed/renamed user cannot overwrite a reused IGN
        bound_ign = resolve_member_current_ign(user_id)
        req_ign = str(req.get("ign") or "").strip()
        target_ign = bound_ign or req_ign
        if not target_ign or is_ign_already_taken(target_ign, user_id) or (req_ign and is_ign_already_taken(req_ign, user_id)):
            await interaction.response.send_message(
                "❌ **Access Denied**: Your character IGN binding could not be verified or is now assigned to another member. Please contact an Officer.",
                ephemeral=True,
            )
            return

        # B08-F06: Ensure no newer job change request exists for this user
        if req.get("id") and database.has_newer_job_change_request(user_id, req["id"]):
            await interaction.response.send_message(
                "⚠️ A newer job change request has already been recorded for your account. This reminder is no longer valid.",
                ephemeral=True
            )
            return

        prof = database.get_member_profile(user_id) or {}
        active_class = prof.get("game_class") or prof.get("class") or ""
        original_class = req["current_class"]
        temp_class = req["requested_class"]

        if active_class and active_class.lower() == original_class.lower():
            database.execute_query(
                "UPDATE job_change_requests SET status = 'reverted_ult', revert_reminder_sent = 2 WHERE id = ? AND user_id = ? AND status = 'auto_approved_ult';",
                (req["id"], user_id),
                commit=True,
            )
            await interaction.response.edit_message(
                content=f"ℹ️ You are already on **{original_class}**! No further action needed.",
                embed=None,
                view=None
            )
            return

        # B08-F06: Ensure active class matches the temporary class recorded on the request
        if active_class and temp_class and active_class.lower() != temp_class.lower():
            await interaction.response.send_message(
                f"⚠️ Your active class is **{active_class}**, which does not match the temporary class **{temp_class}** from this reminder.",
                ephemeral=True
            )
            return

        # 4. Atomically claim the revert transition to prevent concurrent or repeat DM clicks
        claimed = database.execute_query(
            "UPDATE job_change_requests SET status = 'reverted_ult', revert_reminder_sent = 2 WHERE id = ? AND user_id = ? AND status = 'auto_approved_ult';",
            (req["id"], user_id),
            commit=True,
            return_rowcount=True,
        )
        if claimed != 1:
            await interaction.response.send_message(
                "⚠️ This Ult Skill job revert has already been processed.",
                ephemeral=True,
            )
            return

        success, role_msg = await execute_member_job_change(
            guild=guild,
            member=member,
            ign=target_ign,
            old_class=active_class or temp_class,
            new_class=original_class,
            reason="3-Day Ult Skill Job Revert",
            reviewer="⚡ Auto-Revert via DM",
            is_ult=False
        )
        if not success:
            await interaction.response.send_message(
                "❌ **Revert Blocked**: Unable to apply job change for your current guild membership state. Please contact an Officer.",
                ephemeral=True,
            )
            return

        confirm_embed = discord.Embed(
            title=f"✅ Job Reverted to {original_class}",
            description=(
                f"Your active Ragnarok Job Class has been restored to **{original_class}**!\n\n"
                f"• **Previous Temporary Job**: `{active_class or temp_class}`\n"
                f"• **Active Main Job**: **`{original_class}`**\n"
                f"• **Guild Database**: **Synchronized**{role_msg}\n\n"
                f"Thank you for keeping your guild profile updated!"
            ),
            color=discord.Color.green(),
            timestamp=datetime.now(timezone.utc)
        )
        confirm_embed.set_footer(text="LUNARIS Guild Management • Revert Confirmed")
        await interaction.response.edit_message(content=None, embed=confirm_embed, view=None)

    @discord.ui.button(
        label="⏳ Keep Current Job for Now",
        style=discord.ButtonStyle.secondary,
        custom_id="job_revert_keep_btn"
    )
    async def keep_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        user_id = interaction.user.id
        check = await revalidate_guild_member(
            interaction.client,
            user_id,
            guild=interaction.guild,
            prefer_live_fetch=True,
        )
        if not check.ok:
            await interaction.response.send_message(check.message, ephemeral=True)
            return

        if self.request_id:
            req = database.execute_query(
                "SELECT * FROM job_change_requests WHERE id = ? AND user_id = ? AND status = 'auto_approved_ult';",
                (self.request_id, user_id),
                fetch_one=True
            )
        else:
            req = database.execute_query(
                "SELECT * FROM job_change_requests WHERE user_id = ? AND status = 'auto_approved_ult' AND revert_reminder_sent = 1 ORDER BY id DESC LIMIT 1;",
                (user_id,),
                fetch_one=True
            )
        if not req:
            await interaction.response.send_message(
                "⚠️ This job change record is no longer active or has already been resolved.",
                ephemeral=True
            )
            return

        # B08-F06: Ensure no newer job change request exists
        if req.get("id") and database.has_newer_job_change_request(user_id, req["id"]):
            await interaction.response.send_message(
                "⚠️ A newer job change request has already been recorded for your account. This reminder is no longer valid.",
                ephemeral=True
            )
            return

        database.update_job_revert_reminder_status(req["id"], 2)

        keep_embed = discord.Embed(
            title="⏳ Keeping Current Job Class",
            description=(
                f"Understood! Your active class remains unchanged.\n\n"
                f"💡 Whenever you are ready to switch back, you can return to the **Self-Service Desk** in the guild server anytime."
            ),
            color=discord.Color.blue(),
            timestamp=datetime.now(timezone.utc)
        )
        keep_embed.set_footer(text="LUNARIS Guild Management • Character Desk")
        await interaction.response.edit_message(content=None, embed=keep_embed, view=None)


class MemberJobChangeView(discord.ui.View):
    def __init__(self, current_class: Optional[str] = None):
        super().__init__(timeout=180)
        self.add_item(MemberJobChangeSelect(current_class=current_class))


def build_self_service_desk_embed() -> discord.Embed:
    """Builds the official LUNARIS Character Self-Service Desk embed."""
    embed = discord.Embed(
        title="🛡️ LUNARIS Character Self-Service Desk",
        description=(
            "Need to update your character? Use the quick-action buttons below!\n\n"
            "**`✏️ Change IGN`**\n"
            "Rename your in-game name. Updates your character profile, Discord nickname, and Guild Database.\n\n"
            "**`⚔️ Change Job`**\n"
            "Switch your active Ragnarok Job Class. Updates your character profile, Discord class role, and Guild Database.\n\n"
            "*The bot will show which updates completed and whether any need retrying.*"
        ),
        color=discord.Color.from_rgb(59, 130, 246)
    )
    embed.set_footer(text="LUNARIS Guild Management • Self-Service Hub")
    return embed


class MemberSelfServiceView(discord.ui.View):
    """
    Persistent 2-Button view allowing members to rename themselves
    or switch their job class independently at any time.
    """
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Change IGN",
        emoji="✏️",
        style=discord.ButtonStyle.primary,
        custom_id="ahc:self_service_rename"
    )
    async def change_ign_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        check = await revalidate_guild_member(
            interaction.client,
            interaction.user.id,
            guild=interaction.guild,
            prefer_live_fetch=False,
        )
        if not check.ok:
            await interaction.response.send_message(check.message, ephemeral=True)
            return

        current_ign = resolve_member_current_ign(interaction.user.id)
        if not current_ign:
            await interaction.response.send_message(
                "⚠️ **No Registered Character Found**: You don't have an active character profile registered yet.\n"
                "Please submit an onboarding ticket or upload your stats in `#stat-check` first!",
                ephemeral=True
            )
            return

        modal = MemberRenameModal(current_ign=current_ign)
        await interaction.response.send_modal(modal)

    @discord.ui.button(
        label="Change Job",
        emoji="⚔️",
        style=discord.ButtonStyle.secondary,
        custom_id="ahc:self_service_job"
    )
    async def change_job_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        check = await revalidate_guild_member(
            interaction.client,
            interaction.user.id,
            guild=interaction.guild,
            prefer_live_fetch=False,
        )
        if not check.ok:
            await interaction.response.send_message(check.message, ephemeral=True)
            return

        current_ign = resolve_member_current_ign(interaction.user.id)
        if not current_ign:
            await interaction.response.send_message(
                "⚠️ **No Registered Character Found**: You don't have an active character profile registered yet.\n"
                "Please submit an onboarding ticket or upload your stats in `#stat-check` first!",
                ephemeral=True
            )
            return

        current_class = resolve_member_current_class(interaction.user.id) or "Unassigned"

        active_req = database.get_active_job_request(interaction.user.id)
        if active_req:
            thread_mention = f"<#{active_req['thread_id']}>" if active_req.get("thread_id") else "an existing open thread"
            await interaction.response.send_message(
                f"⚠️ **Pending Request Already Active**: You already have an open job change request being reviewed by officers in {thread_mention}.\n"
                "Please wait for officers to review or close that request before submitting a new one.",
                ephemeral=True
            )
            return

        view = MemberJobChangeView(current_class=current_class)
        embed = discord.Embed(
            title="⚔️ Character Job Class Change",
            description=(
                f"**Registered Character**: `{current_ign}`\n"
                f"**Current Job Class**: **`{current_class}`**\n\n"
                f"**📋 Instructions**:\n"
                f"1. Open the dropdown menu below and choose your target class.\n"
                f"2. A pop-up window will ask for your reason.\n\n"
                f"⚡ **Ultimate Skill Swap**:\n"
                f"_Swapping temporarily to use an ultimate skill? Just mention **`ult`** in your reason for instant auto-approval!_"
            ),
            color=discord.Color.from_rgb(59, 130, 246)
        )
        embed.set_footer(text="LUNARIS Character Self-Service Desk")

        await interaction.response.send_message(
            embed=embed,
            view=view,
            ephemeral=True
        )


class MemberPortalPasswordModal(discord.ui.Modal, title="🔐 Set Portal Web Password"):
    new_password = discord.ui.TextInput(
        label="New Password",
        placeholder="Enter at least 6 characters",
        min_length=6,
        max_length=64,
        required=True
    )
    confirm_password = discord.ui.TextInput(
        label="Confirm New Password",
        placeholder="Re-enter your password",
        min_length=6,
        max_length=64,
        required=True
    )

    def __init__(self, ign: str):
        super().__init__()
        self.ign = ign

    async def on_submit(self, interaction: discord.Interaction):
        p1 = str(self.new_password.value).strip()
        p2 = str(self.confirm_password.value).strip()

        # B08-F07: Validate password minimum and maximum length after stripping whitespace
        if len(p1) < 6:
            await interaction.response.send_message(
                "❌ Password must be at least 6 characters long (excluding leading/trailing whitespace).",
                ephemeral=True
            )
            return

        if len(p1) > 64:
            await interaction.response.send_message(
                "❌ Password cannot exceed 64 characters.",
                ephemeral=True
            )
            return

        if p1 != p2:
            await interaction.response.send_message("❌ Passwords do not match. Please try again.", ephemeral=True)
            return

        # Revalidate live guild membership and live Officer / Active roster eligibility at submission time (B04-F01 / B04-F03)
        check = await revalidate_guild_member(
            interaction.client,
            interaction.user.id,
            guild=interaction.guild,
            prefer_live_fetch=True,
        )
        if not check.ok:
            await interaction.response.send_message(check.message, ephemeral=True)
            return

        user_id_str = str(interaction.user.id)
        member = await asyncio.to_thread(supabase_service.get_member_by_discord_id, user_id_str, include_inactive=True)
        is_admin = check.is_officer

        if not is_admin:
            if not member:
                await interaction.response.send_message(
                    "❌ **Access Denied**: Your Discord account is no longer registered on the Lunaris roster (or Officer privileges were revoked).",
                    ephemeral=True,
                )
                return
            roster_status = str(member.get("status") or "").strip().lower()
            if roster_status in ("inactive", "retired"):
                await interaction.response.send_message(
                    "❌ **Access Denied**: Inactive or retired members cannot set or update portal credentials.",
                    ephemeral=True,
                )
                return
            if roster_status != "active":
                await interaction.response.send_message(
                    "❌ **Access Denied**: Only active members on the Lunaris guild roster are permitted to access the portal.",
                    ephemeral=True,
                )
                return

        target_ign = str(member.get("ign") or "").strip() if member else ""
        if not target_ign:
            target_ign = (self.ign or getattr(interaction.user, "display_name", "")).strip()
        if not target_ign:
            await interaction.response.send_message("❌ Unable to resolve a valid character IGN.", ephemeral=True)
            return

        import bcrypt
        pw_hash = (await asyncio.to_thread(bcrypt.hashpw, p1.encode("utf-8"), bcrypt.gensalt())).decode("utf-8")
        ok = await asyncio.to_thread(supabase_service.set_member_portal_password, user_id_str, target_ign, pw_hash)
        if ok:
            # B08-F08: Retrieve the stored canonical username to advertise the exact login credential
            web_acc = await asyncio.to_thread(supabase_service.get_web_account_by_discord_id, user_id_str)
            canonical_username = (web_acc.get("username") if isinstance(web_acc, dict) else "") or target_ign
            web_url = getattr(config, "WEB_URL", "https://www.lunaris-guild.online").rstrip("/")
            await interaction.response.send_message(
                f"✅ **Portal Password Created!**\n\n"
                f"• Character: `{target_ign}`\n"
                f"• Username: `{canonical_username}`\n\n"
                f"You can now sign in directly at {web_url} with your Username and password.",
                ephemeral=True
            )
        else:
            await interaction.response.send_message("❌ Failed to save password. Please contact an Officer.", ephemeral=True)


class MemberPortalDeskView(ResilientView):
    """
    Persistent view for #member-portal allowing active guild members
    to generate 1-click magic login links, 6-digit PINs, set web passwords, or open the website directly.
    """
    def __init__(self):
        super().__init__(timeout=None)
        web_url = (getattr(config, "WEB_URL", "") or "https://www.lunaris-guild.online").rstrip("/")
        self.add_item(
            discord.ui.Button(
                label="Open LUNARIS Website",
                style=discord.ButtonStyle.link,
                url=web_url,
            )
        )

    @discord.ui.button(
        label="1-Click Login / PIN",
        emoji="🌐",
        style=discord.ButtonStyle.primary,
        custom_id="lunaris:portal_login_pin"
    )
    async def portal_login_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_portal_login(interaction)

    async def handle_portal_login(self, interaction: discord.Interaction):
        # Acknowledge within Discord's 3-second deadline before running Discord/Supabase I/O
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)

        check = await revalidate_guild_member(
            interaction.client,
            interaction.user.id,
            guild=interaction.guild,
            prefer_live_fetch=True,
        )
        if not check.ok:
            await interaction.followup.send(check.message, ephemeral=True)
            return

        user_id = str(interaction.user.id)
        member = await asyncio.to_thread(supabase_service.get_member_by_discord_id, user_id, include_inactive=True)
        is_admin = check.is_officer

        if not is_admin:
            if not member:
                await interaction.followup.send(
                    "❌ **Access Denied**: Your Discord account is not registered on the Lunaris roster.\n"
                    "If you are a new recruit, please submit your stats in `#stat-check` first!",
                    ephemeral=True
                )
                return
            if str(member.get("status", "")).lower() in ("inactive", "retired"):
                await interaction.followup.send(
                    "❌ **Access Denied**: Inactive members cannot access the command portal.",
                    ephemeral=True
                )
                return
            if str(member.get("status", "")).lower() != "active":
                await interaction.followup.send(
                    "❌ **Access Denied**: Only active members on the Lunaris guild roster are permitted to access the portal.",
                    ephemeral=True
                )
                return

        ign = member["ign"] if member else interaction.user.display_name
        main_class = member.get("main_class", "Officer" if is_admin else "Member") if member else "Officer"
        team = member.get("main_team_assignment", "Command" if is_admin else "Bench") if member else "Command"

        import secrets
        code = f"{secrets.randbelow(900000) + 100000}"
        token = secrets.token_urlsafe(32)
        saved = await asyncio.to_thread(supabase_service.create_portal_otp_entry, user_id, ign, code, token, duration_minutes=15)
        if not saved:
            await interaction.followup.send("❌ Could not generate access token. Please try again.", ephemeral=True)
            return

        web_url = getattr(config, "WEB_URL", "https://www.lunaris-guild.online").rstrip("/")
        login_url = f"{web_url}/api/auth/token?token={token}"

        embed = discord.Embed(
            title="🛡️ LUNARIS Member Portal Access",
            description=(
                f"Identity Verified: **`{ign}`** (`{main_class}` • `{team}`)\n\n"
                f"👉 **[ 🔗 CLICK HERE FOR DIRECT 1-CLICK LOGIN ](<{login_url}>)**\n\n"
                f"Or if browsing on another device, enter this 6-digit PIN on the login screen:\n"
                f"### 🔢 **`{code}`**\n\n"
                f"⏱️ _Link and PIN expire in 15 minutes. One-time use only._"
            ),
            color=discord.Color.from_rgb(59, 130, 246)
        )
        embed.set_footer(text="LUNARIS Guild Portal • Temporary Sign-In Link")
        await interaction.followup.send(embed=embed, ephemeral=True)

    @discord.ui.button(
        label="Set Web Password",
        emoji="🔐",
        style=discord.ButtonStyle.secondary,
        custom_id="lunaris:portal_set_password"
    )
    async def set_password_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.handle_set_password(interaction)

    async def handle_set_password(self, interaction: discord.Interaction):
        check = await revalidate_guild_member(
            interaction.client,
            interaction.user.id,
            guild=interaction.guild,
            prefer_live_fetch=False,
        )
        if not check.ok:
            await interaction.response.send_message(check.message, ephemeral=True)
            return

        user_id = str(interaction.user.id)
        # Prefer fast local SQLite lookup before send_modal() so Discord's 3s deadline is never breached
        member = await asyncio.to_thread(database.get_member_by_user_id, interaction.user.id)
        if not member or not member.get("ign"):
            member = await asyncio.to_thread(supabase_service.get_member_by_discord_id, user_id, include_inactive=True)
        is_admin = check.is_officer

        if not is_admin:
            if not member:
                await interaction.response.send_message(
                    "❌ **Access Denied**: Your Discord account is not registered on the Lunaris roster.\n"
                    "If you are a new recruit, please submit your stats in `#stat-check` first!",
                    ephemeral=True
                )
                return
            if str(member.get("status", "")).lower() in ("inactive", "retired"):
                await interaction.response.send_message(
                    "❌ **Access Denied**: Inactive members cannot access the command portal.",
                    ephemeral=True
                )
                return
            if str(member.get("status", "")).lower() != "active":
                await interaction.response.send_message(
                    "❌ **Access Denied**: Only active members on the Lunaris guild roster are permitted to access the portal.",
                    ephemeral=True
                )
                return

        ign = member["ign"] if member else interaction.user.display_name
        modal = MemberPortalPasswordModal(ign=ign)
        await interaction.response.send_modal(modal)


def build_portal_desk_embed() -> discord.Embed:
    web_url = (getattr(config, "WEB_URL", "") or "https://www.lunaris-guild.online").rstrip("/")
    stats_channel_id = getattr(config, "STATS_CHECK_CHANNEL_ID", 1562141810204082348)
    embed = discord.Embed(
        title="🛡️ LUNARIS Member Portal Desk & Quick-Start Guide",
        description=(
            f"Welcome to the official **LUNARIS Operations & Roster Website** (**{web_url}**).\n\n"
            f"### 🌐 Step 1: How to Register & Sign In\n"
            f"• **Instant Login**: Click **`🌐 1-Click Login / PIN`** below to get a direct 1-click sign-in link and 6-digit PIN.\n"
            f"• **Password Login**: Click **`🔐 Set Web Password`** below to create permanent login credentials for your IGN.\n"
            f"• **Discord Sign-In**: Or click **`Open LUNARIS Website`** below and choose **`Login with Discord`**.\n\n"
            f"### 📊 Step 2: Add Your Character Stats & Toggles\n"
            f"• Open the **`Stats`** tab on the website and upload your in-game Character Info screenshots — our AI OCR scanner auto-fills your stats!\n"
            f"• Toggle your **Ultimate Skill**, **Hydra Card**, and **Skel Worker Card** badges right on your profile (or drop screenshots in <#{stats_channel_id}>).\n\n"
            f"### ⚔️ Step 3: Guild Tools on the Website\n"
            f"• **Deployment**: Check your live WoE / Guild League squad & party assignment.\n"
            f"• **Guild Auction (`/auction`)**: Browse boss drops, priority rankings, and submit bids.\n"
            f"• **Calamity Zone (`/cz`)**: Join carry queues and track active runs.\n"
            f"• **LOA & Settings**: File Leave of Absence notices, update IGNs, or request Job Changes.\n\n"
            f"⚠️ _Access is strictly restricted to verified active members on the 150-member guild roster._"
        ),
        color=discord.Color.from_rgb(37, 99, 235)
    )
    embed.set_footer(text="LUNARIS Guild Operations • Portal Desk")
    return embed


class LegacyMemberPortalDeskView(ResilientView):
    """Backward-compatible listener for historical desk buttons posted prior to lunaris: namespace migration (B08-F21)."""
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="1-Click Login / PIN",
        emoji="🌐",
        style=discord.ButtonStyle.primary,
        custom_id="ahc:portal_login_pin"
    )
    async def portal_login_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        desk = MemberPortalDeskView()
        await desk.handle_portal_login(interaction)

    @discord.ui.button(
        label="Set Web Password",
        emoji="🔐",
        style=discord.ButtonStyle.secondary,
        custom_id="ahc:portal_set_password"
    )
    async def set_password_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        desk = MemberPortalDeskView()
        await desk.handle_set_password(interaction)


_PRUNE_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_PRUNE_MSG_LINK_RE = re.compile(
    r"https?://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/channels/\d+/\d+/(\d{17,22})(?:[/?#].*)?$",
    re.IGNORECASE,
)

_PROTECTED_EMBED_TITLE_KEYWORDS = (
    "WELCOME TO LUNARIS GUILD",
    "LUNARIS MEMBER PORTAL",
    "SELF-SERVICE DESK",
    "LEAVE OF ABSENCE",
    "EXCUSE LETTER",
    "STAT REGISTRATION",
    "CHARACTER STAT",
    "CALAMITY ZONE",
    "GUILD AUCTION",
    "TEMPORARY VOICE",
    "VOICE CHANNEL HUB",
)

_PROTECTED_CUSTOM_ID_PREFIXES = (
    "lunaris_welcome_",
    "lunaris_btn_join_guild",
    "lunaris:portal_",
    "ahc:portal_",
    "portal_desk_",
    "ahc:self_service_",
    "self_service_",
    "hr_desk:",
    "loa_desk:",
    "cz_btn_",
    "cz_queue_",
    "auction_queue_btn_",
    "panel_tab_",
    "auction_sticky_",
    "sticky_tutorial_",
    "progress_launch_",
    "open_onboarding_ticket_btn",
    "fill_form_btn",
    "tv_settings_",
    "tv_perms_",
    "tv_load_",
)


def _parse_discord_message_id(raw: Optional[str]) -> Optional[int]:
    """Parse either a raw numeric message ID or a Discord message link into an integer ID."""
    if not raw or not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    if cleaned.isdigit():
        val = int(cleaned)
        return val if val >= 10000000000000000 else None
    match = _PRUNE_MSG_LINK_RE.match(cleaned)
    if match:
        val = int(match.group(1))
        return val if val >= 10000000000000000 else None
    return None


def _get_protected_lunaris_message_ids(channel_id: int) -> set[int]:
    """Collect active sticky desk and signup panel message IDs that /prune must preserve."""
    protected: set[int] = set()
    keys = (
        f"sticky_tutorial_msg_{channel_id}",
        f"sticky_self_service_msg_{channel_id}",
        f"sticky_loa_desk_msg_{channel_id}",
        "guild_auction_sticky_msg_id",
        "cz_sticky_message_id",
    )
    for k in keys:
        try:
            raw_id = str(database.get_setting(k, "") or "").strip()
            if raw_id.isdigit():
                protected.add(int(raw_id))
        except Exception:
            pass

    if hasattr(database, "get_open_attendance_signup_panels"):
        try:
            for panel in database.get_open_attendance_signup_panels() or []:
                if not isinstance(panel, dict):
                    continue
                p_cid = panel.get("channel_id")
                if p_cid is not None and str(p_cid).isdigit() and int(p_cid) != channel_id:
                    continue
                msg_raw = str(panel.get("message_id") or "").strip()
                if msg_raw.isdigit():
                    protected.add(int(msg_raw))
        except Exception:
            pass

    return protected


def _iter_message_components(components: Any):
    """Yield child components from Discord ActionRow / container trees."""
    for comp in components or []:
        yield comp
        nested = getattr(comp, "children", None)
        if nested:
            yield from _iter_message_components(nested)


def _is_protected_lunaris_desk_message(
    msg: discord.Message,
    protected_ids: set[int],
    bot_user_id: Optional[int] = None,
) -> bool:
    """Return True if a message is a tracked LUNARIS sticky desk, signup panel, or active onboarding card."""
    msg_id = getattr(msg, "id", None)
    if msg_id in protected_ids:
        return True

    author = getattr(msg, "author", None)
    author_id = getattr(author, "id", None)
    is_bot_author = bool(getattr(author, "bot", False))
    if bot_user_id is not None:
        if author_id != bot_user_id and not is_bot_author:
            return False
    elif not is_bot_author:
        return False

    embeds = getattr(msg, "embeds", None) or []
    first_title = str(getattr(embeds[0], "title", "") or "").upper() if embeds else ""
    if any(kw in first_title for kw in _PROTECTED_EMBED_TITLE_KEYWORDS):
        return True

    components = list(_iter_message_components(getattr(msg, "components", None)))
    for comp in components:
        cid = str(getattr(comp, "custom_id", "") or "").strip()
        if any(cid.startswith(prefix) for prefix in _PROTECTED_CUSTOM_ID_PREFIXES):
            return True

    if first_title.startswith("APPLICATION #") or "APPLICATION REVIEW" in first_title:
        has_active_review_btn = any(
            not bool(getattr(comp, "disabled", False))
            for comp in components
            if getattr(comp, "custom_id", None)
        )
        if has_active_review_btn:
            return True

    return False


def _message_matches_prune_filters(
    msg: discord.Message,
    target_user_id: Optional[int],
    contains_lower: Optional[str],
    target_type: str,
) -> bool:
    """Evaluate user, substring, and content-type filters for /prune."""
    author = getattr(msg, "author", None)
    if target_user_id is not None and getattr(author, "id", None) != target_user_id:
        return False

    content = str(getattr(msg, "content", "") or "")
    if contains_lower and contains_lower not in content.lower():
        return False

    if target_type == "Bots Only":
        return bool(getattr(author, "bot", False))
    if target_type == "Humans Only":
        return not bool(getattr(author, "bot", False))
    if target_type == "Images & Attachments":
        if getattr(msg, "attachments", None):
            return True
        for emb in getattr(msg, "embeds", None) or []:
            if getattr(emb, "image", None) and getattr(emb.image, "url", None):
                return True
            if getattr(emb, "thumbnail", None) and getattr(emb.thumbnail, "url", None):
                return True
        return False
    if target_type == "Links Only":
        return bool(_PRUNE_URL_RE.search(content))

    return True


def _format_prune_filter_summary(
    user: Optional[Union[discord.Member, discord.User]],
    contains: Optional[str],
    target_type: str,
    until_message_id: Optional[int],
    include_pinned: bool,
) -> str:
    parts = [f"Type: `{target_type}`"]
    if user is not None:
        parts.append(f"User: {user.mention}")
    if contains:
        safe_contains = contains.replace("`", "'")
        parts.append(f"Contains: `{safe_contains}`")
    if until_message_id is not None:
        parts.append(f"After ID: `{until_message_id}`")
    parts.append("Pinned: `Included`" if include_pinned else "Pinned: `Protected`")
    return " • ".join(parts)


async def execute_channel_prune(
    interaction: discord.Interaction,
    amount: int,
    user: Optional[Union[discord.Member, discord.User]] = None,
    contains: Optional[str] = None,
    target_type: str = "All",
    until_message_id: Optional[int] = None,
    include_pinned: bool = False,
    bot_user_id: Optional[int] = None,
) -> discord.Embed:
    """Scan channel history, delete matched messages safely (<14d bulk + >=14d fallback), and return an audit embed."""
    channel = interaction.channel
    protected_ids = _get_protected_lunaris_message_ids(channel.id)
    target_user_id = getattr(user, "id", None)
    contains_lower = contains.lower() if contains else None
    scan_limit = min(max(amount * 5, 250), 1500)

    matched_messages: List[discord.Message] = []
    skipped_pinned = 0
    skipped_sticky = 0

    async for msg in channel.history(limit=scan_limit):
        msg_id = getattr(msg, "id", None)
        if until_message_id is not None and isinstance(msg_id, int) and msg_id <= until_message_id:
            break

        if _is_protected_lunaris_desk_message(msg, protected_ids, bot_user_id=bot_user_id):
            skipped_sticky += 1
            continue

        if not include_pinned and getattr(msg, "pinned", False):
            skipped_pinned += 1
            continue

        if not _message_matches_prune_filters(msg, target_user_id, contains_lower, target_type):
            continue

        matched_messages.append(msg)
        if len(matched_messages) >= amount:
            break

    cutoff_14d = datetime.now(timezone.utc) - timedelta(days=14)
    recent_msgs: List[discord.Message] = []
    legacy_msgs: List[discord.Message] = []

    for msg in matched_messages:
        msg_created = getattr(msg, "created_at", None)
        if isinstance(msg_created, datetime):
            if not msg_created.tzinfo:
                msg_created = msg_created.replace(tzinfo=timezone.utc)
            if msg_created > cutoff_14d:
                recent_msgs.append(msg)
            else:
                legacy_msgs.append(msg)
        else:
            recent_msgs.append(msg)

    bulk_deleted_count = 0
    legacy_deleted_count = 0
    author_counts: Counter[str] = Counter()

    def _tally_deleted(deleted_msg: discord.Message) -> None:
        author = getattr(deleted_msg, "author", None)
        if author is not None:
            uid = getattr(author, "id", None)
            label = f"<@{uid}>" if uid else str(author)
        else:
            label = "Unknown"
        author_counts[label] += 1

    # 1. Fast bulk delete in chunks of 100 for messages < 14 days old
    for idx in range(0, len(recent_msgs), 100):
        chunk = recent_msgs[idx:idx + 100]
        if len(chunk) == 1 or not hasattr(channel, "delete_messages"):
            for m in chunk:
                try:
                    await m.delete()
                    bulk_deleted_count += 1
                    _tally_deleted(m)
                except (discord.NotFound, discord.Forbidden):
                    pass
                except Exception as del_err:
                    logger.debug(f"/prune single recent delete failed for {getattr(m, 'id', '?')}: {del_err}")
            continue

        try:
            await channel.delete_messages(chunk)
            bulk_deleted_count += len(chunk)
            for m in chunk:
                _tally_deleted(m)
        except (discord.HTTPException, TypeError) as bulk_err:
            logger.warning(f"/prune delete_messages fallback to individual delete: {bulk_err}")
            for m in chunk:
                try:
                    await m.delete()
                    bulk_deleted_count += 1
                    _tally_deleted(m)
                    await asyncio.sleep(0.25)
                except (discord.NotFound, discord.Forbidden):
                    pass
                except Exception as item_err:
                    logger.debug(f"/prune chunk item delete failed for {getattr(m, 'id', '?')}: {item_err}")

    # 2. Paced sequential fallback for messages >= 14 days old
    for old_msg in legacy_msgs:
        try:
            await old_msg.delete()
            legacy_deleted_count += 1
            _tally_deleted(old_msg)
            await asyncio.sleep(0.35)
        except (discord.NotFound, discord.Forbidden):
            pass
        except Exception as old_err:
            logger.debug(f"/prune legacy delete failed for {getattr(old_msg, 'id', '?')}: {old_err}")

    total_deleted = bulk_deleted_count + legacy_deleted_count

    database.log_security_event(
        "CHANNEL_PRUNE",
        user_id=getattr(interaction.user, "id", 0),
        username=str(interaction.user),
        details=(
            f"channel=#{getattr(channel, 'name', channel.id)} ({channel.id}) "
            f"requested={amount} deleted={total_deleted} (bulk={bulk_deleted_count}, legacy={legacy_deleted_count}) "
            f"skipped_pinned={skipped_pinned} skipped_sticky={skipped_sticky} "
            f"user={target_user_id} contains={contains!r} type={target_type} "
            f"until_message_id={until_message_id} include_pinned={include_pinned}"
        ),
    )

    filter_summary = _format_prune_filter_summary(user, contains, target_type, until_message_id, include_pinned)
    embed = discord.Embed(
        title="🧹 Channel Prune Complete",
        description=f"Cleaned up **{total_deleted}** message(s) in {channel.mention if hasattr(channel, 'mention') else f'#{channel.id}'}.",
        color=0x2ecc71 if total_deleted > 0 else 0x95a5a6,
    )
    embed.add_field(
        name="Deletion Summary",
        value=f"• **Total Deleted**: `{total_deleted}`\n• **Fast Bulk (<14d)**: `{bulk_deleted_count}`\n• **Paced Legacy (≥14d)**: `{legacy_deleted_count}`",
        inline=True,
    )
    embed.add_field(
        name="Protected Skipped",
        value=f"• **Pinned**: `{skipped_pinned}`\n• **LUNARIS Desks / Sticky**: `{skipped_sticky}`",
        inline=True,
    )
    embed.add_field(name="Active Filters", value=filter_summary, inline=False)

    if author_counts:
        top_lines = "\n".join(f"• {lbl}: `{cnt}`" for lbl, cnt in author_counts.most_common(5))
        if len(author_counts) > 5:
            top_lines += f"\n• *+{len(author_counts) - 5} more author(s)*"
        embed.add_field(name="Top Deleted Authors", value=top_lines, inline=False)

    embed.set_footer(text=f"Executed by {interaction.user} • Zero channel clutter (ephemeral receipt)")
    return embed


class PruneConfirmationView(discord.ui.View):
    """Officer-bound 1-click confirmation gate for bulk prune amounts > 100."""

    def __init__(
        self,
        officer_id: int,
        amount: int,
        user: Optional[Union[discord.Member, discord.User]] = None,
        contains: Optional[str] = None,
        target_type: str = "All",
        until_message_id: Optional[int] = None,
        include_pinned: bool = False,
        bot_user_id: Optional[int] = None,
    ):
        super().__init__(timeout=60)
        self.officer_id = officer_id
        self.amount = amount
        self.target_user = user
        self.contains = contains
        self.target_type = target_type
        self.until_message_id = until_message_id
        self.include_pinned = include_pinned
        self.bot_user_id = bot_user_id
        self.confirm_btn.label = f"Confirm Prune ({amount})"

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.officer_id:
            await interaction.response.send_message(
                "❌ **Action Reserved**: Only the officer who ran `/prune` can confirm or cancel it.",
                ephemeral=True,
            )
            return False
        return True

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        self.stop()

    @discord.ui.button(label="Confirm Prune", style=discord.ButtonStyle.danger, emoji="🗑️", custom_id="lunaris_prune_confirm")
    async def confirm_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        if not interaction.response.is_done():
            await interaction.response.edit_message(content="⏳ Pruning matching messages...", embed=None, view=self)
        else:
            await interaction.edit_original_response(content="⏳ Pruning matching messages...", embed=None, view=self)

        result_embed = await execute_channel_prune(
            interaction=interaction,
            amount=self.amount,
            user=self.target_user,
            contains=self.contains,
            target_type=self.target_type,
            until_message_id=self.until_message_id,
            include_pinned=self.include_pinned,
            bot_user_id=self.bot_user_id,
        )
        self.stop()
        await interaction.edit_original_response(content=None, embed=result_embed, view=self)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="↩️", custom_id="lunaris_prune_cancel")
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        for item in self.children:
            item.disabled = True
        self.stop()
        if not interaction.response.is_done():
            await interaction.response.edit_message(content="↩️ Prune cancelled. Zero messages deleted.", embed=None, view=self)
        else:
            await interaction.edit_original_response(content="↩️ Prune cancelled. Zero messages deleted.", embed=None, view=self)


class ProfileCog(commands.Cog):
    STAT_CHECK_CHANNEL_ID = getattr(config, "BOT_CHANNEL_ID", 1562141810204082348)

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._active_scans = set()
        self._scan_cooldowns = {}
        self._sticky_tasks: Dict[int, asyncio.Task] = {}
        self._sticky_locks: Dict[int, asyncio.Lock] = {}
        self._self_service_tasks: Dict[int, asyncio.Task] = {}
        self._self_service_locks: Dict[int, asyncio.Lock] = {}

    async def cog_load(self):
        """Registers persistent views with the bot upon cog load."""
        self.bot.add_view(StickyTutorialView())
        self.bot.add_view(MemberSelfServiceView())
        self.bot.add_view(MemberPortalDeskView())
        self.bot.add_view(LegacyMemberPortalDeskView())
        self.bot.add_view(JobChangeThreadApprovalView())
        self.bot.add_view(LegacyJobChangeThreadApprovalView())
        self.bot.add_view(JobRevertDMView())
        logger.info("Registered persistent StickyTutorialView, MemberSelfServiceView, MemberPortalDeskView, JobChangeThreadApprovalView, and JobRevertDMView.")

        if not self.check_job_revert_reminders.is_running():
            self.check_job_revert_reminders.start()

        # Ensure Self-Service Desk is at the bottom of #job-and-name-change on startup
        asyncio.create_task(self._init_self_service_desk_on_startup())

        # Ensure Sticky Tutorial in #stat-check is refreshed on startup
        asyncio.create_task(self._init_sticky_tutorial_on_startup())

        # Ensure Member Portal Desk in #member-portal is refreshed with latest tutorial & link button on startup
        asyncio.create_task(self._init_portal_desk_on_startup())

    def cog_unload(self):
        """Cancels background tasks on cog unload."""
        self.check_job_revert_reminders.cancel()

    @tasks.loop(minutes=15)
    async def check_job_revert_reminders(self):
        """
        Background task running every 15 minutes.
        Checks for members whose Ult Skill job change is 3+ days old and sends a revert reminder PM.
        """
        try:
            pending_reminders = await asyncio.to_thread(database.get_pending_revert_reminders)
            if not pending_reminders:
                return

            for req in pending_reminders:
                req_id = req["id"]
                user_id = req["user_id"]
                ign = req["ign"]
                old_class = req["current_class"]
                new_class = req["requested_class"]

                # Check if member already reverted or changed jobs
                prof = await asyncio.to_thread(database.get_member_profile, user_id) or {}
                active_class = prof.get("game_class") or prof.get("class") or ""

                if active_class and active_class.lower() != new_class.lower():
                    # Member already switched back or moved to another class
                    logger.info(f"Member '{ign}' (ID: {user_id}) is on '{active_class}' (was '{new_class}'). Skipping 3-day revert reminder.")
                    await asyncio.to_thread(database.update_job_revert_reminder_status, req_id, 2)
                    continue

                # Locate discord user / member
                member = None
                for g in self.bot.guilds:
                    m = g.get_member(user_id)
                    if m:
                        member = m
                        break
                if not member:
                    try:
                        member = await self.bot.fetch_user(user_id)
                    except Exception:
                        member = None

                if not member:
                    logger.warning(f"Could not find Discord user {user_id} for 3-day revert reminder.")
                    continue

                # Construct reminder embed and view
                remind_embed = discord.Embed(
                    title="⏰ Job Revert Reminder",
                    description=(
                        f"Hello **{ign}**! It has been **3 days** since you changed your job to **`{new_class}`** for Ultimate Skill usage.\n\n"
                        f"Would you like to revert back to your main class (**`{old_class}`**)?\n\n"
                        f"Click **Revert** below to instantly restore your main class and Discord roles, or **Keep** to stay on your current class."
                    ),
                    color=discord.Color.gold(),
                    timestamp=datetime.now(timezone.utc)
                )
                remind_embed.set_footer(text="LUNARIS Guild Management • 3-Day Revert Check")

                view = JobRevertDMView(original_class=old_class, current_class=new_class, request_id=req_id)
                try:
                    await member.send(embed=remind_embed, view=view)
                    await asyncio.to_thread(database.update_job_revert_reminder_status, req_id, 1)
                    logger.info(f"📩 Sent 3-day job revert reminder PM to '{ign}' (ID: {user_id}) for {new_class} -> {old_class}.")
                except discord.Forbidden:
                    logger.info(f"Could not send 3-day revert PM to '{ign}' (ID: {user_id}): DMs disabled.")
                    await asyncio.to_thread(database.update_job_revert_reminder_status, req_id, 3)
                except Exception as e:
                    logger.warning(f"Error sending 3-day revert reminder to {user_id}: {e}")
        except Exception as e:
            logger.error(f"Error in check_job_revert_reminders loop: {e}", exc_info=True)

    @check_job_revert_reminders.before_loop
    async def before_check_job_revert_reminders(self):
        await self.bot.wait_until_ready()

    async def _init_self_service_desk_on_startup(self):
        """Checks and respawns the Self-Service Desk on bot startup if needed."""
        try:
            await self.bot.wait_until_ready()
            await asyncio.sleep(2.0)
            target_id = getattr(config, "JOB_AND_NAME_CHANGE_CHANNEL_ID", 1536411341315772456)
            hr_channel_id = getattr(config, "HUMAN_RESOURCES_CHANNEL_ID", 1555966967116996628)
            # If the target is the unified Human Resources channel, LOADeskCog manages the unified desk
            if target_id == hr_channel_id:
                return
            chan = self.bot.get_channel(target_id)
            if not chan:
                try:
                    chan = await self.bot.fetch_channel(target_id)
                except Exception:
                    pass
            if chan:
                logger.info(f"Checking Self-Service Desk in #{getattr(chan, 'name', target_id)} ({target_id})...")
                await self.repost_self_service_desk(chan)
        except Exception as e:
            logger.warning(f"Could not initialize self-service desk on startup: {e}")

    async def _init_sticky_tutorial_on_startup(self):
        """Refreshes the sticky tutorial in the stat-check channel on bot startup."""
        try:
            await self.bot.wait_until_ready()
            await asyncio.sleep(2.5)
            target_id = getattr(config, "BOT_CHANNEL_ID", 1562141810204082348)
            chan = self.bot.get_channel(target_id)
            if not chan:
                try:
                    chan = await self.bot.fetch_channel(target_id)
                except Exception:
                    pass
            if chan:
                logger.info(f"Checking sticky tutorial in #{getattr(chan, 'name', target_id)} ({target_id})...")
                await self.repost_sticky_tutorial(chan, force=False)
        except Exception as e:
            logger.warning(f"Could not initialize sticky tutorial on startup: {e}")

    async def _init_portal_desk_on_startup(self):
        """Updates the existing Member Portal Desk in #member-portal in-place (or posts if missing) on bot startup."""
        try:
            await self.bot.wait_until_ready()
            await asyncio.sleep(3.0)
            target_id = getattr(config, "MEMBER_PORTAL_CHANNEL_ID", 1564007896180592740)
            if not target_id:
                return
            chan = self.bot.get_channel(target_id)
            if not chan:
                try:
                    chan = await self.bot.fetch_channel(target_id)
                except Exception:
                    chan = None
            if not chan or not hasattr(chan, "history"):
                return

            embed = build_portal_desk_embed()
            view = MemberPortalDeskView()
            bot_uid = getattr(self.bot.user, "id", None)
            existing_desk_msg = None

            async for msg in chan.history(limit=25):
                if bot_uid and getattr(msg.author, "id", None) != bot_uid:
                    continue
                if msg.embeds and any("LUNARIS MEMBER PORTAL" in (e.title or "").upper() for e in msg.embeds):
                    existing_desk_msg = msg
                    break

            if existing_desk_msg:
                await existing_desk_msg.edit(embed=embed, view=view)
                logger.info(f"Refreshed Member Portal Desk tutorial in-place in #{getattr(chan, 'name', target_id)} (msg={existing_desk_msg.id}).")
            else:
                sent = await chan.send(embed=embed, view=view)
                logger.info(f"Posted Member Portal Desk tutorial in #{getattr(chan, 'name', target_id)} (msg={sent.id}).")
        except Exception as e:
            logger.warning(f"Could not refresh Member Portal Desk on startup: {e}")

    def is_job_name_change_channel(self, channel: Any) -> bool:
        """Returns True if the channel is the designated #job-and-name-change channel or matches its name."""
        if not channel:
            return False
        hr_channel_id = getattr(config, "HUMAN_RESOURCES_CHANNEL_ID", 0)
        if hr_channel_id and getattr(channel, "id", 0) == hr_channel_id:
            return False
        target_id = getattr(config, "JOB_AND_NAME_CHANGE_CHANNEL_ID", 1556069573168726096)
        if getattr(channel, "id", 0) == target_id:
            return True
        cname = getattr(channel, "name", "").lower()
        return (
            "change-job" in cname or "change_job" in cname or
            "job-and-name-change" in cname or "job_and_name_change" in cname
        )

    def check_scan_quota_and_cooldown(
        self,
        user_id: int,
        is_officer: bool = False,
        cooldown_seconds: int = 30
    ) -> Tuple[bool, Optional[str]]:
        """
        Validates scan rate limiting and daily quotas across DM, #stat-check, and /profile (B08-F09).
        Officers are exempt from cooldown and daily quotas.
        Returns (is_allowed, error_message).
        """
        now_ts = time.time()
        last_ts = self._scan_cooldowns.get(user_id, 0)
        if not is_officer and (now_ts - last_ts) < cooldown_seconds:
            remaining = int(cooldown_seconds - (now_ts - last_ts))
            return False, f"⏳ **Scanner Cooling Down**: Please wait `{remaining}s` before scanning another screenshot."

        if not is_officer:
            try:
                daily_scans = database.execute_query(
                    "SELECT COUNT(*) as cnt FROM scanner_metrics WHERE user_id = ? AND created_at >= datetime('now', '-1 day')",
                    (user_id,), fetch_one=True
                )
                scan_count = daily_scans.get("cnt", 0) if daily_scans else 0
                if scan_count >= 5:
                    return False, "⚠️ **Daily Scan Limit Reached**: You have reached the maximum of 5 character scans per 24 hours. If your gear changed drastically, please contact an officer."
            except Exception as e_metric:
                logger.debug(f"Daily scan check bypassed: {e_metric}")

        return True, None

    def is_stat_check_channel(self, channel: Any) -> bool:
        """Returns True if the channel is the designated #stat-check channel or matches its canonical name."""
        if not channel:
            return False
        bot_chan_id = getattr(config, "BOT_CHANNEL_ID", 1562141810204082348)
        stats_chan_id = getattr(config, "STATS_CHECK_CHANNEL_ID", 1562141810204082348)
        cid = getattr(channel, "id", 0)
        if cid and (cid == bot_chan_id or cid == stats_chan_id):
            return True
        cname = getattr(channel, "name", "").lower()
        cleaned = cname.replace("📊", "").replace("┆", "").replace("│", "").replace("#", "").strip()
        return cleaned in ("stats", "stat", "stats-check", "stat-check", "stat_check", "stats_check", "bot-commands")

    async def purge_stat_check_channel(
        self,
        channel: Union[discord.TextChannel, discord.Thread],
        preserve_msg_id: Optional[int] = None
    ) -> int:
        """
        Purges non-exempt chat messages and legacy uploads from #stat-check to guarantee anti-spy privacy.
        Preserves the active sticky tutorial message, pinned messages, and authorized officer posts (B08-F12).
        Handles both fast bulk delete (<14 days) and individual deletion fallback (>=14 days).
        """
        if not channel or not isinstance(channel, (discord.TextChannel, discord.Thread)):
            return 0

        cid = channel.id
        sticky_id_str = database.get_setting(f"sticky_tutorial_msg_{cid}", "")
        sticky_id = int(sticky_id_str) if (sticky_id_str and sticky_id_str.isdigit()) else None

        total_deleted = 0
        now_ts = datetime.now(timezone.utc)
        cutoff_14d = now_ts - timedelta(days=14)

        try:
            # 1. Fast bulk purge for messages < 14 days old (always protects active sticky tutorial, pinned messages, and officer posts)
            def bulk_check(msg: discord.Message) -> bool:
                if preserve_msg_id and msg.id == preserve_msg_id:
                    return False
                if sticky_id and msg.id == sticky_id:
                    return False
                if getattr(msg, "pinned", False):
                    return False
                author = getattr(msg, "author", None)
                if author and is_officer(author):
                    return False
                msg_created = getattr(msg, "created_at", None)
                if isinstance(msg_created, datetime):
                    if not msg_created.tzinfo:
                        msg_created = msg_created.replace(tzinfo=timezone.utc)
                    return msg_created > cutoff_14d
                return True

            try:
                bulk_deleted = await channel.purge(limit=200, check=bulk_check, bulk=True)
                total_deleted += len(bulk_deleted)
                logger.info(f"🧹 Bulk purged {len(bulk_deleted)} messages (<14d) in #{getattr(channel, 'name', channel.id)}")
            except (discord.Forbidden, discord.HTTPException) as pe:
                logger.warning(f"Bulk purge encountered error, continuing with fallback: {pe}")

            # 2. Sequential fallback for any remaining legacy messages (>= 14 days old or missed)
            async for old_msg in channel.history(limit=200):
                if preserve_msg_id and old_msg.id == preserve_msg_id:
                    continue
                if sticky_id and old_msg.id == sticky_id:
                    continue
                if getattr(old_msg, "pinned", False):
                    continue
                author = getattr(old_msg, "author", None)
                if author and is_officer(author):
                    continue
                try:
                    await old_msg.delete()
                    total_deleted += 1
                    await asyncio.sleep(0.35)  # Pace to respect Discord rate limits
                except (discord.NotFound, discord.Forbidden):
                    pass
                except Exception as de:
                    logger.debug(f"Could not delete legacy message {old_msg.id}: {de}")

            logger.info(f"🧹 Total purged in #{getattr(channel, 'name', channel.id)}: {total_deleted} messages.")
            return total_deleted
        except Exception as e:
            logger.error(f"Error purging stat-check channel: {e}", exc_info=True)
            return total_deleted

    async def _auto_delete_prompt(self, msg: Optional[discord.Message], delay: float = 8.0):
        """Silently auto-deletes public feedback prompts in #stat-check to keep the channel pristine."""
        if not msg:
            return
        try:
            await asyncio.sleep(delay)
            await msg.delete()
        except (discord.NotFound, discord.Forbidden):
            pass
        except Exception as e:
            logger.debug(f"Could not auto-delete prompt {msg.id}: {e}")

    async def repost_sticky_tutorial(
        self,
        channel: Union[discord.TextChannel, discord.Thread],
        force: bool = False,
        preserve_msg_id: Optional[int] = None
    ):
        """Purges channel, ensures clean guide is at bottom, and safely deletes previous guide."""
        if not channel or not self.is_stat_check_channel(channel):
            return

        cid = channel.id
        if cid not in self._sticky_locks:
            self._sticky_locks[cid] = asyncio.Lock()

        async with self._sticky_locks[cid]:
            try:
                # 1. Check if previous sticky message is ALREADY at the bottom
                prev_msg_id_str = database.get_setting(f"sticky_tutorial_msg_{cid}", "")
                old_msg = None
                is_valid_tutorial = False
                if prev_msg_id_str and prev_msg_id_str.isdigit():
                    prev_id = int(prev_msg_id_str)
                    try:
                        old_msg = await channel.fetch_message(prev_id)
                    except (discord.NotFound, discord.Forbidden):
                        pass

                    if old_msg and old_msg.embeds:
                        emb_title = old_msg.embeds[0].title or ""
                        if "Guide" in emb_title or "Tutorial" in emb_title:
                            is_valid_tutorial = True

                    # If previous sticky message is ALREADY the latest message in channel AND is valid tutorial, skip reposting unless forced
                    if not force and is_valid_tutorial and getattr(channel, "last_message_id", None) == prev_id:
                        return

                # 2. Clean/purge all other chat messages and uploads in #stat-check before posting
                await self.purge_stat_check_channel(channel, preserve_msg_id=preserve_msg_id)

                # 3. Locate tutorial asset
                possible_paths = [
                    os.path.join(os.getcwd(), "assets", "stat_upload_tutorial.png"),
                    os.path.join(os.path.dirname(__file__), "..", "assets", "stat_upload_tutorial.png"),
                    "/home/ubuntu/ahc-bot/assets/stat_upload_tutorial.png"
                ]
                asset_path = None
                for p in possible_paths:
                    if os.path.exists(p):
                        asset_path = os.path.abspath(p)
                        break

                embed = discord.Embed(
                    title="⚔️ Character Stat Upload & Profile Guide",
                    description="Upload character screenshots directly or use `/profile` to keep your combat records up to date!",
                    color=discord.Color.from_rgb(245, 158, 11)
                )

                embed.add_field(
                    name="📸 Drop Screenshots Here or Use `/profile`",
                    value=(
                        "• **Direct Upload**: Drop up to **5 screenshots** directly into this channel.\n"
                        "• **Slash Command**: Run `/profile` with image attachments.\n"
                        "  ↳ 1️⃣ **Base Stats** *(HP, ATK, M.ATK, DEF, CRIT)*\n"
                        "  ↳ 2️⃣ **Other Attributes** *(P.DMG & M.DMG Bonus, ASPD, Pen)*\n"
                        "  ↳ 3️⃣ **Specials** *(ATK% & M.ATK%)*\n"
                        "  ↳ 4️⃣ **Gear Rating & Title**\n"
                        "  ↳ 5️⃣ **Enhancements** *(Weapon, Shield, Armor, Accessories)*"
                    ),
                    inline=False
                )

                embed.set_footer(text="LUNARIS • Upload stats here or click View My Profile below!")

                view = StickyTutorialView()

                if asset_path:
                    embed.set_image(url="attachment://stat_upload_tutorial.png")
                    file = discord.File(asset_path, filename="stat_upload_tutorial.png")
                    new_msg = await channel.send(embed=embed, file=file, view=view)
                else:
                    new_msg = await channel.send(embed=embed, view=view)

                # 4. Store new sticky message ID
                database.set_setting(f"sticky_tutorial_msg_{cid}", str(new_msg.id))
                logger.info(f"📌 Reposted sticky tutorial message {new_msg.id} in channel {cid}")

                # 5. Safely delete previous sticky tutorial now that new one is verified live
                if old_msg and old_msg.id != new_msg.id:
                    try:
                        await old_msg.delete()
                    except (discord.NotFound, discord.Forbidden):
                        pass
                    except Exception as de:
                        logger.debug(f"Could not delete previous sticky tutorial: {de}")
            except Exception as err:
                logger.error(f"Error reposting sticky tutorial in channel {cid}: {err}", exc_info=True)

    async def repost_self_service_desk(self, channel: Union[discord.TextChannel, discord.Thread]):
        """Deletes the previous Self-Service Desk post in #job-and-name-change and reposts at the bottom."""
        if not channel:
            return

        cid = channel.id
        if cid not in self._self_service_locks:
            self._self_service_locks[cid] = asyncio.Lock()

        async with self._self_service_locks[cid]:
            try:
                # 1. Fetch previous desk message ID from persistent database settings
                prev_msg_id_str = database.get_setting(f"sticky_self_service_msg_{cid}", "")
                if prev_msg_id_str and prev_msg_id_str.isdigit():
                    prev_id = int(prev_msg_id_str)
                    # If previous desk message is ALREADY the latest message in channel, skip reposting
                    if getattr(channel, "last_message_id", None) == prev_id:
                        return
                    try:
                        old_msg = await channel.fetch_message(prev_id)
                        if old_msg:
                            await old_msg.delete()
                    except (discord.NotFound, discord.Forbidden):
                        pass
                    except Exception as de:
                        logger.debug(f"Could not delete previous self-service desk {prev_id}: {de}")

                # 2. Also search recent channel history (limit 25) for any older bot desk messages to guarantee no duplicates
                bot_user_id = self.bot.user.id if self.bot.user else 0
                try:
                    async for msg in channel.history(limit=25):
                        if bot_user_id and msg.author.id == bot_user_id:
                            is_desk = any(
                                ("Character Self-Service Desk" in (e.title or "") or
                                 "Self-Service Desk" in (e.title or ""))
                                for e in msg.embeds
                            )
                            if is_desk:
                                try:
                                    await msg.delete()
                                    await asyncio.sleep(0.1)
                                except (discord.NotFound, discord.Forbidden):
                                    pass
                                except Exception:
                                    pass
                except Exception as sc_err:
                    logger.debug(f"Error scanning recent messages for old desk: {sc_err}")

                # 3. Post fresh desk embed and view
                embed = build_self_service_desk_embed()
                view = MemberSelfServiceView()
                new_msg = await channel.send(embed=embed, view=view)

                # 4. Store new desk message ID
                database.set_setting(f"sticky_self_service_msg_{cid}", str(new_msg.id))
                logger.info(f"📌 Reposted Self-Service Desk message {new_msg.id} in channel {cid}")
            except Exception as err:
                logger.error(f"Error reposting self-service desk in channel {cid}: {err}", exc_info=True)

    def schedule_self_service_repost(self, channel: Any, delay: float = 2.0):
        """Schedules a debounced repost of the Self-Service Desk in #job-and-name-change."""
        if not channel or not self.is_job_name_change_channel(channel):
            return

        cid = getattr(channel, "id", 0)
        if cid in self._self_service_tasks and not self._self_service_tasks[cid].done():
            self._self_service_tasks[cid].cancel()

        async def _delayed():
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                await self.repost_self_service_desk(channel)
            except asyncio.CancelledError:
                pass

        self._self_service_tasks[cid] = asyncio.create_task(_delayed())

    def schedule_sticky_repost(self, channel: Any, delay: float = 1.5, preserve_msg_id: Optional[int] = None):
        """Schedules a debounced repost of the sticky tutorial post in stat-check."""
        if not channel or not self.is_stat_check_channel(channel):
            return

        cid = getattr(channel, "id", 0)
        if cid in self._sticky_tasks and not self._sticky_tasks[cid].done():
            self._sticky_tasks[cid].cancel()

        async def _delayed():
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                await self.repost_sticky_tutorial(channel, preserve_msg_id=preserve_msg_id)
            except asyncio.CancelledError:
                pass

        self._sticky_tasks[cid] = asyncio.create_task(_delayed())

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Listens for chat messages in designated channels, handles screenshot uploads & chatter in #stat-check, handles PMs, and debounces sticky embeds."""
        if message.author.bot:
            return

        # 1. Handle Direct Message (PM / DM) interactions
        if message.guild is None or isinstance(message.channel, discord.DMChannel):
            image_attachments = [
                att for att in message.attachments
                if (att.content_type and att.content_type.startswith("image")) or
                   att.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
            ]
            if image_attachments:
                await self.handle_dm_stat_upload(message, image_attachments)
            else:
                text_content = message.content.strip().lower()
                if text_content in ("profile", "stats", "my stats", "check", "me", "!profile", "!stats"):
                    await self.handle_dm_profile_view(message)
            return

        if self.is_stat_check_channel(message.channel):
            image_attachments = [
                att for att in message.attachments
                if (att.content_type and att.content_type.startswith("image")) or
                   att.filename.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
            ]
            if image_attachments:
                await self.handle_stat_check_upload(message, image_attachments)
            else:
                await self.handle_stat_check_chat(message)
            return
        elif self.is_job_name_change_channel(message.channel):
            self.schedule_self_service_repost(message.channel, delay=2.0)

    async def handle_dm_stat_upload(self, message: discord.Message, image_attachments: list):
        """Processes private screenshot uploads via PM, keeping builds 100% spy-proof."""
        author = message.author
        channel = message.channel

        guild_id = config.safe_int(getattr(config, "GUILD_ID", 1313387745241989181), 1313387745241989181)
        guild = self.bot.get_guild(guild_id)
        member = guild.get_member(author.id) if guild else None

        if not member:
            await channel.send("❌ **Access Denied**: You must be an active member of the **LUNARIS** Discord server to scan character stats.")
            return

        # Concurrency scan lock - check AND acquire before any asynchronous yield (B08-F10)
        if author.id in self._active_scans:
            await channel.send("⏳ **Scan In Progress**: A scan is already running for your account. Please wait a moment.")
            return

        self._active_scans.add(author.id)
        status_msg = None
        try:
            # Check cooldown & daily quota under lock (B08-F09)
            allowed, quota_err = self.check_scan_quota_and_cooldown(author.id, is_officer=is_officer(member), cooldown_seconds=60)
            if not allowed and quota_err:
                await channel.send(quota_err)
                return

            # Image pre-validation: check for oversized attachments first
            oversized_images = [att for att in image_attachments[:5] if get_attachment_size_bytes(att) > config.MAX_IMAGE_ATTACHMENT_BYTES]
            if oversized_images:
                first_over = oversized_images[0]
                size_mb = get_attachment_size_bytes(first_over) / (1024 * 1024)
                await channel.send(f"❌ **Attachment Too Large**: `{first_over.filename}` exceeds the 10MB limit ({size_mb:.1f}MB). Please crop or compress your screenshot.")
                return

            # Image pre-validation (filter files >= 50KB or mock attachments where size==0)
            valid_images = [att for att in image_attachments[:5] if get_attachment_size_bytes(att) >= 50000 or get_attachment_size_bytes(att) == 0]
            if not valid_images:
                await channel.send("❌ **Invalid Screenshot**: Image file is too small or low-resolution (<50KB). Please attach full-resolution game screenshots.")
                return

            image_bytes_list = []
            for att in valid_images:
                try:
                    b = await att.read()
                    if b:
                        image_bytes_list.append(b)
                except Exception as read_err:
                    logger.warning(f"Failed to read DM attachment {att.filename}: {read_err}")

            if not image_bytes_list:
                return

            status_msg = await channel.send("📸 **Character screenshots received!** Scanning combat stats (100% Private)...")
            # 3-Layer Authoritative Identity Resolution
            sheet_members, sheet_mapping, roster_divs = await asyncio.gather(
                asyncio.to_thread(sheets_service.get_full_sheet_member_db),
                asyncio.to_thread(sheets_service.get_sheet_mapping_members),
                asyncio.to_thread(sheets_service.get_sheet_roster_divisions)
            )
            ign_map = database.get_member_ign_map()
            mapped_info = ign_map.get(str(author.id)) or ign_map.get(author.name.lower()) or {}
            existing = database.get_member_profile(author.id) or {}
            app_mem = database.get_member_by_user_id(author.id) or {}
            map_entry = sheet_mapping.get(str(author.id)) or {}

            mapped_ign = mapped_info.get("ign") or map_entry.get("ign") or app_mem.get("ign") or existing.get("ign") or member.display_name
            raw_sheet = sheet_members.get(mapped_ign.lower()) or sheet_members.get(sheets_service.normalize_ign_string(mapped_ign)) or {}

            if not raw_sheet:
                raw_sheet = sheet_members.get(member.display_name.lower()) or sheet_members.get(sheets_service.normalize_ign_string(member.display_name)) or {}
                if raw_sheet:
                    mapped_ign = member.display_name

            # Hard safety guard: refuse to write if not on roster
            if not raw_sheet:
                await status_msg.edit(
                    content=f"⚠️ **Character Not Linked to Master Roster**:\n"
                            f"We received your screenshots, but your Discord account (`{author}`) is not linked to any active member on the LUNARIS roster.\n"
                            f"Please ensure your server nickname in **LUNARIS** matches your In-Game Name (IGN), or contact a recruiter in <#1556057601622544415>."
                )
                return

            sheet_data = dict(raw_sheet) if isinstance(raw_sheet, dict) else {}
            if roster_divs and isinstance(roster_divs, dict) and roster_divs.get("success"):
                divs = roster_divs.get("divisions", {})
                elite_set = {str(x).lower().strip() for x in divs.get("Elite", [])}
                sub_set = {str(x).lower().strip() for x in divs.get("Sub", [])}
                ign_clean = mapped_ign.strip().lower()
                norm_clean = sheets_service.normalize_ign_string(mapped_ign)
                if ign_clean in elite_set or norm_clean in elite_set:
                    sheet_data["division"] = "Elite Division"
                elif ign_clean in sub_set or norm_clean in sub_set:
                    sheet_data["division"] = "Sub Division"

            known_class = (
                sanitize_class_name(sheet_data.get("class")) or
                sanitize_class_name(map_entry.get("class")) or
                sanitize_class_name(app_mem.get("current_class") if app_mem else None) or
                sanitize_class_name(existing.get("game_class")) or
                sanitize_class_name(existing.get("class"))
            )

            result = await asyncio.to_thread(
                ai_vision.analyze_character_screenshots,
                image_bytes_list,
                known_class
            )

            if not result.get("success"):
                database.record_scan_metric(author.id, tokens=0, is_duplicate=False, status="failed")
                err_msg = result.get("error", "Could not read combat stats from screenshot.")
                await status_msg.edit(
                    content=f"⚠️ **Could not read character screenshot**:\n`{err_msg}`\n\nPlease ensure your screenshots clearly show your character stat panel."
                )
                return

            profile_data = build_scanned_profile_data(
                result=result,
                sheet_data=sheet_data,
                existing=existing,
                app_mem=app_mem,
                mapped_ign=mapped_ign,
                author=author,
                known_class=known_class,
                map_entry=map_entry,
            )

            # Update database profile (B08-F01, B08-F20)
            saved = database.save_member_profile(author.id, guild.id, profile_data)
            if not saved:
                logger.error("Failed to persist member profile for user %s in DM scan", author.id)
                try:
                    database.record_scan_metric(author.id, tokens=0, is_duplicate=False, status="failed")
                except Exception:
                    pass
                if status_msg:
                    await status_msg.edit(content="❌ **Profile Save Failed**: Could not save profile data to database. Please try again.")
                return

            # Record image hashes and metrics only after successful persistence (B08-F01, B08-F20)
            try:
                for h in [ai_vision.compute_image_hash(b) for b in image_bytes_list if b]:
                    database.record_image_hash(author.id, h)
                database.record_scan_metric(author.id, tokens=500, is_duplicate=False, status="success")
                self._scan_cooldowns[author.id] = time.time()
            except Exception as e_metric:
                logger.warning("Error recording scan metrics/hashes in DM scan for %s: %s", author.id, e_metric)

            # Sync to Google Sheets DB tab
            if profile_data.get("ign"):
                await asyncio.to_thread(sheets_service.update_sheet_member_stats, profile_data["ign"], profile_data)

            # Build and send profile card in DM
            embed = build_profile_embed(member, guild.id, profile_data, sheet_data)
            view = ProfileView(member, guild.id, profile_data, sheet_data, timeout=300.0)
            await status_msg.edit(
                content="✨ **Character Profile Scanned & Synced to Master Roster!** *(100% Private)*",
                embed=embed,
                view=view
            )
        except Exception as e_dm:
            logger.error(f"Error processing DM stat upload: {e_dm}", exc_info=True)
            if status_msg:
                await status_msg.edit(content=f"⚠️ An unexpected error occurred while scanning your screenshots: `{e_dm}`")
        finally:
            self._active_scans.discard(author.id)

    async def handle_dm_profile_view(self, message: discord.Message):
        """Displays a member's character profile privately in DM."""
        author = message.author
        guild_id = config.safe_int(getattr(config, "GUILD_ID", 1313387745241989181), 1313387745241989181)
        guild = self.bot.get_guild(guild_id)
        member = guild.get_member(author.id) if guild else None

        if not member:
            await message.channel.send("❌ **Access Denied**: You must be an active member of the **LUNARIS** Discord server to view your profile.")
            return

        profile = database.get_member_profile(author.id) or {}
        app_mem = database.get_member_by_user_id(author.id) or {}

        sheet_members, sheet_mapping, roster_divs = await asyncio.gather(
            asyncio.to_thread(sheets_service.get_full_sheet_member_db),
            asyncio.to_thread(sheets_service.get_sheet_mapping_members),
            asyncio.to_thread(sheets_service.get_sheet_roster_divisions)
        )
        map_entry = sheet_mapping.get(str(author.id)) or {}
        ign_map = database.get_member_ign_map()
        mapped_info = ign_map.get(str(author.id)) or ign_map.get(author.name.lower()) or {}
        mapped_ign = mapped_info.get("ign") or map_entry.get("ign") or app_mem.get("ign") or profile.get("ign") or member.display_name

        raw_sheet = sheet_members.get(mapped_ign.lower()) or sheet_members.get(sheets_service.normalize_ign_string(mapped_ign)) or {}
        sheet_data = dict(raw_sheet) if isinstance(raw_sheet, dict) else {}

        if roster_divs and isinstance(roster_divs, dict) and roster_divs.get("success"):
            divs = roster_divs.get("divisions", {})
            elite_set = {str(x).lower().strip() for x in divs.get("Elite", [])}
            sub_set = {str(x).lower().strip() for x in divs.get("Sub", [])}
            ign_clean = mapped_ign.strip().lower()
            norm_clean = sheets_service.normalize_ign_string(mapped_ign)
            if ign_clean in elite_set or norm_clean in elite_set:
                sheet_data["division"] = "Elite Division"
            elif ign_clean in sub_set or norm_clean in sub_set:
                sheet_data["division"] = "Sub Division"

        embed = build_profile_embed(member, guild.id, profile, sheet_data)
        view = ProfileView(member, guild.id, profile, sheet_data, timeout=300.0)
        await message.channel.send(embed=embed, view=view)

    async def handle_stat_check_upload(self, message: discord.Message, image_attachments: list):
        """Processes screenshot uploads in #stat-check, securing builds from spies and offering ephemeral profile inspection."""
        author = message.author
        channel = message.channel
        guild_id = message.guild.id if message.guild else 0
        guild = message.guild or self.bot.get_guild(guild_id)
        member = guild.get_member(author.id) if (guild and hasattr(guild, "get_member")) else None

        # Concurrency scan lock: check AND acquire before any asynchronous yield (B08-F10)
        if author.id in self._active_scans:
            try:
                busy_msg = await channel.send(
                    f"⏳ <@{author.id}> **A scan is already in progress for your character.** Please wait a moment."
                )
                asyncio.create_task(self._auto_delete_prompt(busy_msg, delay=8.0))
            except Exception:
                pass
            return

        self._active_scans.add(author.id)
        prompt_msg = None
        try:
            # B08-F09: Quota & cooldown check under lock
            is_off = is_officer(member or author)
            allowed, quota_err = self.check_scan_quota_and_cooldown(author.id, is_officer=is_off, cooldown_seconds=30)
            if not allowed and quota_err:
                try:
                    await message.delete()
                except Exception:
                    pass
                try:
                    q_msg = await channel.send(f"<@{author.id}> {quota_err}")
                    asyncio.create_task(self._auto_delete_prompt(q_msg, delay=8.0))
                except Exception:
                    pass
                return

            # B08-F11: Attempt deletion of public message FIRST before reading attachments
            deletion_succeeded = False
            try:
                await message.delete()
                deletion_succeeded = True
            except (discord.NotFound, discord.Forbidden) as de:
                logger.warning(f"Failed to delete public upload message {message.id} in stat-check ({de}); aborting scan to protect privacy.")
            except Exception as de:
                logger.warning(f"Unexpected error deleting public upload message {message.id} ({de}); aborting scan to protect privacy.")

            if not deletion_succeeded:
                # B08-F11: If public deletion fails, ABORT OCR immediately without reading attachments
                try:
                    alert_msg = await channel.send(
                        f"⚠️ <@{author.id}> **Privacy Alert**: Could not remove your screenshot from the public channel. "
                        f"Scan aborted to protect your build privacy. Please ensure the bot has **Manage Messages** permission, or use `/profile` / private DM."
                    )
                    coro = self._auto_delete_prompt(alert_msg, delay=12.0)
                    try:
                        asyncio.create_task(coro)
                    except Exception:
                        coro.close()
                except Exception:
                    pass
                return

            # Check for oversized attachments before downloading
            oversized_images = [att for att in image_attachments[:5] if get_attachment_size_bytes(att) > config.MAX_IMAGE_ATTACHMENT_BYTES]
            if oversized_images:
                first_over = oversized_images[0]
                size_mb = get_attachment_size_bytes(first_over) / (1024 * 1024)
                try:
                    over_msg = await channel.send(
                        f"❌ <@{author.id}> **Attachment Too Large**: `{first_over.filename}` exceeds the 10MB limit ({size_mb:.1f}MB). Please crop or compress your screenshot."
                    )
                    asyncio.create_task(self._auto_delete_prompt(over_msg, delay=12.0))
                except Exception:
                    pass
                return

            # 1. Download image bytes in memory only after message is safely deleted
            image_bytes_list = []
            for att in image_attachments[:5]:
                try:
                    b = await att.read()
                    if b:
                        image_bytes_list.append(b)
                except Exception as read_err:
                    logger.warning(f"Failed to read attachment {att.filename}: {read_err}")

            if not image_bytes_list:
                return

            prompt_msg = await channel.send(
                f"📸 <@{author.id}> **Character screenshot received!** Scanning combat stats..."
            )

            # Look up mapped IGN and class
            ign_map = database.get_member_ign_map()
            mapped_info = ign_map.get(str(author.id)) or ign_map.get(author.name.lower()) or {}
            existing = database.get_member_profile(author.id) or {}
            app_mem = database.get_member_by_user_id(author.id) or {}

            sheet_members, sheet_mapping, roster_divs = await asyncio.gather(
                asyncio.to_thread(sheets_service.get_full_sheet_member_db),
                asyncio.to_thread(sheets_service.get_sheet_mapping_members),
                asyncio.to_thread(sheets_service.get_sheet_roster_divisions)
            )
            map_entry = sheet_mapping.get(str(author.id)) or {}
            mapped_ign = mapped_info.get("ign") or map_entry.get("ign") or getattr(author, "display_name", str(author))
            raw_sheet = sheet_members.get(mapped_ign.lower()) or sheet_members.get(sheets_service.normalize_ign_string(mapped_ign)) or {}
            sheet_data = dict(raw_sheet) if isinstance(raw_sheet, dict) else {}

            if roster_divs and isinstance(roster_divs, dict) and roster_divs.get("success"):
                divs = roster_divs.get("divisions", {})
                elite_set = {str(x).lower().strip() for x in divs.get("Elite", [])}
                sub_set = {str(x).lower().strip() for x in divs.get("Sub", [])}
                ign_clean = mapped_ign.strip().lower()
                norm_clean = sheets_service.normalize_ign_string(mapped_ign)
                if ign_clean in elite_set or norm_clean in elite_set:
                    sheet_data["division"] = "Elite Division"
                elif ign_clean in sub_set or norm_clean in sub_set:
                    sheet_data["division"] = "Sub Division"

            known_class = (
                sanitize_class_name(sheet_data.get("class")) or
                sanitize_class_name(map_entry.get("class")) or
                sanitize_class_name(app_mem.get("current_class") if app_mem else None) or
                sanitize_class_name(existing.get("game_class")) or
                sanitize_class_name(existing.get("class"))
            )

            result = await asyncio.to_thread(
                ai_vision.analyze_character_screenshots,
                image_bytes_list,
                known_class
            )

            if not result.get("success"):
                database.record_scan_metric(author.id, tokens=0, is_duplicate=False, status="failed")
                err_msg = result.get("error", "Could not read combat stats from screenshot.")
                fail_view = StatCheckActionPromptView(target_user_id=author.id, guild_id=guild_id, show_guide=True, timeout=8.0)
                if prompt_msg:
                    fail_view.message = prompt_msg
                    await prompt_msg.edit(
                        content=f"⚠️ <@{author.id}> **Could not read stats from screenshot:** `{err_msg}`\n"
                                f"You can view your profile or enter stats manually using the buttons below:",
                        view=fail_view
                    )
                    asyncio.create_task(self._auto_delete_prompt(prompt_msg, delay=8.0))
                return

            profile_data = build_scanned_profile_data(
                result=result,
                sheet_data=sheet_data,
                existing=existing,
                app_mem=app_mem,
                mapped_ign=mapped_ign,
                author=author,
                known_class=known_class,
                map_entry=map_entry,
            )

            # Update database profile (B08-F20)
            saved = database.save_member_profile(author.id, guild_id, profile_data)
            if not saved:
                logger.error("Failed to persist member profile for user %s in stat-check upload", author.id)
                try:
                    database.record_scan_metric(author.id, tokens=0, is_duplicate=False, status="failed")
                except Exception:
                    pass
                if prompt_msg:
                    fail_view = StatCheckActionPromptView(target_user_id=author.id, guild_id=guild_id, show_guide=True, timeout=8.0)
                    fail_view.message = prompt_msg
                    await prompt_msg.edit(
                        content=f"❌ <@{author.id}> **Database Save Failed**: Could not save profile stats to database. Please try again.",
                        view=fail_view
                    )
                    asyncio.create_task(self._auto_delete_prompt(prompt_msg, delay=8.0))
                return

            # Record hashes and metrics only after successful persistence (B08-F20)
            try:
                for h in [ai_vision.compute_image_hash(b) for b in image_bytes_list if b]:
                    database.record_image_hash(author.id, h)
                database.record_scan_metric(author.id, tokens=500, is_duplicate=False, status="success")
                self._scan_cooldowns[author.id] = time.time()
            except Exception as e_metric:
                logger.warning("Error recording scan metrics/hashes in stat-check scan for %s: %s", author.id, e_metric)

            if profile_data.get("ign"):
                asyncio.create_task(
                    asyncio.to_thread(sheets_service.update_sheet_member_stats, profile_data["ign"], profile_data)
                )

            success_view = StatCheckActionPromptView(target_user_id=author.id, guild_id=guild_id, show_guide=False, timeout=8.0)
            if prompt_msg:
                success_view.message = prompt_msg
                await prompt_msg.edit(
                    content=f"✨ <@{author.id}> **Character Profile Scanned & Updated!**\n"
                            f"Click below to view your stats in private:",
                    view=success_view
                )
                asyncio.create_task(self._auto_delete_prompt(prompt_msg, delay=8.0))
        except Exception as scan_err:
            logger.error(f"Error handling stat-check screenshot upload for {author.id}: {scan_err}", exc_info=True)
            if prompt_msg:
                err_view = StatCheckActionPromptView(target_user_id=author.id, guild_id=guild_id, show_guide=True, timeout=8.0)
                err_view.message = prompt_msg
                try:
                    await prompt_msg.edit(
                        content=f"⚠️ <@{author.id}> An unexpected error occurred while processing your upload. "
                                f"You can view your profile or edit your stats manually below:",
                        view=err_view
                    )
                    asyncio.create_task(self._auto_delete_prompt(prompt_msg, delay=8.0))
                except Exception:
                    pass
        finally:
            self._active_scans.discard(author.id)
            preserve_id = prompt_msg.id if prompt_msg else None
            self.schedule_sticky_repost(channel, delay=2.0, preserve_msg_id=preserve_id)

    async def handle_stat_check_chat(self, message: discord.Message):
        """Handles non-screenshot text messages in #stat-check by clearing clutter and preserving clean channel state."""
        author = message.author
        channel = message.channel
        guild_id = message.guild.id if message.guild else 0

        # Allow officers to chat or post announcements in #stat-check without auto-deletion
        if is_officer(author):
            return

        # Delete public chat message immediately to keep channel pristine
        try:
            if message.guild and hasattr(channel, "permissions_for"):
                if channel.permissions_for(message.guild.me).manage_messages:
                    await message.delete()
            else:
                await message.delete()
        except (discord.NotFound, discord.Forbidden):
            pass
        except Exception as de:
            logger.debug(f"Could not delete chat message in stat-check: {de}")

        self.schedule_sticky_repost(channel, delay=2.0)

    @app_commands.command(
        name="portal",
        description="Access the LUNARIS Web Portal (1-click login link & 6-digit PIN)"
    )
    async def portal_command(self, interaction: discord.Interaction):
        await MemberPortalDeskView().handle_portal_login(interaction)

    @app_commands.command(
        name="setup-portal-desk",
        description="Officer: Post the persistent Member Portal Desk into the current channel"
    )
    async def setup_portal_desk_command(self, interaction: discord.Interaction):
        if not is_officer(interaction.user):
            await interaction.response.send_message("❌ Officer privileges required.", ephemeral=True)
            return

        embed = build_portal_desk_embed()
        view = MemberPortalDeskView()
        await interaction.channel.send(embed=embed, view=view)
        await interaction.response.send_message("✅ Posted Member Portal Desk to this channel!", ephemeral=True)

    @app_commands.command(
        name="prune",
        description="Officer: Bulk-delete channel messages with smart filters & sticky desk protection"
    )
    @app_commands.describe(
        amount="Number of matching messages to delete (1–500, default: 100)",
        user="Only delete messages sent by this user",
        contains="Only delete messages containing this text (case-insensitive)",
        target_type="Filter which message types to delete (default: All)",
        until_message_id="Stop before this message ID or link (keeps it and older messages)",
        include_pinned="Also delete pinned messages (default: False — protected)"
    )
    async def prune_command(
        self,
        interaction: discord.Interaction,
        amount: app_commands.Range[int, 1, 500] = 100,
        user: Optional[discord.User] = None,
        contains: Optional[str] = None,
        target_type: Literal["All", "Bots Only", "Humans Only", "Images & Attachments", "Links Only"] = "All",
        until_message_id: Optional[str] = None,
        include_pinned: bool = False,
    ):
        if not is_officer(interaction.user):
            database.log_security_event(
                "PRUNE_UNAUTHORIZED",
                user_id=getattr(interaction.user, "id", 0),
                username=str(interaction.user),
                details=f"Unauthorized /prune attempt in channel={getattr(interaction, 'channel_id', None)} requested={amount}",
            )
            await interaction.response.send_message(
                "❌ **Access Denied**: Officer privileges required to use `/prune`.",
                ephemeral=True,
            )
            return

        channel = getattr(interaction, "channel", None)
        if not interaction.guild or not channel or not hasattr(channel, "history"):
            await interaction.response.send_message(
                "❌ `/prune` can only be used inside a server text channel or thread.",
                ephemeral=True,
            )
            return

        bot_member = getattr(interaction.guild, "me", None)
        if hasattr(channel, "permissions_for") and bot_member is not None:
            perms = channel.permissions_for(bot_member)
            if not getattr(perms, "manage_messages", False) or not getattr(perms, "read_message_history", False):
                await interaction.response.send_message(
                    "❌ **Missing Bot Permissions**: I need both **Manage Messages** and **Read Message History** in this channel to run `/prune`.",
                    ephemeral=True,
                )
                return

        parsed_until_id: Optional[int] = None
        if until_message_id and until_message_id.strip():
            parsed_until_id = _parse_discord_message_id(until_message_id)
            if parsed_until_id is None:
                await interaction.response.send_message(
                    "❌ **Invalid `until_message_id`**: Provide a valid Discord message ID or message link.",
                    ephemeral=True,
                )
                return

        bot_uid = getattr(getattr(self.bot, "user", None), "id", None)
        normalized_type = target_type or "All"

        if amount > 100:
            filter_summary = _format_prune_filter_summary(
                user=user,
                contains=contains,
                target_type=normalized_type,
                until_message_id=parsed_until_id,
                include_pinned=include_pinned,
            )
            warn_embed = discord.Embed(
                title=f"⚠️ Confirm Large Channel Prune (Up to {amount} Messages)",
                description=(
                    f"You are about to delete up to **{amount}** matching message(s) in {channel.mention if hasattr(channel, 'mention') else f'#{channel.id}'}.\n\n"
                    f"• **Filters**: {filter_summary}\n"
                    f"• Active LUNARIS sticky desks, panels, and pending review cards are **always preserved**.\n\n"
                    f"Click **Confirm Prune** below within 60 seconds to proceed."
                ),
                color=0xf39c12,
            )
            confirm_view = PruneConfirmationView(
                officer_id=interaction.user.id,
                amount=amount,
                user=user,
                contains=contains,
                target_type=normalized_type,
                until_message_id=parsed_until_id,
                include_pinned=include_pinned,
                bot_user_id=bot_uid,
            )
            await interaction.response.send_message(embed=warn_embed, view=confirm_view, ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        result_embed = await execute_channel_prune(
            interaction=interaction,
            amount=amount,
            user=user,
            contains=contains,
            target_type=normalized_type,
            until_message_id=parsed_until_id,
            include_pinned=include_pinned,
            bot_user_id=bot_uid,
        )
        await interaction.followup.send(embed=result_embed, ephemeral=True)

    @app_commands.command(
        name="profile",
        description="View profile or attach screenshots (Stats, Gear Rating, Title, Enhancements)"
    )
    @app_commands.describe(
        member="View another member's profile (defaults to yourself)",
        image1="Screenshot (Stats, Gear Rating, Title, or Enhancement)",
        image2="Additional screenshot (Other Attributes, Specials, or Gear)",
        image3="Additional screenshot (Title screen, Enhance screen, or Roster)",
        image4="Additional screenshot (e.g. Gear Rating & Title)",
        image5="Additional screenshot (e.g. Equipment Enhancements)"
    )
    async def profile_command(
        self,
        interaction: discord.Interaction,
        member: Optional[Union[discord.Member, discord.User]] = None,
        image1: Optional[discord.Attachment] = None,
        image2: Optional[discord.Attachment] = None,
        image3: Optional[discord.Attachment] = None,
        image4: Optional[discord.Attachment] = None,
        image5: Optional[discord.Attachment] = None
    ):
        if not await enforce_bot_channel(interaction, allow_dm=True):
            return

        guild_id = interaction.guild_id or getattr(config, "GUILD_ID", 1313387745241989181)
        guild = interaction.guild or self.bot.get_guild(guild_id)
        if not interaction.guild and guild:
            g_mem = guild.get_member(interaction.user.id)
            if not g_mem:
                try:
                    g_mem = await guild.fetch_member(interaction.user.id)
                except Exception:
                    g_mem = None
            if not g_mem:
                await interaction.response.send_message(
                    "❌ **Access Denied**: You must be an active member of the **LUNARIS** Discord server to view your profile.",
                    ephemeral=True
                )
                return
            if not member:
                member = g_mem

        # Condition 1: Screenshots attached -> Run Character Scan & Update
        if image1 or image2 or image3 or image4 or image5:
            target = member or interaction.user
            if member and member.id != interaction.user.id and not is_officer(interaction):
                await interaction.response.send_message(
                    "❌ **Access Denied**: Only Guild Officers can scan stats for other members. You can only scan screenshots for your own profile!",
                    ephemeral=True
                )
                return

            # Concurrency scan lock: check AND acquire before any asynchronous yield (B08-F10)
            if target.id in self._active_scans:
                await interaction.response.send_message(
                    "⏳ **Scan In Progress**: A character scan is already running for your account. Please wait a moment for it to complete!",
                    ephemeral=True
                )
                return

            self._active_scans.add(target.id)
            try:
                # Quota and cooldown admission under lock (B08-F09)
                is_off = is_officer(interaction)
                allowed, quota_err = self.check_scan_quota_and_cooldown(target.id, is_officer=is_off, cooldown_seconds=30)
                if not allowed and quota_err:
                    await interaction.response.send_message(quota_err, ephemeral=True)
                    return

                await interaction.response.defer(ephemeral=True, thinking=True)

                attachments = [att for att in [image1, image2, image3, image4, image5] if att is not None]

                async def update_scan_progress(pct: int, status: str):
                    try:
                        p_embed = build_scanner_progress_embed(pct, status, len(attachments))
                        await interaction.edit_original_response(content="", embed=p_embed)
                    except Exception as pe:
                        logger.debug(f"Scan progress update skipped: {pe}")

                # Stage 1: Ingesting & downloading screenshots concurrently
                await update_scan_progress(15, "📥 Receiving your screenshots...")

                for att in attachments:
                    if not att.content_type or not att.content_type.startswith("image/"):
                        await interaction.edit_original_response(content="❌ Please attach valid image files (PNG or JPEG).", embed=None)
                        return
                    att_size = get_attachment_size_bytes(att)
                    if att_size > config.MAX_IMAGE_ATTACHMENT_BYTES:
                        size_mb = att_size / (1024 * 1024)
                        await interaction.edit_original_response(
                            content=f"❌ Attachment `{att.filename}` exceeds the 10MB limit ({size_mb:.1f}MB). Please crop or compress your screenshot.",
                            embed=None,
                        )
                        return

                image_bytes_list = await asyncio.gather(*(att.read() for att in attachments))

                # Stage 2: Preparing image crops & checking cache
                await update_scan_progress(35, "🔍 Preparing image crops...")

                hashes = [ai_vision.compute_image_hash(b) for b in image_bytes_list if b]
                all_duplicate = True if hashes else False
                for h in hashes:
                    if not database.check_image_hash_exists(target.id, h, hours=1):
                        all_duplicate = False
                        break

                if all_duplicate:
                    existing = database.get_member_profile(target.id) or {}
                    # Only treat as duplicate if existing profile has valid saved stats
                    # This guarantees users can view their saved profile after a retry or immediately re-scan if a previous scan was genuinely incomplete.
                    has_valid_saved_stats = bool(
                        existing.get("hp", 0) > 0 or
                        existing.get("base_atk", 0) > 0 or
                        existing.get("base_matk", 0) > 0 or
                        existing.get("gear_rating", 0) > 0 or
                        existing.get("gear", 0) > 0 or
                        existing.get("enhancement_weapon") or
                        existing.get("enhancement_armor")
                    )
                    if has_valid_saved_stats:
                        database.record_scan_metric(target.id, tokens=0, is_duplicate=True)
                        app_mem = database.get_member_by_user_id(target.id) or {}
                        ign_map = database.get_member_ign_map()
                        mapped_info = ign_map.get(str(target.id)) or ign_map.get(target.name.lower()) or {}
                        mapped_ign = mapped_info.get("ign") or database.get_setting(f"user_ign_map_{target.id}")
                        ign = mapped_ign or app_mem.get("ign") or existing.get("ign") or getattr(target, "display_name", str(target))
                        sheet_members = await asyncio.to_thread(sheets_service.get_full_sheet_member_db)
                        sheet_data = sheet_members.get(ign.lower()) or sheet_members.get(sheets_service.normalize_ign_string(ign)) or {}
                        embed = build_profile_embed(target, interaction.guild_id or 0, existing, sheet_data)
                        view = ProfileView(target, interaction.guild_id or 0, existing, sheet_data)
                        await interaction.edit_original_response(
                            content=f"<@{target.id}> ⚠️ **Screenshot Already Scanned**: This exact screenshot has already been processed and your character stats are current.\n"
                                    f"If your stats increased in-game, please take a fresh screenshot or click **✏️ Edit Stats** below.",
                            embed=embed,
                            view=view
                        )
                        return

                # Retain validated guild_id resolved at line 4343 (B08-F19)
                existing = database.get_member_profile(target.id) or {}
                app_mem = database.get_member_by_user_id(target.id) or {}

                # Stage 3: Reading stats & attributes
                await update_scan_progress(65, "⚔️ Reading your stats & combat attributes...")

                # Fetch Google Sheets DB, Mapping tabs, and Lineup Roster divisions concurrently
                sheet_members, sheet_mapping, roster_divs = await asyncio.gather(
                    asyncio.to_thread(sheets_service.get_full_sheet_member_db),
                    asyncio.to_thread(sheets_service.get_sheet_mapping_members),
                    asyncio.to_thread(sheets_service.get_sheet_roster_divisions)
                )
                map_entry = sheet_mapping.get(str(target.id)) or {}
                ign_map = database.get_member_ign_map()
                mapped_info = ign_map.get(str(target.id)) or {}
                mapped_ign = mapped_info.get("ign") or map_entry.get("ign") or getattr(target, "display_name", str(target))
                raw_sheet = sheet_members.get(mapped_ign.lower()) or sheet_members.get(sheets_service.normalize_ign_string(mapped_ign)) or {}
                sheet_data = dict(raw_sheet) if isinstance(raw_sheet, dict) else {}

                if roster_divs and isinstance(roster_divs, dict) and roster_divs.get("success"):
                    divs = roster_divs.get("divisions", {})
                    elite_set = {str(x).lower().strip() for x in divs.get("Elite", [])}
                    sub_set = {str(x).lower().strip() for x in divs.get("Sub", [])}
                    ign_clean = mapped_ign.strip().lower()
                    norm_clean = sheets_service.normalize_ign_string(mapped_ign)
                    if ign_clean in elite_set or norm_clean in elite_set:
                        sheet_data["division"] = "Elite Division"
                    elif ign_clean in sub_set or norm_clean in sub_set:
                        sheet_data["division"] = "Sub Division"

                sheet_entry = sheet_data

                known_class = (
                    sanitize_class_name(sheet_data.get("class")) or
                    sanitize_class_name(map_entry.get("class")) or
                    sanitize_class_name(app_mem.get("current_class") if app_mem else None) or
                    sanitize_class_name(existing.get("game_class")) or
                    sanitize_class_name(existing.get("class"))
                )

                result = await asyncio.to_thread(
                    ai_vision.analyze_character_screenshots,
                    image_bytes_list,
                    known_class
                )

                if not result.get("success"):
                    database.record_scan_metric(target.id, tokens=0, is_duplicate=False, status="failed")
                    err_msg = result.get("error", "Could not read combat stats from screenshot.")
                    sheet_data = sheet_members.get((existing.get("ign") or "").lower()) or {}
                    embed = build_profile_embed(target, guild_id, existing, sheet_data)
                    view = ProfileView(target, guild_id, existing, sheet_data)
                    await interaction.edit_original_response(
                        content=f"⚠️ **Could not read character screenshot**:\n`{err_msg}`\n\n"
                                f"You can still enter your stats manually using the **Edit Stats** button below!",
                        embed=embed,
                        view=view
                    )
                    return

                # Determine scan characteristics from OCR result
                is_refine = bool(result.get("is_refine_screen", False))
                has_combat_scanned = bool(
                    result.get("hp") or
                    result.get("base_atk") or
                    result.get("base_matk") or
                    result.get("dmg_bonus") or
                    result.get("atk_matk_percent") or
                    result.get("pdmg_bonus") or
                    result.get("mdmg_bonus") or
                    result.get("patk_percent") or
                    result.get("matk_percent") or
                    result.get("def") or
                    result.get("mdef")
                )

                has_gear_scanned = bool(
                    result.get("gear_rating") or
                    result.get("title") or
                    result.get("enhancement_weapon") or
                    result.get("enhancement_accessories") or
                    result.get("enhancement_armor") or
                    result.get("aggressive") or
                    result.get("defensive")
                )

                if is_refine and not has_combat_scanned and not has_gear_scanned:
                    # Genuinely unsupported dedicated Refine anvil screen with zero combat or gear info: Preserve existing profile without changes
                    try:
                        for h in hashes:
                            database.record_image_hash(target.id, h)
                        database.record_scan_metric(target.id, tokens=500, is_duplicate=False, status="wrong_screen")
                        self._scan_cooldowns[target.id] = time.time()
                    except Exception as e_metric:
                        logger.warning("Error recording scan metrics/hashes in refine screen check for %s: %s", target.id, e_metric)

                    tag_content = (
                        f"<@{target.id}> ⚠️ **Wrong Screen Detected**: You uploaded a screenshot from the **Refine** tab (showing equipment level Lv.80 and refine +12). "
                        f"Equipment enhancements are located under the **Enhance** tab (showing 'Enhance LV.xx'). Your existing profile was preserved without changes."
                    )
                    embed = build_profile_embed(target, guild_id, existing, sheet_data)
                    view = ProfileView(target, guild_id, existing, sheet_data, interaction=interaction, timeout=60.0)
                    await interaction.edit_original_response(content=tag_content, embed=embed, view=view)
                    await UserEphemeralManager.register(target.id, interaction.channel_id, interaction, view)
                    return

                # Stage 4: Updating character profile
                await update_scan_progress(85, "📊 Updating your character profile...")

                profile_data = build_scanned_profile_data(
                    result=result,
                    sheet_data=sheet_data,
                    existing=existing,
                    app_mem=app_mem,
                    mapped_ign=mapped_ign,
                    author=target,
                    known_class=known_class,
                    map_entry=map_entry,
                )

                # Calculate Stat Gains comparing against existing stats
                old_is_magic = ai_vision.is_magic_class(existing.get("class") or existing.get("game_class") or profile_data["class"])
                old_hp = int(existing.get("hp") or 0)
                old_atk = int(existing.get("base_matk" if old_is_magic else "base_atk") or 0)
                old_dmg_bonus = float(existing.get("dmg_bonus") or 0.0)
                old_atk_pct = float(existing.get("atk_matk_percent") or 0.0)
                old_gear = int(existing.get("gear_rating") or existing.get("gear") or 0)

                _, old_wep_num = sheets_service.safe_enhancement_stat(existing.get("enhancement_weapon"))
                _, new_wep_num = sheets_service.safe_enhancement_stat(profile_data["enhancement_weapon"])

                growth_deltas = {}
                if old_hp > 0 and profile_data["hp"] > old_hp:
                    growth_deltas["hp"] = {"old": old_hp, "new": profile_data["hp"], "diff": profile_data["hp"] - old_hp}

                new_atk_val = profile_data["base_matk"] if old_is_magic else profile_data["base_atk"]
                if old_atk > 0 and new_atk_val > old_atk:
                    growth_deltas["atk"] = {
                        "label": "Base M.ATK" if old_is_magic else "Base ATK",
                        "old": old_atk,
                        "new": new_atk_val,
                        "diff": new_atk_val - old_atk
                    }

                if old_dmg_bonus > 0 and profile_data["dmg_bonus"] > old_dmg_bonus:
                    growth_deltas["dmg_bonus"] = {
                        "old": old_dmg_bonus,
                        "new": profile_data["dmg_bonus"],
                        "diff": round(profile_data["dmg_bonus"] - old_dmg_bonus, 2)
                    }

                if old_atk_pct > 0 and profile_data["atk_matk_percent"] > old_atk_pct:
                    growth_deltas["atk_pct"] = {
                        "old": old_atk_pct,
                        "new": profile_data["atk_matk_percent"],
                        "diff": round(profile_data["atk_matk_percent"] - old_atk_pct, 2)
                    }

                if old_gear > 0 and profile_data["gear_rating"] > old_gear:
                    growth_deltas["gear"] = {
                        "old": old_gear,
                        "new": profile_data["gear_rating"],
                        "diff": profile_data["gear_rating"] - old_gear
                    }

                if old_wep_num > 0 and new_wep_num > old_wep_num:
                    growth_deltas["wep_enh"] = {
                        "old": old_wep_num,
                        "new": new_wep_num,
                        "diff": new_wep_num - old_wep_num
                    }

                # Update database profile (B08-F20)
                saved = database.save_member_profile(target.id, guild_id, profile_data)
                if not saved:
                    logger.error("Failed to persist member profile for user %s in profile command", target.id)
                    try:
                        database.record_scan_metric(target.id, tokens=0, is_duplicate=False, status="failed")
                    except Exception:
                        pass
                    await interaction.edit_original_response(
                        content=f"❌ **Profile Save Failed**: Could not save profile stats for <@{target.id}> to the database. Please try again."
                    )
                    return

                # Record hashes and metrics only after successful persistence (B08-F20)
                try:
                    for h in hashes:
                        database.record_image_hash(target.id, h)
                    database.record_scan_metric(target.id, tokens=500, is_duplicate=False, status="success")
                    self._scan_cooldowns[target.id] = time.time()
                except Exception as e_metric:
                    logger.warning("Error recording scan metrics/hashes in profile command for %s: %s", target.id, e_metric)

                if profile_data.get("ign"):
                    asyncio.create_task(
                        asyncio.to_thread(sheets_service.update_sheet_member_stats, profile_data["ign"], profile_data)
                    )

                # Smart Crop Completeness Inspection & User Tagging Notification
                completeness = ai_vision.check_scan_completeness(result)

                embed = build_profile_embed(target, guild_id, profile_data, sheet_data, growth_deltas=growth_deltas)

                # Determine user tag alert message
                has_extracted_enh = bool(result.get("enhancement_weapon") or result.get("enhancement_accessories") or result.get("enhancement_armor"))
                if is_refine and has_combat_scanned and not has_extracted_enh:
                    tag_content = (
                        f"<@{target.id}> ⚠️ **Refine Screen Skipped**: Combat stats were updated, but the Refine screenshot was skipped. "
                        f"Please attach the **Enhance** tab for equipment enhancements!"
                    )
                elif not completeness.get("is_complete") and completeness.get("tip_message"):
                    clean_tip = completeness.get("tip_message", "").replace("**", "")
                    embed.set_footer(text=f"LUNARIS • 💡 Stat Scan Tip: {clean_tip}")
                    tag_content = f"<@{target.id}> 💡 **Stat Scan Tip**: {completeness.get('tip_message')}"
                else:
                    tag_content = f"<@{target.id}> ✨ **Character Profile Updated!**"

                view = ProfileView(target, guild_id, profile_data, sheet_data, interaction=interaction, timeout=60.0)
                await interaction.edit_original_response(content=tag_content, embed=embed, view=view)
                await UserEphemeralManager.register(target.id, interaction.channel_id, interaction, view)
                return
            except Exception as scan_err:
                logger.error(f"Unexpected error during profile scan: {scan_err}", exc_info=True)
                if 'saved' in locals() and saved and 'profile_data' in locals():
                    err_embed = build_profile_embed(target, guild_id, profile_data, sheet_data if 'sheet_data' in locals() else {})
                    err_view = ProfileView(target, guild_id, profile_data, sheet_data if 'sheet_data' in locals() else {}, interaction=interaction, timeout=60.0)
                    content_msg = (
                        f"<@{target.id}> ✨ **Character Profile Updated!**\n"
                        f"*(Your stats were successfully saved to the database, though a minor display issue occurred.)*"
                    )
                else:
                    fallback_existing = locals().get('existing') or {}
                    fallback_sheet_data = locals().get('sheet_data') or {}
                    err_embed = build_profile_embed(target, guild_id, fallback_existing, fallback_sheet_data)
                    err_view = ProfileView(target, guild_id, fallback_existing, fallback_sheet_data, interaction=interaction, timeout=60.0)
                    content_msg = (
                        f"<@{target.id}> ⚠️ **Could not process character screenshot**:\n"
                        f"The scanner encountered an unexpected error. You can still enter your stats manually using **✏️ Edit Stats** below!"
                    )
                await interaction.edit_original_response(
                    content=content_msg,
                    embed=err_embed,
                    view=err_view
                )
                await UserEphemeralManager.register(target.id, interaction.channel_id, interaction, err_view)
                return
            finally:
                self._active_scans.discard(target.id)
                if interaction.channel and self.is_stat_check_channel(interaction.channel):
                    self.schedule_sticky_repost(interaction.channel, delay=1.5)

        # Condition 2: No screenshots attached -> Display Profile Card
        target = member or interaction.user
        if member and member.id != interaction.user.id and not is_officer(interaction):
            await interaction.response.send_message(
                "🔒 **Profile Privacy**:\n"
                "You are only permitted to view your own character profile card.\n"
                "Inspecting other guild members' stats and builds is strictly restricted to Guild Officers.",
                ephemeral=True
            )
            return

        await self.display_member_profile(interaction, target)
        if interaction.channel and self.is_stat_check_channel(interaction.channel):
            self.schedule_sticky_repost(interaction.channel, delay=1.5)

    async def display_member_profile(self, interaction: discord.Interaction, target: discord.Member):
        """Builds and displays a member's prestige profile card (ephemeral for privacy)."""
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True, thinking=True)

        guild_id = interaction.guild_id or getattr(config, "GUILD_ID", 1313387745241989181)

        profile = database.get_member_profile(target.id) or {}
        app_mem = database.get_member_by_user_id(target.id) or {}

        # Look up mapped IGN from database mappings
        ign_map = database.get_member_ign_map()
        mapped_info = ign_map.get(str(target.id)) or ign_map.get(target.name.lower()) or {}
        mapped_ign = mapped_info.get("ign") or database.get_setting(f"user_ign_map_{target.id}")

        # Query Google Sheet DB tab, Mapping tab, Lineup Roster divisions, and Supabase member record concurrently
        sheet_members, sheet_mapping, roster_divs, sb_member = await asyncio.gather(
            asyncio.to_thread(sheets_service.get_full_sheet_member_db),
            asyncio.to_thread(sheets_service.get_sheet_mapping_members),
            asyncio.to_thread(sheets_service.get_sheet_roster_divisions),
            asyncio.to_thread(supabase_service.get_active_member_by_discord_id, str(target.id))
        )
        map_entry = sheet_mapping.get(str(target.id)) or {}
        sb_ign = (sb_member.get("ign") if sb_member else "") or ""

        # Authoritative mapping precedence: Supabase Member IGN > Mapped IGN > Sheet Mapping > Onboarding IGN > Profile Cache > Display Name
        ign = sb_ign or mapped_ign or map_entry.get("ign") or app_mem.get("ign") or profile.get("ign") or getattr(target, "display_name", str(target))

        # Reconcile local SQLite if Supabase member state has updated (e.g. via Web Portal self-service)
        if sb_ign and app_mem.get("ign") and sb_ign.lower() != str(app_mem.get("ign")).lower():
            try:
                await asyncio.to_thread(database.sync_member_name_change, target.id, sb_ign, old_ign=app_mem.get("ign"))
            except Exception as sync_err:
                logger.debug(f"SQLite name sync non-fatal: {sync_err}")

        if sb_member and sb_member.get("main_class"):
            sb_class = sb_member["main_class"]
            if sb_class and app_mem.get("current_class") and sb_class.lower() != str(app_mem.get("current_class")).lower():
                try:
                    await asyncio.to_thread(database.update_member_class_by_ign, ign, sb_class)
                except Exception as class_err:
                    logger.debug(f"SQLite class sync non-fatal: {class_err}")

        # Invalidate stale profile cache if member's character/IGN was remapped or renamed, preserving previous IGN
        prev_ign = profile.get("previous_ign") or app_mem.get("previous_ign") or ""
        if profile and profile.get("ign") and profile.get("ign").strip().lower() != ign.strip().lower():
            if not prev_ign:
                prev_ign = profile.get("ign").strip()
            profile = {}

        raw_sheet = sheet_members.get(ign.lower()) or sheet_members.get(sheets_service.normalize_ign_string(ign)) or {}
        sheet_data = dict(raw_sheet) if isinstance(raw_sheet, dict) else {}

        if roster_divs and isinstance(roster_divs, dict) and roster_divs.get("success"):
            divs = roster_divs.get("divisions", {})
            elite_set = {str(x).lower().strip() for x in divs.get("Elite", [])}
            sub_set = {str(x).lower().strip() for x in divs.get("Sub", [])}
            ign_clean = ign.strip().lower()
            norm_clean = sheets_service.normalize_ign_string(ign)
            if ign_clean in elite_set or norm_clean in elite_set:
                sheet_data["division"] = "Elite Division"
            elif ign_clean in sub_set or norm_clean in sub_set:
                sheet_data["division"] = "Sub Division"

        if not map_entry:
            map_entry = sheet_mapping.get(ign.lower()) or sheet_mapping.get(sheets_service.normalize_ign_string(ign)) or {}

        # Class precedence: Authoritative Roster DB tab (Col A -> Col B) > Attendance Mapping Tab > Profile DB > Applications > Adventurer
        game_class = (
            sanitize_class_name(sheet_data.get("class")) or
            sanitize_class_name(map_entry.get("class")) or
            sanitize_class_name(profile.get("game_class")) or
            sanitize_class_name(profile.get("class")) or
            sanitize_class_name(app_mem.get("current_class")) or
            "Adventurer"
        )

        # Opportunistic cache-healing if profile exists but class is unset, outdated N/A, or differs from sheet
        if profile and sanitize_class_name(game_class):
            cur_cls = sanitize_class_name(profile.get("game_class"))
            if not cur_cls or cur_cls != game_class:
                profile["game_class"] = game_class
                profile["class"] = game_class
                try:
                    raw_dict = {}
                    if profile.get("raw_data_json"):
                        try:
                            raw_dict = json.loads(profile["raw_data_json"])
                        except Exception:
                            pass
                    raw_dict["class"] = game_class
                    database.execute_query(
                        "UPDATE member_profiles SET game_class = ?, raw_data_json = ? WHERE user_id = ?",
                        (game_class, json.dumps(raw_dict), target.id)
                    )
                except Exception:
                    pass
        title = sheet_data.get("title") or app_mem.get("title") or profile.get("title") or "Ragnarok Member"
        # Gear rating precedence: Sheet DB (Authoritative Master) > Profile DB
        gear_rating = sheet_data.get("gear_rating") or sheet_data.get("gear") or profile.get("gear_rating") or profile.get("gear")
        build = sheet_data.get("build")
        role = profile.get("role") or sheet_data.get("role")

        # Stats precedence: Sheet DB (Authoritative Master) > Profile DB
        hp = sheet_data.get("hp") or profile.get("hp", 0)
        base_atk = sheet_data.get("base_atk") or profile.get("base_atk", 0)
        base_matk = sheet_data.get("base_matk") or profile.get("base_matk", 0)
        p_def = sheet_data.get("p_def") or profile.get("p_def", 0)
        m_def = sheet_data.get("m_def") or profile.get("m_def", 0)
        pdmg_b = sheet_data.get("pdmg_bonus") or profile.get("pdmg_bonus", 0.0)
        mdmg_b = sheet_data.get("mdmg_bonus") or profile.get("mdmg_bonus", 0.0)
        patk_p = sheet_data.get("patk_percent") or profile.get("patk_percent", 0.0)
        matk_p = sheet_data.get("matk_percent") or profile.get("matk_percent", 0.0)
        dmg_bonus = sheet_data.get("dmg_bonus") or profile.get("dmg_bonus", 0.0)
        atk_pct = sheet_data.get("atk_matk_percent") or profile.get("atk_matk_percent", 0.0)

        # Opportunistic auto-healing fallback:
        # If member has valid combat stats in SQLite (e.g. from Discord scan/modal)
        # but Google Sheet DB tab row is empty/blank (e.g. member added to sheet later),
        # auto-sync stats and role to Google Sheet in the background.
        has_sql_stats = bool(profile and profile.get("hp") and int(profile.get("hp") or 0) > 0)
        has_sheet_stats = bool(sheet_data and sheet_data.get("hp") and str(sheet_data.get("hp")).strip() not in ("", "0", "0.00%"))
        if has_sql_stats and not has_sheet_stats and ign:
            logger.info(f"🔄 Auto-healing missing Google Sheet stats for '{ign}' from SQLite profile...")
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(
                    asyncio.to_thread(sheets_service.update_sheet_member_stats, ign, profile)
                )
                if profile.get("role"):
                    loop.create_task(
                        asyncio.to_thread(sheets_service.update_sheet_member_role, ign, profile["role"])
                    )
            except RuntimeError:
                pass


        is_pure_magic = ai_vision.is_magic_class(game_class)
        is_hybrid_archetype = not is_pure_magic and ai_vision.is_hybrid_class(game_class)
        if is_pure_magic:
            base_atk = 0
            pdmg_b = 0.0
            patk_p = 0.0
        elif not is_hybrid_archetype:
            base_matk = 0
            mdmg_b = 0.0
            matk_p = 0.0

        merged_profile = {
            "ign": ign,
            "class": game_class,
            "hp": hp,
            "base_atk": base_atk,
            "base_matk": base_matk,
            "p_def": p_def,
            "m_def": m_def,
            "pdmg_bonus": pdmg_b,
            "mdmg_bonus": mdmg_b,
            "patk_percent": patk_p,
            "matk_percent": matk_p,
            "dmg_bonus": dmg_bonus,
            "atk_matk_percent": atk_pct,
            "title": title,
            "previous_ign": prev_ign,
            "gear_rating": gear_rating,
            "gear": gear_rating,
            "build": build,
            "role": role,
            "division": sheet_data.get("division") or profile.get("division") or "",
            "enhancement_weapon": profile.get("enhancement_weapon") or sheet_data.get("enhancement_weapon") or "",
            "enhancement_accessories": profile.get("enhancement_accessories") or sheet_data.get("enhancement_accessories") or "",
            "enhancement_armor": profile.get("enhancement_armor") or sheet_data.get("enhancement_armor") or ""
        }

        # Cache to local database if profile was empty or if sheet provided fresh stats
        if (not profile or profile.get("gear_rating") != gear_rating) and (hp or base_atk or base_matk or p_def or gear_rating):
            database.save_member_profile(target.id, guild_id, merged_profile)

        embed = build_profile_embed(target, guild_id, merged_profile, sheet_data)
        view = ProfileView(target, guild_id, merged_profile, sheet_data, interaction=interaction, timeout=60.0)
        if interaction.response.is_done():
            try:
                await interaction.edit_original_response(content="", embed=embed, view=view)
            except (discord.NotFound, discord.HTTPException):
                try:
                    await interaction.followup.send(embed=embed, view=view, ephemeral=True)
                except Exception as fe:
                    logger.debug(f"Could not send profile card via followup: {fe}")
        else:
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

        await UserEphemeralManager.register(target.id, getattr(interaction, "channel_id", 0), interaction, view)

    async def top_command(
        self,
        interaction: discord.Interaction,
        category: Optional[str] = None
    ):
        if not await enforce_bot_channel(interaction):
            return

        guild_id = interaction.guild_id

        # If no category was passed, prompt user with interactive category picker
        if not category:
            embed = discord.Embed(
                title="🏆 LUNARIS Guild Combat Leaderboards",
                description=(
                    "Select which combat leaderboard you would like to view:\n\n"
                    "• ⚔️ **Physical Attack (P.ATK)**: Top Snipers, Lord Knights, Whitesmiths, SinX\n"
                    "• 🔮 **Magic Attack (M.ATK)**: Top High Wizards, Professors, Priests\n"
                    "• 🌟 **Combat Gear Rating**: Highest overall gear scores\n"
                    "• ❤️ **Tankiest (Max HP)**: Highest survivability frontline\n"
                    "• 💥 **P.DMG Bonus %**: Top physical damage amplification\n"
                    "• ✨ **M.DMG Bonus %**: Top magic damage amplification\n"
                    "• 🛡️ **Total Defense**: Combined physical & magic defense\n\n"
                    "*Click a button below to view rankings:*"
                ),
                color=discord.Color.from_rgb(245, 158, 11)
            )
            embed.set_footer(text="LUNARIS Guild Rankings • Update via /profile")
            view = TopLeaderboardView(guild_id=guild_id, current_category=None)
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
            return

        cat_val = category
        embed = await asyncio.to_thread(build_leaderboard_embed, guild_id, cat_val)
        view = TopLeaderboardView(guild_id=guild_id, current_category=cat_val)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    async def scanner_metrics_command(self, interaction: discord.Interaction):
        if not is_officer(interaction):
            await interaction.response.send_message("❌ **Access Denied**: Only Guild Officers can view scanner metrics.", ephemeral=True)
            return

        metrics = database.get_scanner_metrics()
        embed = discord.Embed(
            title="📊 Character Scanner Operational Metrics",
            description="Operational health and quota protection metrics for character screenshot extraction.",
            color=discord.Color.from_rgb(6, 182, 212)
        )
        embed.add_field(
            name="📅 Today's Activity",
            value=(
                f"• **Scans Completed**: `{metrics['today_scans']:,}` / 3,000 max\n"
                f"• **Est. Tokens Used**: `{metrics['today_tokens']:,}` tokens\n"
                f"• **Duplicate Scans Blocked**: `{metrics['today_dupes_blocked']:,}` (Quota Saved)"
            ),
            inline=False
        )
        embed.add_field(
            name="📈 All-Time Activity",
            value=(
                f"• **Total Scans Completed**: `{metrics['total_scans']:,}`\n"
                f"• **Estimated tokens**: `{metrics['total_tokens']:,}`\n"
                f"• **Total Duplicates Blocked**: `{metrics['total_dupes_blocked']:,}`"
            ),
            inline=False
        )
        embed.set_footer(text="LUNARIS • Scanner Protection Active")
        view = ScannerMetricsView()
        view.interaction = interaction
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        await UserEphemeralManager.register(interaction.user.id, interaction.channel_id, interaction, view)


async def setup(bot: commands.Bot):
    await bot.add_cog(ProfileCog(bot))


