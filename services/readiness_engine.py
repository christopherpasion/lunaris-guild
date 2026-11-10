"""
Guild Readiness & Stat Audit Evaluation Engine.
Provides cached, high-speed guild member stat evaluations against GvG standards.
"""

import os
import sys
import re
import json
import time
import logging
import threading
from collections import Counter

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from services.sheets_engine.formatting import clean_pilot_name
from google.oauth2.service_account import Credentials
import gspread

logger = logging.getLogger("ReadinessEngine")

CACHE_FILE = os.path.join(PROJECT_ROOT, "data", "readiness_cache.json")
CACHE_TTL_SECONDS = 300  # 5 minutes
_CACHE_WRITE_LOCK = threading.Lock()

ALIASES = {
    '天使kid': 'kid', 'ssssssssssssss': 'sssss', 'sssssssssssss': 'sssss',
    'arte爱': 'arte', '爱jia': 'jia', 'jei': 'ljei', 'wtfudgetv': 'wtfudge?!',
    'cunnilingus爱': 'cunnilingus', '[ssr]-ez2get': 'ez2get', 'snowwhite': 'snowhite',
    'faarroouuuqkk': 'faarrooouuuqkk', 'shi-hurasaki': 'shi-murasaki', '神emiya': 'emiya',
    'grood神様': 'grood', '上帝joshii': 'joshii', '海kavz': 'kavz', 'chelsea紫色': 'chelsea',
    'naofumiii': 'naofumi', 'yuckfou': 'sykoジ', 'dongkiee': '6th',
    'halimawumeut': 'wtfudge?!', 'oha': 'nyxen', 'gord': 'wizmeralda',
    'doujin': 'doujin-', 'mozarx': 'mozarx!', 'k u r a p i k a': 'kurapika',
    'magzy progresz': 'magzy', 'edcheel': 'edchelito',
    'wtfudge': 'wtfudge?!', 'hard2get': '[ssr]hard2get',
}

# Role thresholds (October 2026 Guidelines)
STANDARDS = {
    "DPS": {
        "min_hp": 95000,
        "min_atk_or_matk": 3800,
        "min_def": 600,
        "min_mdef": 400,
        "min_weapon_enh": 70,
        "min_armor_enh": 60,
        "min_acc_enh": 70,
    },
    "PRIEST": {
        "min_hp": 135000,
        "min_matk": 2500,
        "min_def": 800,
        "min_mdef": 500,
        "min_weapon_enh": 70,
        "min_armor_enh": 60,
        "min_acc_enh": 70,
    },
    "TANK": {
        "min_hp": 140000,
        "min_def": 950,
        "min_mdef": 550,
        "min_weapon_enh": 70,
        "min_armor_enh": 60,
        "min_acc_enh": 70,
    },
    "UTILITY": {
        "min_hp": 100000,
        "min_def": 750,
        "min_mdef": 500,
        "min_weapon_enh": 70,
        "min_armor_enh": 60,
        "min_acc_enh": 70,
    }
}

DEFAULT_DPS_BENCHMARKS = {
    "demi_human_dmg": 25.0,
    "medium_dmg": 15.0,
    "dmg_bonus": 50.0,
    "atk_matk_percent": 25.0,
    "reduction_druid": 5.0,
    "reduction_merchant": 5.0,
    "reduction_mage": 5.0,
    "pdmg_reduction": 10.0,
    "mdmg_reduction": 10.0,
    "medium_reduction": 5.0,
    "demi_human_reduction": 5.0,
}

def parse_num(val):
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.upper() in ('N/A', '-', 'NONE', 'NULL', 'UNKNOWN', '0'):
        return None
    m = re.search(r'[\d,]+(?:\.\d+)?', s)
    if m:
        try:
            v = float(m.group(0).replace(',', ''))
            return None if v == 0.0 else v
        except ValueError:
            return None
    return None


def is_explicit_zero_stat(val) -> bool:
    """Returns True if a source cell explicitly encodes numeric zero (e.g. '0', '0.0', 0)."""
    if val is None or isinstance(val, bool):
        return False
    if isinstance(val, (int, float)):
        return float(val) == 0.0
    s = str(val).strip().rstrip('%').strip()
    if not s:
        return False
    try:
        return float(s.replace(',', '')) == 0.0
    except ValueError:
        return False


def resolve_stat_with_zero_precedence(sheet_raw, ocr_raw):
    """
    Resolves a numeric base stat where the Google Sheet DB tab is authoritative:
    - If the sheet has a positive number, return (value, 'sheet').
    - If the sheet explicitly has '0', return (0.0, 'sheet_zero') without falling back to stale OCR (B06-F17).
    - Otherwise fall back to OCR if positive, or 0.0 if OCR explicitly had zero, else None.
    """
    s_val = parse_num(sheet_raw)
    if s_val is not None:
        return s_val, "sheet"
    if is_explicit_zero_stat(sheet_raw):
        return 0.0, "sheet_zero"
    o_val = parse_num(ocr_raw)
    if o_val is not None:
        return o_val, "ocr"
    return None, "missing"

def parse_pct(val):
    """Parse percentage or float string into float value, preserving 0.0."""
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.upper() in ('N/A', '-', 'NONE', 'NULL', 'UNKNOWN'):
        return None
    m = re.search(r'[\d,]+(?:\.\d+)?', s)
    if m:
        try:
            return float(m.group(0).replace(',', ''))
        except ValueError:
            return None
    return None

def load_guidelines_benchmarks(sh=None):
    """
    Dynamically loads DPS benchmark thresholds from Guidelines!T13:AD14.
    Scans the header row (13) and reads target values from the DPS row (14).
    Returns a dict with targets. If sheet read fails, returns standard defaults.
    """
    benchmarks = dict(DEFAULT_DPS_BENCHMARKS)
    if not sh:
        return benchmarks

    try:
        ws = sh.worksheet("Guidelines")
        rows = ws.get("AA2:AP3")
        if not rows or len(rows) < 2 or not any(rows[0]):
            rows = ws.get("T13:AD14")
        if not rows or len(rows) < 2:
            return benchmarks

        headers = [str(h).strip().upper() for h in rows[0]]
        targets = rows[1]

        mapping = {
            "DEMI HUMAN DMG %": "demi_human_dmg",
            "MEDIUM DMG %": "medium_dmg",
            "P.DMG%/MDMG BONUS%": "dmg_bonus",
            "ATK%/MATK%": "atk_matk_percent",
            "DMG RED DRUID %": "reduction_druid",
            "DAMAGE REDUCTION TO DRUID": "reduction_druid",
            "DMG RED MERCH %": "reduction_merchant",
            "DAMAGE REDUCTION TO MERCHANT": "reduction_merchant",
            "DMG RED MAGE %": "reduction_mage",
            "DAMAGE REDUCTION TO MAGE": "reduction_mage",
            "PDMG RED %": "pdmg_reduction",
            "MDMG RED %": "mdmg_reduction",
            "MEDIUM RED %": "medium_reduction",
            "D.HUMAN RED %": "demi_human_reduction",
        }

        for idx, header in enumerate(headers):
            if idx < len(targets):
                target_val = parse_pct(targets[idx])
                for k, target_key in mapping.items():
                    if k in header:
                        if target_val is not None:
                            benchmarks[target_key] = target_val
                        break
        return benchmarks
    except Exception as e:
        logger.warning(f"Could not load dynamic benchmarks from Guidelines: {e}")
        return benchmarks

def parse_enh_levels(val):
    """
    Extract individual enhancement levels as a list of ints.
    Strips '+X' refinement badges first and preserves low enhancement values (1..150)
    so low armor/weapon pieces (e.g. 10 in '60 / 10 / 60') are never silently dropped (B06-F16).
    """
    if not val or str(val).strip() in ('', 'N/A', 'null', 'None', '-'):
        return []
    cleaned = re.sub(r'\+\s*\d+', ' ', str(val))
    nums = re.findall(r'\b\d+\b', cleaned)
    return [int(n) for n in nums if 1 <= int(n) <= 150]

def parse_named_armor_enh(val):
    """
    Parse armor enhancement into individual pieces if named:
    e.g. 'Armor: 55, Cape: 50, Shoes: 52' or '55 / 50 / 52' or '50, 50, 50'
    Returns dict: {'clothes': int or None, 'cape': int or None, 'shoes': int or None, 'raw': str}
    """
    res = {'clothes': None, 'cape': None, 'shoes': None, 'all_levels': [], 'is_named': False}
    if not val:
        return res
    s = str(val).strip()
    res['raw'] = s
    
    # Check if named format
    m_armor = re.search(r'(?:clothes|armor|body)[:\s]+(\d+)', s, re.I)
    m_cape = re.search(r'(?:cape|garment|cloak)[:\s]+(\d+)', s, re.I)
    m_shoes = re.search(r'(?:shoes|boots|foot)[:\s]+(\d+)', s, re.I)
    
    has_named = bool(m_armor or m_cape or m_shoes)
    if has_named:
        res['is_named'] = True
        if m_armor:
            res['clothes'] = int(m_armor.group(1))
        if m_cape:
            res['cape'] = int(m_cape.group(1))
        if m_shoes:
            res['shoes'] = int(m_shoes.group(1))
        res['all_levels'] = [v for v in (res['clothes'], res['cape'], res['shoes']) if v is not None]
        return res
    
    levels = parse_enh_levels(s)
    res['all_levels'] = levels
    
    # Positional format: clothes, cape, shoes (preserving slot indices without shifting)
    if len(levels) >= 1:
        res['clothes'] = levels[0]
    if len(levels) >= 2:
        res['cape'] = levels[1]
    if len(levels) >= 3:
        res['shoes'] = levels[2]
        
    return res

def resolve_role(cls, mode, db_role, atk_val=None, matk_val=None):
    cls_u = (cls or "").upper()
    mode_u = (mode or "").upper()
    role_u = (db_role or "").upper()
    
    # 1. Priests are always evaluated on PRIEST benchmarks
    if "PRIEST" in cls_u:
        return "PRIEST"
        
    # 2. Paladins are always front-line TANKS in WoE
    if "PALADIN" in cls_u:
        return "TANK"
        
    # 3. Explicit role overrides from DB sheet or Discord submission
    if mode_u == "TANK" or role_u == "TANK":
        return "TANK"
    if "UTIL" in mode_u or "UTIL" in role_u:
        return "UTILITY"
    if mode_u == "DPS" or role_u == "DPS":
        return "DPS"
        
    # 4. Class-based role resolution
    if "KNIGHT" in cls_u:
        # Lord Knight: If high attack (>= 2800 DPS threshold), evaluate as DPS; otherwise TANK
        max_atk = max(atk_val or 0, matk_val or 0)
        if max_atk >= 2800:
            return "DPS"
        return "TANK"
    elif any(c in cls_u for c in ["SNIPER", "ASSASSIN", "REBEL", "CHAMPION", "WIZARD", "MAGE"]):
        return "DPS"
    elif any(c in cls_u for c in ["DRUID", "SAGE", "PROFESSOR", "BARD", "DANCER", "WHITESMITH"]):
        return "DPS"
    return "DPS"

def fetch_raw_data():
    """Fetch live data from Google Sheets and local Discord submission caches."""
    from services.sheets_engine.client import get_gspread_client
    gc = get_gspread_client()
    if gc is None:
        # Fallback only if Credentials/gspread were patched directly in isolated unit tests
        creds = Credentials.from_service_account_file(
            config.GOOGLE_CREDS_FILE,
            scopes=["https://www.googleapis.com/auth/spreadsheets"]
        )
        gc = gspread.authorize(creds)
    if gc is None:
        raise RuntimeError("Google Sheets client is unavailable; verify GOOGLE_CREDENTIALS_JSON or GOOGLE_CREDS_FILE.")
    sh = gc.open_by_key(config.MASTER_ROSTER_SHEET_ID)
    
    # 1. Load DB tab
    db_ws = sh.worksheet("DB")
    db_data = db_ws.get_all_values()
    db_headers = db_data[0]
    db_rows = []
    for r in db_data[1:]:
        if r and r[0].strip():
            db_rows.append({db_headers[i]: r[i] if i < len(r) else "" for i in range(len(db_headers))})
            
    # 2. Load LINEUP tab (Lineup & Divisions)
    try:
        gl_ws = sh.worksheet("LINEUP")
    except Exception:
        gl_ws = sh.worksheet("GL")
    gl_data = gl_ws.get_all_values()
    
    gl_map = {}  # cleaned_pilot -> {"party": ..., "division": ...}
    # Elite slots
    # Block 1 (TOP): rows 6 to 10 (indices 5 to 10) -> Header row 4, subheader row 5
    # Block 2 (MID): rows 14 to 18 (indices 13 to 18) -> Header row 12, subheader row 13
    # Block 3 (BOT): rows 22 to 26 (indices 21 to 26) -> Header row 20, subheader row 21
    elite_blocks = [
        (5, 10, 3, 4),
        (13, 18, 11, 12),
        (21, 26, 19, 20)
    ]
    for r_start, r_end, h_idx, sub_idx in elite_blocks:
        for c_idx in [1, 3, 5, 7]:
            base_party = gl_data[h_idx][c_idx].strip() if h_idx < len(gl_data) and c_idx < len(gl_data[h_idx]) else "Party"
            sub_party = gl_data[sub_idx][c_idx].strip() if sub_idx < len(gl_data) and c_idx < len(gl_data[sub_idx]) else ""
            party_name = f"ELITE {base_party} ({sub_party})".strip() if sub_party else f"ELITE {base_party}"
            for r in range(r_start, r_end):
                if r < len(gl_data) and c_idx < len(gl_data[r]):
                    raw_val = gl_data[r][c_idx].strip()
                    val = clean_pilot_name(raw_val).strip()
                    if val and val != '-':
                        gl_map[val.lower()] = {"party": party_name, "division": "Elite"}
                        
    # Sub slots
    # Block 1 (TOP): rows 6 to 10 (indices 5 to 10) -> Header row 4, subheader row 5
    # Block 2 (MID): rows 13 to 17 (indices 12 to 17) -> Header row 4, subheader row 12
    # Block 3 (BOT): rows 20 to 24 (indices 19 to 24) -> Header row 4, subheader row 19
    sub_blocks = [
        (5, 10, 3, 4),
        (12, 17, 3, 11),
        (19, 24, 3, 18)
    ]
    for r_start, r_end, main_h_idx, sub_idx in sub_blocks:
        for c_idx in [12, 14, 16, 18, 20, 22]:
            team_name = ""
            for c in range(c_idx, -1, -1):
                if c < len(gl_data[main_h_idx]) and gl_data[main_h_idx][c].strip():
                    team_name = gl_data[main_h_idx][c].strip()
                    break
            sub_title = gl_data[sub_idx][c_idx].strip() if sub_idx < len(gl_data) and c_idx < len(gl_data[sub_idx]) else ""
            party_name = f"SUB {team_name} - {sub_title}".strip(" -")
            for r in range(r_start, r_end):
                if r < len(gl_data) and c_idx < len(gl_data[r]):
                    raw_val = gl_data[r][c_idx].strip()
                    val = clean_pilot_name(raw_val).strip()
                    if val and val != '-':
                        gl_map[val.lower()] = {"party": party_name, "division": "Sub"}

    # 3. Load Discord OCR submission cache & harvested threads (optional degraded sources — B06-F19)
    subs_dir = os.path.join(PROJECT_ROOT, "submissions")
    cache_path = os.path.join(subs_dir, "ocr_audit_cache.json")
    threads_path = os.path.join(subs_dir, "harvested_threads.json")
    
    ocr_cache = {}
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                loaded_cache = json.load(f)
            if isinstance(loaded_cache, dict):
                ocr_cache = loaded_cache
        except Exception as e_cache:
            logger.warning(f"Failed to load optional OCR audit cache {cache_path}: {e_cache}")

    threads = []
    if os.path.exists(threads_path):
        try:
            with open(threads_path, "r", encoding="utf-8") as f:
                loaded_threads = json.load(f)
            if isinstance(loaded_threads, list):
                threads = [t for t in loaded_threads if isinstance(t, dict) and "thread_id" in t]
        except Exception as e_threads:
            logger.warning(f"Failed to load optional harvested threads {threads_path}: {e_threads}")

    thread_map = {str(t["thread_id"]): t for t in threads}
            
    # 4. Load dynamic benchmarks from Guidelines tab
    dps_benchmarks = load_guidelines_benchmarks(sh)

    return db_rows, gl_map, ocr_cache, thread_map, threads, dps_benchmarks

def evaluate_guild_readiness(force_refresh=False):
    """
    Evaluates all members in the guild roster.
    Uses cached result if within CACHE_TTL_SECONDS.
    """
    if not force_refresh and os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and time.time() - data.get("timestamp", 0) < CACHE_TTL_SECONDS and "payload" in data:
                return data["payload"]
        except Exception as e:
            logger.warning(f"Failed to read readiness cache: {e}")

    logger.info("Computing fresh guild readiness evaluation...")
    db_rows, gl_map, ocr_cache, thread_map, threads, dps_benchmarks = fetch_raw_data()
    
    # Build fast lookup for threads by cleaned IGN
    thread_by_ign = {}
    for t in threads:
        ign = clean_pilot_name(t.get("ign", "")).lower()
        if ign:
            thread_by_ign[ign] = t
            
    members = []
    all_deficiencies = []
    
    for r in db_rows:
        raw_ign = r.get("IGN", "").strip()
        c_ign = clean_pilot_name(raw_ign)
        low_ign = c_ign.lower()
        key = ALIASES.get(low_ign, low_ign)
        
        cls = r.get("CLASS", "Unknown")
        role = r.get("ROLE", "")
        pilot = r.get("PILOT", "") or c_ign
        gear_rating = parse_num(r.get("GEAR RATING"))
        
        # Division & Party from GL tab
        gl_info = gl_map.get(key) or gl_map.get(low_ign) or {}
        division = gl_info.get("division", "Bench")
        party = gl_info.get("party", "Unassigned")
        
        # Match Discord Submission
        th = thread_by_ign.get(key) or thread_by_ign.get(low_ign)
        tid = str(th["thread_id"]) if th else None
        ocr = ocr_cache.get(tid) if tid else None
        
        images_count = len(th.get("downloaded_files", [])) if th else 0
        mode = th.get("mode", "").upper() if th else ""
        thread_name = th.get("thread_name", "") if th else ""
        
        # Stat Resolution: Authoritative Google Sheet DB tab first; fallback to OCR cache only if sheet cell is blank (B06-F17)
        ocr_stats = ocr.get("extracted_stats", {}) if ocr else {}
        
        hp_val, _ = resolve_stat_with_zero_precedence(r.get("HP"), ocr_stats.get("hp"))
        atk_val, _ = resolve_stat_with_zero_precedence(r.get("BASE ATK"), ocr_stats.get("atk"))
        matk_val, _ = resolve_stat_with_zero_precedence(r.get("BASE MATK"), ocr_stats.get("matk"))
        def_val, _ = resolve_stat_with_zero_precedence(r.get("DEF"), ocr_stats.get("def"))
        mdef_val, _ = resolve_stat_with_zero_precedence(r.get("MDEF"), ocr_stats.get("mdef"))
        
        role_cat = resolve_role(cls, mode, role, atk_val, matk_val)
        reqs = STANDARDS.get(role_cat, STANDARDS["DPS"])
        
        # Enhancements (Authoritative Google Sheet DB tab first)
        w_enh_raw = r.get("Enhancement Weapon") or ocr_stats.get("weapon_enhance") or r.get("")
        w_enh_levels = parse_enh_levels(w_enh_raw)
        w_enh = max(w_enh_levels) if w_enh_levels else None
        
        arm_enh_raw = r.get("Enhancement Armor") or ocr_stats.get("armor_enhance")
        arm_data = parse_named_armor_enh(arm_enh_raw)
        
        acc_enh_raw = r.get("Enhancement Accessories") or ocr_stats.get("acc_enhance")
        acc_enh_levels = parse_enh_levels(acc_enh_raw)
        
        # Attack Stat Resolution: Magic vs Physical
        is_magic = ("WIZARD" in cls.upper() or "PRIEST" in cls.upper() or "SAGE" in cls.upper() or "PROFESSOR" in cls.upper()) or (matk_val and matk_val > (atk_val or 0))
        is_hybrid = ("ASSASSIN" in cls.upper() or "KNIGHT" in cls.upper() or "PALADIN" in cls.upper()) or bool(atk_val and matk_val and min(atk_val, matk_val) > 1000 and abs(atk_val - matk_val) < 2000)
        main_atk_val = matk_val if is_magic else (atk_val if atk_val is not None else matk_val)
        main_atk_label = "MATK" if is_magic else "ATK"
        target_atk_val = reqs.get("min_atk_or_matk", reqs.get("min_matk"))

        # Secondary Combat Stats (PvP Modifiers & Reductions - Google Sheet DB tab first)
        dh_dmg = parse_pct(r.get("DEMI HUMAN DMG %"))
        if dh_dmg is None:
            dh_dmg = parse_pct(ocr_stats.get("demi_human_dmg"))

        med_dmg = parse_pct(r.get("MEDIUM DMG %"))
        if med_dmg is None:
            med_dmg = parse_pct(ocr_stats.get("medium_dmg"))

        pdmg_b = parse_pct(r.get("PDMG BONUS"))
        if pdmg_b is None:
            pdmg_b = parse_pct(ocr_stats.get("pdmg_bonus"))

        mdmg_b = parse_pct(r.get("MDMG BONUS"))
        if mdmg_b is None:
            mdmg_b = parse_pct(ocr_stats.get("mdmg_bonus"))

        patk_p = parse_pct(r.get("PATK %"))
        if patk_p is None:
            patk_p = parse_pct(ocr_stats.get("atk_percent") or ocr_stats.get("patk_percent"))

        matk_p = parse_pct(r.get("MATK%")) or parse_pct(r.get("MATK %"))
        if matk_p is None:
            matk_p = parse_pct(ocr_stats.get("matk_percent"))

        red_druid_sheet = parse_pct(r.get("DMG RED DRUID %") or r.get("Damage reduction to Druid") or r.get("DRUID REDUCTION"))
        if red_druid_sheet is not None:
            red_druid = red_druid_sheet
            red_druid_from_sheet = True
        else:
            ocr_druid = parse_pct(ocr_stats.get("reduction_druid"))
            # OCR defaults unseen crop fields to 0.0; treat OCR 0.0 as unobserved unless non-zero
            red_druid = ocr_druid if (ocr_druid is not None and ocr_druid > 0.0) else None
            red_druid_from_sheet = False

        red_merch = parse_pct(r.get("DMG RED MERCH %") or r.get("Damage reduction to Merchant") or r.get("MERCHANT REDUCTION"))
        if red_merch is None:
            red_merch = parse_pct(ocr_stats.get("reduction_merchant"))

        red_mage_sheet = parse_pct(r.get("DMG RED MAGE %") or r.get("Damage Reduction to Mage") or r.get("MAGE REDUCTION"))
        if red_mage_sheet is not None:
            red_mage = red_mage_sheet
            red_mage_from_sheet = True
        else:
            ocr_mage = parse_pct(ocr_stats.get("reduction_mage"))
            red_mage = ocr_mage if (ocr_mage is not None and ocr_mage > 0.0) else None
            red_mage_from_sheet = False

        pdmg_red = parse_pct(r.get("PDMG RED %") or r.get("PDMG REDUCTION"))
        if pdmg_red is None:
            pdmg_red = parse_pct(ocr_stats.get("pdmg_reduction"))

        mdmg_red = parse_pct(r.get("MDMG RED %") or r.get("MDMG REDUCTION"))
        if mdmg_red is None:
            mdmg_red = parse_pct(ocr_stats.get("mdmg_reduction"))

        med_red = parse_pct(r.get("MEDIUM RED %") or r.get("MEDIUM REDUCTION %"))
        if med_red is None:
            med_red = parse_pct(ocr_stats.get("medium_reduction"))

        dh_red = parse_pct(r.get("D.HUMAN RED %") or r.get("DEMI HUMAN REDUCTION %"))
        if dh_red is None:
            dh_red = parse_pct(ocr_stats.get("demi_human_reduction"))

        # Adaptive damage bonus and atk percent based on class
        if is_magic:
            active_dmg_bonus = mdmg_b if mdmg_b is not None else pdmg_b
            active_dmg_label = "MDMG Bonus"
            active_atk_pct = matk_p if matk_p is not None else patk_p
            active_atk_pct_label = "MATK%"
        elif is_hybrid:
            active_dmg_bonus = max(pdmg_b or 0.0, mdmg_b or 0.0) if (pdmg_b is not None or mdmg_b is not None) else None
            active_dmg_label = "PDMG/MDMG Bonus"
            active_atk_pct = max(patk_p or 0.0, matk_p or 0.0) if (patk_p is not None or matk_p is not None) else None
            active_atk_pct_label = "ATK%/MATK%"
        else:
            active_dmg_bonus = pdmg_b if pdmg_b is not None else mdmg_b
            active_dmg_label = "PDMG Bonus"
            active_atk_pct = patk_p if patk_p is not None else matk_p
            active_atk_pct_label = "ATK%"

        # Evaluation Logic
        failures = []
        missing_items = []
        
        # Base stats check
        if hp_val is None:
            missing_items.append("HP")
        elif hp_val < reqs["min_hp"]:
            diff = int(hp_val - reqs["min_hp"])
            failures.append(f"HP {int(hp_val):,} < {reqs['min_hp']:,} ({diff:,})")
            all_deficiencies.append(f"HP < {reqs['min_hp']:,}")
            
        if role_cat == "DPS":
            max_atk = max(atk_val or 0, matk_val or 0)
            if atk_val is None and matk_val is None:
                missing_items.append("ATK/MATK")
            elif max_atk < reqs["min_atk_or_matk"]:
                diff = int(max_atk - reqs["min_atk_or_matk"])
                failures.append(f"{main_atk_label} {int(max_atk):,} < {reqs['min_atk_or_matk']:,} ({diff:,})")
                all_deficiencies.append(f"{main_atk_label} < {reqs['min_atk_or_matk']:,}")

            # Secondary combat benchmark checks for DPS
            min_dh_dmg = dps_benchmarks.get("demi_human_dmg", 25.0)
            if dh_dmg is not None and dh_dmg < min_dh_dmg:
                diff = dh_dmg - min_dh_dmg
                failures.append(f"Demi-Human DMG {dh_dmg:.1f}% < {min_dh_dmg:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"Demi-Human DMG < {min_dh_dmg:.0f}%")

            min_med_dmg = dps_benchmarks.get("medium_dmg", 15.0)
            if med_dmg is not None and med_dmg < min_med_dmg:
                diff = med_dmg - min_med_dmg
                failures.append(f"Medium DMG {med_dmg:.1f}% < {min_med_dmg:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"Medium DMG < {min_med_dmg:.0f}%")

            min_dmg_b = dps_benchmarks.get("dmg_bonus", 50.0)
            if active_dmg_bonus is not None and active_dmg_bonus < min_dmg_b:
                diff = active_dmg_bonus - min_dmg_b
                failures.append(f"{active_dmg_label} {active_dmg_bonus:.1f}% < {min_dmg_b:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"{active_dmg_label} < {min_dmg_b:.0f}%")

            min_atk_pct = dps_benchmarks.get("atk_matk_percent", 25.0)
            if active_atk_pct is not None and active_atk_pct < min_atk_pct:
                diff = active_atk_pct - min_atk_pct
                failures.append(f"{active_atk_pct_label} {active_atk_pct:.1f}% < {min_atk_pct:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"{active_atk_pct_label} < {min_atk_pct:.0f}%")

            min_pdmg_red = dps_benchmarks.get("pdmg_reduction", 10.0)
            if pdmg_red is not None and pdmg_red < min_pdmg_red:
                diff = pdmg_red - min_pdmg_red
                failures.append(f"PDMG Red {pdmg_red:.1f}% < {min_pdmg_red:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"PDMG Red < {min_pdmg_red:.0f}%")

            min_mdmg_red = dps_benchmarks.get("mdmg_reduction", 10.0)
            if mdmg_red is not None and mdmg_red < min_mdmg_red:
                diff = mdmg_red - min_mdmg_red
                failures.append(f"MDMG Red {mdmg_red:.1f}% < {min_mdmg_red:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"MDMG Red < {min_mdmg_red:.0f}%")

            min_med_red = dps_benchmarks.get("medium_reduction", 5.0)
            if med_red is not None and med_red < min_med_red:
                diff = med_red - min_med_red
                failures.append(f"Medium Red {med_red:.1f}% < {min_med_red:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"Medium Red < {min_med_red:.0f}%")

            min_dh_red = dps_benchmarks.get("demi_human_reduction", 5.0)
            if dh_red is not None and dh_red < min_dh_red:
                diff = dh_red - min_dh_red
                failures.append(f"D.Human Red {dh_red:.1f}% < {min_dh_red:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"D.Human Red < {min_dh_red:.0f}%")

            min_red_merch = dps_benchmarks.get("reduction_merchant", 5.0)
            if red_merch is not None and red_merch < min_red_merch:
                diff = red_merch - min_red_merch
                failures.append(f"Merch Red {red_merch:.1f}% < {min_red_merch:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"Merch Red < {min_red_merch:.0f}%")

            # Anti-Druid & Anti-Mage checks (monotonically evaluated whenever present on Sheet or non-zero in OCR — B06-F17)
            min_red_druid = dps_benchmarks.get("reduction_druid", 5.0)
            if red_druid is not None and (red_druid_from_sheet or red_druid > 0.0) and red_druid < min_red_druid:
                diff = red_druid - min_red_druid
                failures.append(f"Druid Red {red_druid:.1f}% < {min_red_druid:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"Druid Red < {min_red_druid:.0f}%")

            min_red_mage = dps_benchmarks.get("reduction_mage", 5.0)
            if red_mage is not None and (red_mage_from_sheet or red_mage > 0.0) and red_mage < min_red_mage:
                diff = red_mage - min_red_mage
                failures.append(f"Mage Red {red_mage:.1f}% < {min_red_mage:.0f}% ({diff:.1f}%)")
                all_deficiencies.append(f"Mage Red < {min_red_mage:.0f}%")
        elif role_cat == "PRIEST":
            if matk_val is None:
                missing_items.append("MATK")
            elif matk_val < reqs["min_matk"]:
                diff = int(matk_val - reqs["min_matk"])
                failures.append(f"MATK {int(matk_val):,} < {reqs['min_matk']:,} ({diff:,})")
                all_deficiencies.append(f"MATK < {reqs['min_matk']:,}")
                
        if def_val is None:
            missing_items.append("DEF")
        elif def_val < reqs["min_def"]:
            diff = int(def_val - reqs["min_def"])
            failures.append(f"DEF {int(def_val)} < {reqs['min_def']} ({diff})")
            all_deficiencies.append(f"DEF < {reqs['min_def']}")
            
        if mdef_val is None:
            missing_items.append("MDEF")
        elif mdef_val < reqs["min_mdef"]:
            diff = int(mdef_val - reqs["min_mdef"])
            failures.append(f"MDEF {int(mdef_val)} < {reqs['min_mdef']} ({diff})")
            all_deficiencies.append(f"MDEF < {reqs['min_mdef']}")

        # Individual Armor Pieces Check (Clothes, Cape, Shoes — B06-F16)
        min_armor_req = reqs["min_armor_enh"]
        if not arm_data["all_levels"]:
            missing_items.append("Armor Enhancement")
        else:
            # Check clothes
            if arm_data["clothes"] is None:
                missing_items.append("Clothes Enhancement")
            elif arm_data["clothes"] < min_armor_req:
                failures.append(f"Clothes Enh {arm_data['clothes']} < {min_armor_req}")
                all_deficiencies.append(f"Clothes < {min_armor_req}")
            # Check cape
            if arm_data["cape"] is None:
                missing_items.append("Cape Enhancement")
            elif arm_data["cape"] < min_armor_req:
                failures.append(f"Cape Enh {arm_data['cape']} < {min_armor_req}")
                all_deficiencies.append(f"Cape < {min_armor_req}")
            # Check shoes
            if arm_data["shoes"] is None:
                missing_items.append("Shoes Enhancement")
            elif arm_data["shoes"] < min_armor_req:
                failures.append(f"Shoes Enh {arm_data['shoes']} < {min_armor_req}")
                all_deficiencies.append(f"Shoes < {min_armor_req}")

        # Weapon Enhancement Check
        if w_enh is None:
            missing_items.append("Weapon Enhancement")
        elif w_enh < reqs["min_weapon_enh"]:
            failures.append(f"Weapon Enh {w_enh} < {reqs['min_weapon_enh']}")
            all_deficiencies.append(f"Weapon < {reqs['min_weapon_enh']}")

        # Accessories Enhancement Check
        if not acc_enh_levels:
            missing_items.append("Accessory Enhancement")
        elif min(acc_enh_levels) < reqs["min_acc_enh"]:
            min_acc = min(acc_enh_levels)
            failures.append(f"Acc Enh {min_acc} < {reqs['min_acc_enh']}")
            all_deficiencies.append(f"Acc < {reqs['min_acc_enh']}")

        # Status Categorization
        has_base_screen = ocr.get("has_base_stats", False) if ocr else False
        
        # Rule 1: No stats anywhere
        if hp_val is None and atk_val is None and matk_val is None:
            status = "NOT_UPDATED"
            status_label = "Not Updated"
            status_color = "#A855F7"  # Purple
        # Rule 2: Failing threshold
        elif failures:
            status = "FAIL"
            status_label = "On Red"
            status_color = "#EF4444"  # Red
        # Rule 3: Incomplete data (missing stats or enhancement screen)
        elif missing_items:
            status = "INCOMPLETE"
            status_label = "Incomplete"
            status_color = "#F59E0B"  # Amber
        # Rule 4: Battle ready
        else:
            status = "READY"
            status_label = "Ready"
            status_color = "#10B981"  # Green

        # Submission source badge
        if ocr and images_count > 0:
            source_badge = f"Discord ({images_count} screens)"
        else:
            source_badge = "DB Sheet Verified"

        # Reminder generator for officer DM
        reminder_lines = []
        if status == "NOT_UPDATED":
            if images_count == 0:
                reminder_lines.append(f"Hey {c_ign}! Please submit your weekly progress screenshots in your Discord thread.")
            else:
                reminder_lines.append(f"Hey {c_ign}! Your submission is missing the 'Basic Information' tab (HP, ATK, DEF). Please upload a screenshot of your main stat screen.")
        elif status == "INCOMPLETE":
            reminder_lines.append(f"Hey {c_ign}! Your submission is missing: {', '.join(missing_items)}. Please upload your gear overview screen.")
        elif status == "FAIL":
            f_str = ", ".join(failures[:3])
            reminder_lines.append(f"Hey {c_ign}! For upcoming GvG standards, your character needs attention on: {f_str}. Keep upgrading!")

        reminder_text = " ".join(reminder_lines)

        # Determine human-readable Role matching Google Sheet DB Col G (G2:G)
        user_role = "Utility" if "UTIL" in role.upper() else "DPS"

        members.append({
            "ign": c_ign,
            "raw_ign": raw_ign,
            "pilot": pilot,
            "class": cls,
            "role": user_role,
            "role_category": user_role,
            "standard_applied": role_cat,
            "division": division,
            "party": party,
            "gear_rating": int(gear_rating) if gear_rating else None,
            "status": status,
            "status_label": status_label,
            "status_color": status_color,
            "hp": int(hp_val) if hp_val else None,
            "target_hp": reqs["min_hp"],
            "atk": int(atk_val) if atk_val else None,
            "matk": int(matk_val) if matk_val else None,
            "main_atk_val": int(main_atk_val) if main_atk_val else None,
            "main_atk_label": main_atk_label,
            "is_magic": bool(is_magic),
            "is_hybrid": bool(is_hybrid),
            "target_atk": int(target_atk_val) if target_atk_val else None,
            "def": int(def_val) if def_val else None,
            "target_def": reqs["min_def"],
            "mdef": int(mdef_val) if mdef_val else None,
            "target_mdef": reqs["min_mdef"],
            "source_badge": source_badge,
            "weapon_enh": w_enh,
            "target_weapon_enh": reqs["min_weapon_enh"],
            "armor_enh": arm_data,
            "target_armor_enh": reqs["min_armor_enh"],
            "acc_enh": acc_enh_levels,
            "target_acc_enh": reqs["min_acc_enh"],
            "weapon_refine": ocr_stats.get("weapon_refine", "-"),
            "armor_refine": ocr_stats.get("armor_refine", "-"),
            "acc_refine": ocr_stats.get("acc_refine", "-"),
            "failures": failures,
            "missing_items": missing_items,
            "images_count": images_count,
            "thread_name": thread_name,
            "thread_id": tid,
            "reminder_message": reminder_text,
            # Secondary Combat Stats & Benchmark Targets
            "demi_human_dmg": round(dh_dmg, 2) if dh_dmg is not None else None,
            "target_demi_human_dmg": dps_benchmarks.get("demi_human_dmg", 25.0),
            "medium_dmg": round(med_dmg, 2) if med_dmg is not None else None,
            "target_medium_dmg": dps_benchmarks.get("medium_dmg", 15.0),
            "pdmg_bonus": round(pdmg_b, 2) if pdmg_b is not None else None,
            "mdmg_bonus": round(mdmg_b, 2) if mdmg_b is not None else None,
            "active_dmg_bonus": round(active_dmg_bonus, 2) if active_dmg_bonus is not None else None,
            "active_dmg_label": active_dmg_label,
            "target_dmg_bonus": dps_benchmarks.get("dmg_bonus", 50.0),
            "patk_percent": round(patk_p, 2) if patk_p is not None else None,
            "matk_percent": round(matk_p, 2) if matk_p is not None else None,
            "active_atk_pct": round(active_atk_pct, 2) if active_atk_pct is not None else None,
            "active_atk_pct_label": active_atk_pct_label,
            "target_atk_pct": dps_benchmarks.get("atk_matk_percent", 25.0),
            "reduction_druid": round(red_druid, 2) if red_druid is not None else None,
            "target_reduction_druid": dps_benchmarks.get("reduction_druid", 5.0),
            "reduction_merchant": round(red_merch, 2) if red_merch is not None else None,
            "target_reduction_merchant": dps_benchmarks.get("reduction_merchant", 5.0),
            "reduction_mage": round(red_mage, 2) if red_mage is not None else None,
            "target_reduction_mage": dps_benchmarks.get("reduction_mage", 5.0),
            "pdmg_reduction": round(pdmg_red, 2) if pdmg_red is not None else None,
            "target_pdmg_reduction": dps_benchmarks.get("pdmg_reduction", 10.0),
            "mdmg_reduction": round(mdmg_red, 2) if mdmg_red is not None else None,
            "target_mdmg_reduction": dps_benchmarks.get("mdmg_reduction", 10.0),
            "medium_reduction": round(med_red, 2) if med_red is not None else None,
            "target_medium_reduction": dps_benchmarks.get("medium_reduction", 5.0),
            "demi_human_reduction": round(dh_red, 2) if dh_red is not None else None,
            "target_demi_human_reduction": dps_benchmarks.get("demi_human_reduction", 5.0),
        })

    # Summary KPI calculations
    total_roster = len(members)
    on_red_count = sum(1 for m in members if m["status"] == "FAIL")
    incomplete_count = sum(1 for m in members if m["status"] == "INCOMPLETE")
    not_updated_count = sum(1 for m in members if m["status"] == "NOT_UPDATED")
    ready_count = sum(1 for m in members if m["status"] == "READY")
    
    ready_pct = round((ready_count / total_roster * 100.0), 1) if total_roster > 0 else 0.0
    
    # Top deficiency causes
    top_deficiencies = Counter(all_deficiencies).most_common(6)

    payload = {
        "timestamp": time.time(),
        "summary": {
            "total_roster": total_roster,
            "on_red_count": on_red_count,
            "incomplete_count": incomplete_count,
            "not_updated_count": not_updated_count,
            "ready_count": ready_count,
            "ready_percentage": ready_pct,
            "top_deficiencies": top_deficiencies,
            "elite_count": sum(1 for m in members if m["division"] == "Elite"),
            "sub_count": sum(1 for m in members if m["division"] == "Sub"),
            "bench_count": sum(1 for m in members if m["division"] == "Bench"),
            "dps_count": sum(1 for m in members if m["role"] == "DPS"),
            "utility_count": sum(1 for m in members if m["role"] == "Utility"),
            "benchmarks": dps_benchmarks,
        },
        "benchmarks": dps_benchmarks,
        "members": members
    }

    # Publish cache atomically via staging file + os.replace under lock (B06-F19)
    with _CACHE_WRITE_LOCK:
        tmp_path = None
        try:
            cache_dir = os.path.dirname(CACHE_FILE)
            if cache_dir:
                os.makedirs(cache_dir, exist_ok=True)
            tmp_path = f"{CACHE_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump({"timestamp": time.time(), "payload": payload}, f, indent=2, ensure_ascii=False)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass
            os.replace(tmp_path, CACHE_FILE)
        except Exception as e:
            logger.warning(f"Could not write readiness cache: {e}")
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass

    return payload

def refresh_readiness_data():
    """Forces fresh calculation and cache invalidation."""
    return evaluate_guild_readiness(force_refresh=True)

if __name__ == "__main__":
    res = evaluate_guild_readiness(force_refresh=True)
    s = res["summary"]
    print("=== GUILD READINESS EVALUATION RESULTS ===")
    print(f"Total Members:     {s['total_roster']}")
    print(f"🔴 On Red (Fail):   {s['on_red_count']}")
    print(f"🟡 Incomplete:     {s['incomplete_count']}")
    print(f"🟣 Not Updated:    {s['not_updated_count']}")
    print(f"🟢 Battle Ready:   {s['ready_count']} ({s['ready_percentage']}%)")
    print("\nTop Deficiencies:")
    for d, c in s["top_deficiencies"]:
        print(f"  - {d}: {c}")
