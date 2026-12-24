import os
import sys
import re
import json
import time
import logging
import asyncio
import threading
from datetime import datetime, timezone
from typing import Optional, List, Dict, Any
import config

import database

try:
    import gspread
    import gspread.utils
except ImportError:
    gspread = None

logger = logging.getLogger("GoogleSheetsService")

PRODUCTION_MASTER_ROSTER_SHEET_ID = "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE"


def _guard_sheets_mutation(sheet_id: Optional[str], op_name: str = "mutation"):
    """
    Guards Google Sheets writes fail-closed against modifying the production sheet
    during test runs or staging mode.
    """
    if not sheet_id:
        return
    try:
        from services.supabase_service import is_test_environment
        is_test = is_test_environment() or os.getenv("ENVIRONMENT", "").strip().lower() == "staging"
    except Exception:
        is_test = (
            os.getenv("LUNARIS_TEST_MODE", "").strip().lower() in ("1", "true", "yes")
            or "PYTEST_CURRENT_TEST" in os.environ
            or os.getenv("ENVIRONMENT", "").strip().lower() in ("test", "testing", "staging")
        )
    if is_test and str(sheet_id).strip() == PRODUCTION_MASTER_ROSTER_SHEET_ID:
        raise RuntimeError(
            f"CRITICAL ISOLATION BREACH: Attempted Google Sheets {op_name} on production "
            f"Master Roster sheet '{PRODUCTION_MASTER_ROSTER_SHEET_ID}' during test or staging execution! "
            f"All non-production operations must use a disposable staging sheet."
        )


from services.sheets_engine import (
    clean_pilot_name,
    sanitize_title,
    is_valid_member_ign,
    normalize_ign_string,
    safe_int_stat,
    safe_float_stat,
    safe_enhancement_stat,
    format_enhancement_for_sheet,
    sanitize_sheet_cell_text,
    format_safe_hyperlink_formula,
    get_leadership_number_format_pattern,
    VALID_GAME_TITLES,
    VALID_TITLES_LOWER_MAP,
    EXCLUDED_HEADER_PATTERNS,
    EXCLUDED_EXACT_TERMS,
    get_gspread_client,
    fetch_and_parse_xlsx_export,
    clear_sheet_mapping_cache,
)

CLASS_ICON_URLS = {
    "lord knight": "https://cdn.discordapp.com/emojis/1556167006279962695.png",
    "knight": "https://cdn.discordapp.com/emojis/1556167006279962695.png",
    "swordsman": "https://cdn.discordapp.com/emojis/1556167006279962695.png",
    "paladin": "https://cdn.discordapp.com/emojis/1556167007815204935.png",
    "crusader": "https://cdn.discordapp.com/emojis/1556167007815204935.png",
    "high wizard": "https://cdn.discordapp.com/emojis/1556167010222739477.png",
    "wizard": "https://cdn.discordapp.com/emojis/1556167010222739477.png",
    "mage": "https://cdn.discordapp.com/emojis/1556167010222739477.png",
    "professor": "https://cdn.discordapp.com/emojis/1558548705374634045.png",
    "prof": "https://cdn.discordapp.com/emojis/1558548705374634045.png",
    "sage": "https://cdn.discordapp.com/emojis/1558548705374634045.png",
    "sorcerer": "https://cdn.discordapp.com/emojis/1558548705374634045.png",
    "druid": "https://cdn.discordapp.com/emojis/1556167012097589340.png",
    "high priest": "https://cdn.discordapp.com/emojis/1556167014488346634.png",
    "priest": "https://cdn.discordapp.com/emojis/1556167014488346634.png",
    "acolyte": "https://cdn.discordapp.com/emojis/1556167014488346634.png",
    "champion": "https://cdn.discordapp.com/emojis/1556167016803733525.png",
    "monk": "https://cdn.discordapp.com/emojis/1556167016803733525.png",
    "whitesmith": "https://cdn.discordapp.com/emojis/1556167020431675403.png",
    "blacksmith": "https://cdn.discordapp.com/emojis/1556167020431675403.png",
    "merchant": "https://cdn.discordapp.com/emojis/1556167020431675403.png",
    "creator": "https://cdn.discordapp.com/emojis/1556167022558187522.png",
    "alchemist": "https://cdn.discordapp.com/emojis/1556167022558187522.png",
    "sniper": "https://cdn.discordapp.com/emojis/1556167024848412672.png",
    "hunter": "https://cdn.discordapp.com/emojis/1556167024848412672.png",
    "archer": "https://cdn.discordapp.com/emojis/1556167024848412672.png",
    "bard": "https://cdn.discordapp.com/emojis/1556167026752618496.png",
    "clown": "https://cdn.discordapp.com/emojis/1556167026752618496.png",
    "dancer": "https://cdn.discordapp.com/emojis/1556167029814202388.png",
    "gypsy": "https://cdn.discordapp.com/emojis/1556167029814202388.png",
    "assassin x": "https://cdn.discordapp.com/emojis/1556167031756165152.png",
    "assassin": "https://cdn.discordapp.com/emojis/1556167031756165152.png",
    "sinx": "https://cdn.discordapp.com/emojis/1556167031756165152.png",
    "stalker": "https://cdn.discordapp.com/emojis/1558548709657022575.png",
    "rogue": "https://cdn.discordapp.com/emojis/1558548709657022575.png",
    "shadow chaser": "https://cdn.discordapp.com/emojis/1558548709657022575.png",
    "rebel": "https://cdn.discordapp.com/emojis/1556167033706774641.png",
    "gunslinger": "https://cdn.discordapp.com/emojis/1556167033706774641.png",
}

def get_class_sheet_image_formula(class_name: Optional[str], width: int = 28, height: int = 28) -> str:
    """Returns Google Sheets =IMAGE() formula for class icon with exact sizing."""
    if not class_name:
        return ""
    c_lower = str(class_name).strip().lower()
    for k, url in CLASS_ICON_URLS.items():
        if k in c_lower or c_lower in k:
            return f'=IMAGE("{url}", 4, {height}, {width})'
    return ""


def sync_to_google_sheets(member_data: dict) -> bool:
    sheet_id = config.GOOGLE_SHEET_ID
    if not sheet_id or sheet_id == "0":
        logger.info("Google Sheet ID unconfigured. Skipping sync.")
        return False

    client = get_gspread_client()
    if not client:
        return False

    try:
        spreadsheet = client.open_by_key(sheet_id)
        
        # Get active game profile tab name
        game_profile_name = member_data.get("game_profile_name", "General Guild")
        active_profile = database.get_active_game_profile()
        # Resolve tab name strictly from bound profile or member_data (B09-F07)
        tab_name = member_data.get("sheet_tab_name")
        if not tab_name and member_data.get("profile_id"):
            bound_profile = database.get_game_profile(member_data["profile_id"])
            if bound_profile:
                tab_name = bound_profile.get("sheet_tab_name")
        if not tab_name:
            tab_name = active_profile.get("sheet_tab_name") or game_profile_name or "Main Roster"

        try:
            worksheet = spreadsheet.worksheet(tab_name)
        except Exception:
            logger.info(f"Worksheet tab '{tab_name}' not found. Creating new tab...")
            worksheet = spreadsheet.add_worksheet(title=tab_name, rows=1000, cols=12)
            headers = ["Date", "Discord User", "IGN", "Current Class", "Alt Class", "Title Rank", "Gears", "Screenshot Link", "Approved By", "Notes", "Field Data JSON"]
            worksheet.append_row(headers)

        # Format full clickable URL link for Google Sheets with strict URL validation (B05-F17)
        raw_url = member_data.get("screenshot_url", "")
        formatted_link = format_safe_hyperlink_formula(raw_url, "View Picture ↗")

        row = [
            sanitize_sheet_cell_text(member_data.get("approved_at") or member_data.get("created_at") or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")),
            sanitize_sheet_cell_text(member_data.get("username", "N/A")),
            sanitize_sheet_cell_text(member_data.get("ign", "N/A")),
            sanitize_sheet_cell_text(member_data.get("current_class", "N/A")),
            sanitize_sheet_cell_text(member_data.get("alt_class", "N/A")),
            sanitize_sheet_cell_text(member_data.get("title", "N/A")),
            sanitize_sheet_cell_text(member_data.get("gears", "N/A")),
            formatted_link,
            sanitize_sheet_cell_text(member_data.get("approved_by", "Officer")),
            sanitize_sheet_cell_text(member_data.get("notes", "")),
            sanitize_sheet_cell_text(member_data.get("field_data", "{}"))
        ]

        worksheet.append_row(row, value_input_option="USER_ENTERED")
        logger.info(f"✅ Successfully synced member {member_data.get('ign')} to Google Sheet tab '{tab_name}'.")
        return True
    except Exception as e:
        logger.error(f"Error syncing to Google Sheet: {e}", exc_info=True)
        return False

async def sync_to_google_sheets_async(member_data: dict):
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, sync_to_google_sheets, member_data)


def sync_party_attendance_to_sheet(
    event_title: str,
    event_date_time: str,
    accepted_members: list,
    custom_sheet_id: str = None,
    target_tab: str = None,
    column_num: int = 1,
    column_name: str = None,
    **kwargs
) -> dict:
    """
    Syncs attendee list to Single Column Member Roster + Date Column Headers Matrix tab.
    Updates TRUE/FALSE checkboxes per member under the event date column.
    """
    event_title = event_title or kwargs.get("event_name", "Guild Event")
    accepted_members = accepted_members if accepted_members is not None else kwargs.get("accepted_members", [])
    target_tab = target_tab or kwargs.get("sheet_tab_override") or kwargs.get("target_tab") or "Elite"

    sheet_id = custom_sheet_id or "1uArTLErOlWqydv_so6VEw-jjMBPSwmIJ-NOLPsv-Ff4"
    client = get_gspread_client()
    if not client:
        return {"success": False, "error": "Google Sheets client not configured."}

    try:
        spreadsheet = client.open_by_key(sheet_id)

        # Select or create target worksheet tab ('Elite', 'Sub', 'Polarity Zone', etc.)
        target_ws_name = str(target_tab).strip()
        worksheet = None
        for ws in spreadsheet.worksheets():
            if target_ws_name.lower() == ws.title.lower() or target_ws_name.lower() in ws.title.lower():
                worksheet = ws
                break

        if not worksheet:
            logger.info(f"Target tab '{target_ws_name}' not found. Creating new tab...")
            worksheet = spreadsheet.add_worksheet(title=target_ws_name, rows=1000, cols=20)
            worksheet.append_row(["IGN of the Game"])

        all_vals = worksheet.get_all_values()
        if not all_vals:
            all_vals = [["IGN of the Game"]]

        # Date column header name e.g. "08 Aug 20:00" or custom column_name or event_title
        col_header = column_name or event_date_time or event_title or "Attendance"
        col_header = str(col_header).strip()

        # Find or create column index for this date header
        header_row = all_vals[0]
        date_col_idx = -1
        for idx, h in enumerate(header_row):
            if idx > 0 and str(h).strip().lower() == col_header.lower():
                date_col_idx = idx
                break

        if date_col_idx == -1:
            date_col_idx = len(header_row)
            header_cell = gspread.utils.rowcol_to_a1(1, date_col_idx + 1)
            worksheet.update(values=[[col_header]], range_name=header_cell, value_input_option="USER_ENTERED")

        # Build normalized lookup set for accepted members with Pilot Account support
        ign_map = database.get_member_ign_map()
        accepted_set = set()
        for name in accepted_members:
            if not name:
                continue
            clean_name = str(name).strip().lower()
            if not clean_name:
                continue
            accepted_set.add(clean_name)
            p_base = clean_pilot_name(clean_name).lower()
            if p_base:
                accepted_set.add(p_base)

            if clean_name in ign_map:
                info = ign_map[clean_name]
                if info.get("ign"):
                    accepted_set.add(info["ign"].lower())
                if info.get("username"):
                    accepted_set.add(info["username"].lower())

        cell_updates = []
        synced_count = 0
        total_roster_count = 0

        # Traverse rows starting from row index 1
        for r_idx in range(1, len(all_vals)):
            row_data = all_vals[r_idx]
            if not row_data:
                continue

            member_name = str(row_data[0]).strip()
            if not member_name or member_name.upper() in ("IGN OF THE GAME", "MEMBER", "COLUMN 1"):
                continue

            total_roster_count += 1
            m_lower = member_name.lower()
            m_pilot_clean = clean_pilot_name(member_name).lower()

            is_accepted = False
            if m_lower and m_lower in accepted_set:
                is_accepted = True
            elif m_pilot_clean and m_pilot_clean in accepted_set:
                is_accepted = True
            elif m_lower in ign_map:
                mapped = ign_map[m_lower]
                m_ign = mapped.get("ign", "").lower()
                m_usr = mapped.get("username", "").lower()
                if (m_ign and m_ign in accepted_set) or (m_usr and m_usr in accepted_set):
                    is_accepted = True

            cell_r = r_idx + 1  # 1-indexed
            cell_c = date_col_idx + 1  # 1-indexed

            val = "Yes" if is_accepted else ""


            if is_accepted:
                synced_count += 1

            cell_updates.append({"range": gspread.utils.rowcol_to_a1(cell_r, cell_c), "values": [[val]]})


        if cell_updates:
            worksheet.batch_update(cell_updates, value_input_option="USER_ENTERED")

        sheet_url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit"
        return {
            "success": True,
            "synced_count": synced_count,
            "total_roster_count": total_roster_count,
            "missing_by_officer": {},
            "sheet_url": sheet_url,
            "tab_name": worksheet.title
        }

    except Exception as e:
        logger.error(f"Error syncing party attendance: {e}", exc_info=True)
        return {"success": False, "error": str(e)}


async def sync_party_attendance_to_sheet_async(
    event_title: str,
    event_date_time: str,
    accepted_members: list,
    custom_sheet_id: str = None,
    target_tab: str = None,
    column_num: int = 1,
    column_name: str = None
) -> dict:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(
        None, sync_party_attendance_to_sheet, event_title, event_date_time, accepted_members, custom_sheet_id, target_tab, column_num, column_name
    )






def get_sheet_roster_divisions(custom_sheet_id: str = None) -> dict:
    """Reads 'Elite' and 'Sub' rosters from GL or Lineup sheet."""
    grid_sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")

    # 1. Primary: Parse from gspread if available
    client = get_gspread_client()
    if client:
        try:
            spreadsheet = client.open_by_key(grid_sheet_id)
            target_ws = None
            for ws in spreadsheet.worksheets():
                if ws.title.lower() in ("gl", "line-up", "lineup", "guild lineup"):
                    target_ws = ws
                    break

            if target_ws:
                all_vals = target_ws.get_all_values()
                if all_vals:
                    # Elite: Cols B, D, F, H (0-indexed: 1, 3, 5, 7)
                    # Sub: Cols M, O, Q, S, U, W (0-indexed: 12, 14, 16, 18, 20, 22)
                    elite_cols = [1, 3, 5, 7]
                    sub_cols = [12, 14, 16, 18, 20, 22]
                    elite_list, elite_set = [], set()
                    sub_list, sub_set = [], set()
                    all_list, all_set = [], set()

                    elite_ranges = [(5, 10), (13, 18), (21, 26)]
                    for sr, er in elite_ranges:
                        for r_idx in range(sr, er):
                            if r_idx < len(all_vals):
                                row = all_vals[r_idx]
                                for c in elite_cols:
                                    if c < len(row):
                                        raw_val = str(row[c]).strip()
                                        val = clean_pilot_name(raw_val)
                                        if val and val != '-' and is_valid_member_ign(val):
                                            k = val.lower()
                                            if k not in elite_set:
                                                elite_set.add(k)
                                                elite_list.append(val)
                                            if k not in all_set:
                                                all_set.add(k)
                                                all_list.append(val)

                    sub_ranges = [(5, 10), (12, 17), (19, 24)]
                    for sr, er in sub_ranges:
                        for r_idx in range(sr, er):
                            if r_idx < len(all_vals):
                                row = all_vals[r_idx]
                                for c in sub_cols:
                                    if c < len(row):
                                        raw_val = str(row[c]).strip()
                                        val = clean_pilot_name(raw_val)
                                        if val and val != '-' and is_valid_member_ign(val):
                                            k = val.lower()
                                            if k not in sub_set:
                                                sub_set.add(k)
                                                sub_list.append(val)
                                            if k not in all_set:
                                                all_set.add(k)
                                                all_list.append(val)

                    if len(elite_list) >= 5 or len(sub_list) >= 5:
                        return {
                            "success": True,
                            "divisions": {
                                "Elite": elite_list,
                                "Sub": sub_list,
                                "ROSTER": all_list
                            }
                        }
        except Exception as e:
            logger.info(f"gspread lookup for roster divisions failed: {e}. Trying XLSX fallback...")

    # 2. XLSX Fallback parser
    xlsx_res = fetch_and_parse_xlsx_export(grid_sheet_id)
    if xlsx_res.get("success"):
        grids = xlsx_res.get("grids", {})
        target_grid = None
        for name, grid in grids.items():
            if name.lower() in ("gl", "line-up", "lineup", "guild lineup") or "gl" in name.lower():
                target_grid = grid
                break

        if not target_grid and grids:
            target_grid = list(grids.values())[0]

        if target_grid:
            elite_cols = [2, 4, 6, 8]  # 1-based coords: B, D, F, H
            sub_cols = [13, 15, 17, 19, 21, 23]  # 1-based coords: M, O, Q, S, U, W

            elite_set, elite_list = set(), []
            sub_set, sub_list = set(), []
            all_set, all_list = set(), []

            elite_row_set = set(range(6, 11)) | set(range(14, 19)) | set(range(22, 27))
            sub_row_set = set(range(6, 11)) | set(range(13, 18)) | set(range(20, 25))

            for (r_idx, c_idx), raw_val in sorted(target_grid.items()):
                val = clean_pilot_name(raw_val)
                if val and val != '-' and is_valid_member_ign(val):
                    val_k = val.lower()
                    if c_idx in elite_cols and r_idx in elite_row_set:
                        if val_k not in elite_set:
                            elite_set.add(val_k)
                            elite_list.append(val)
                        if val_k not in all_set:
                            all_set.add(val_k)
                            all_list.append(val)
                    elif c_idx in sub_cols and r_idx in sub_row_set:
                        if val_k not in sub_set:
                            sub_set.add(val_k)
                            sub_list.append(val)
                        if val_k not in all_set:
                            all_set.add(val_k)
                            all_list.append(val)

            if len(elite_list) >= 5 or len(sub_list) >= 5:
                return {
                    "success": True,
                    "divisions": {
                        "Elite": elite_list,
                        "Sub": sub_list,
                        "ROSTER": all_list
                    }
                }

    # 3. Fallback: Try individual division tabs if present
    sheet_id = custom_sheet_id or config.GOOGLE_SHEET_ID or "1uArTLErOlWqydv_so6VEw-jjMBPSwmIJ-NOLPsv-Ff4"
    client = get_gspread_client()

    try:
        if not client:
            raise ValueError("gspread client unavailable")

        spreadsheet = client.open_by_key(sheet_id)
        result = {"Elite": [], "Sub": [], "ROSTER": []}

        for tab_name in ("Elite", "Sub", "ROSTER", "Roster", "Main Roster"):
            try:
                ws = None
                for w in spreadsheet.worksheets():
                    if tab_name.lower() in w.title.lower():
                        ws = w
                        break
                if not ws:
                    continue
                all_vals = ws.get_all_values()
                if not all_vals:
                    continue

                m_list = []
                m_set = set()

                for row_data in all_vals:
                    for val_raw in row_data:
                        val = clean_pilot_name(str(val_raw).strip())
                        if is_valid_member_ign(val):
                            val_key = val.lower()
                            if val_key not in m_set:
                                m_set.add(val_key)
                                m_list.append(val)

                for res_key in result.keys():
                    if res_key.lower() in ws.title.lower():
                        result[res_key] = m_list
                        break
                else:
                    result[ws.title] = m_list

            except Exception as ws_err:
                logger.warning(f"Could not read tab {tab_name}: {ws_err}")

        if any(result.values()) and len(result.get("Elite", [])) > 5:
            return {"success": True, "divisions": result}

    except Exception as e:
        logger.info(f"gspread lookup for {sheet_id} failed: {e}")

    return {"success": False, "error": "Could not parse roster divisions from Google Sheets"}




async def get_sheet_roster_divisions_async(custom_sheet_id: str = None) -> dict:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, get_sheet_roster_divisions, custom_sheet_id)


def get_structured_party_layout(sheet_tab: str = "Elite", custom_sheet_id: str = None) -> dict:
    """
    Parses visual 5-man party grid cards (TOP, MID, BOT, FLEX, PZ, ALPHA, DNP, UNDECIDED) from GL, PZ, or WOE tabs in READ-ONLY mode.
    Returns structured dict with party groups, member IGNs, leader status, and class icons.
    """
    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    target_ws_name = str(sheet_tab).strip()

    header_pattern = re.compile(
        r"^(TOP|MID|BOT|FLEX|PZ|ALPHA)\b(\s*(\d+|MVP|TOP|MID|BOT))?(\s*[-:].*)?$|^DNP$|^UNDECIDED$",
        re.IGNORECASE
    )

    try:
        class_map = get_k_grid_class_map()
    except Exception:
        class_map = {}

    CLASS_ICON_MAP = {
        "lord knight": "⚔️",
        "paladin": "🛡️",
        "high wizard": "🧙‍♂️",
        "professor": "📖",
        "sage": "📖",
        "druid": "🌿",
        "high priest": "✝️",
        "champion": "🥊",
        "whitesmith": "🔨",
        "creator": "🧪",
        "alchemist": "🧪",
        "sniper": "🏹",
        "bard": "🎵",
        "dancer": "💃",
        "assassin x": "🗡️",
        "stalker": "🎭",
        "rogue": "🎭",
        "rebel": "🔫",
    }

    def resolve_class_info(ign_name: str) -> tuple[str, str]:
        clean = clean_pilot_name(ign_name).lower()
        norm = normalize_ign_string(clean)
        cls = class_map.get(clean) or class_map.get(norm) or ""
        icon = ""
        if cls:
            for k_cls, k_icon in CLASS_ICON_MAP.items():
                if k_cls in cls.lower():
                    icon = k_icon
                    break
        return cls, icon

    # 1. Native gspread lookup
    try:
        if not client:
            raise ValueError("gspread client unavailable")

        spreadsheet = client.open_by_key(sheet_id)

        ws = None
        is_gl_division = False
        is_sub = "sub" in target_ws_name.lower()

        if target_ws_name.lower() in ("elite", "sub", "gl", "line-up", "lineup", "guild lineup"):
            is_gl_division = True
            for w in spreadsheet.worksheets():
                if w.title.lower() in ("gl", "line-up", "lineup", "guild lineup"):
                    ws = w
                    break
        else:
            for w in spreadsheet.worksheets():
                if target_ws_name.lower() == w.title.lower() or target_ws_name.lower() in w.title.lower():
                    ws = w
                    break

        if not ws:
            raise ValueError(f"Tab '{target_ws_name}' not found in spreadsheet.")

        all_vals = ws.get_all_values()
        if not all_vals:
            return {"success": False, "error": "Tab is empty."}

        if is_gl_division:
            target_cols = [12, 14, 16, 18, 20, 22] if is_sub else [1, 3, 5, 7]
            leader_card_col = 25 if is_sub else 10  # Z (25) or K (10)
            max_row = min(35, len(all_vals))
        else:
            target_cols = list(range(len(all_vals[0]))) if all_vals else []
            leader_card_col = None
            max_row = len(all_vals)

        leader_card_set = set()
        if leader_card_col is not None:
            for r in range(max_row):
                if leader_card_col < len(all_vals[r]):
                    l_val = clean_pilot_name(all_vals[r][leader_card_col]).strip()
                    if l_val and is_valid_member_ign(l_val):
                        leader_card_set.add(l_val.lower())

        parties = []
        for c_idx in target_cols:
            r_idx = 0
            while r_idx < max_row:
                cell_str = str(all_vals[r_idx][c_idx]).strip() if c_idx < len(all_vals[r_idx]) else ""
                if header_pattern.match(cell_str):
                    group_name = cell_str.upper()
                    members = []
                    # Pre-check if any party member is an explicitly designated leader in the leader card
                    group_has_card_leader = False
                    for slot_offset in range(1, 7):
                        curr_r = r_idx + slot_offset
                        if curr_r < max_row and c_idx < len(all_vals[curr_r]):
                            chk_m = clean_pilot_name(str(all_vals[curr_r][c_idx]).strip())
                            if chk_m and is_valid_member_ign(chk_m) and chk_m.lower() in leader_card_set:
                                group_has_card_leader = True
                                break

                    for slot_offset in range(1, 7):
                        curr_r = r_idx + slot_offset
                        if curr_r < max_row and c_idx < len(all_vals[curr_r]):
                            raw_m = str(all_vals[curr_r][c_idx]).strip()
                            if header_pattern.match(raw_m):
                                break
                            clean_m = clean_pilot_name(raw_m)
                            if clean_m and is_valid_member_ign(clean_m):
                                is_leader = (
                                    "⭐" in raw_m or
                                    "👑" in raw_m or
                                    clean_m.lower() in leader_card_set or
                                    (slot_offset == 1 and group_name not in ("DNP", "UNDECIDED") and not group_has_card_leader)
                                )
                                cls_name, cls_icon = resolve_class_info(clean_m)
                                members.append({
                                    "ign": clean_m,
                                    "is_leader": is_leader,
                                    "class_name": cls_name,
                                    "class_icon": cls_icon,
                                    "slot": len(members) + 1
                                })
                    if members:
                        parties.append({
                            "group": group_name,
                            "members": members,
                            "total_members": len(members)
                        })
                r_idx += 1

        if parties:
            tab_display = f"GL ({'Sub' if is_sub else 'Elite'})" if is_gl_division else ws.title
            return {
                "success": True,
                "tab_name": tab_display,
                "total_parties": len(parties),
                "parties": parties
            }

    except Exception as e:
        logger.info(f"gspread party lookup for {target_ws_name} failed: {e}. Trying XLSX fallback...")

    # 2. Fallback to XLSX export
    xlsx_res = fetch_and_parse_xlsx_export(sheet_id)
    if not xlsx_res.get("success"):
        return {"success": False, "error": xlsx_res.get("error", "Failed to fetch party layout")}

    grids = xlsx_res.get("grids", {})
    target_grid = None
    is_sub_request = "sub" in target_ws_name.lower()
    is_gl = False

    if target_ws_name.lower() in ("elite", "sub", "gl", "line-up", "lineup", "guild lineup"):
        is_gl = True
        for name, grid in grids.items():
            if name.lower() in ("gl", "line-up", "lineup", "guild lineup") or "gl" in name.lower():
                target_grid = grid
                break
    else:
        for name, grid in grids.items():
            if target_ws_name.lower() in name.lower():
                target_grid = grid
                break

    if not target_grid and grids:
        target_grid = list(grids.values())[0]

    if not target_grid:
        return {"success": False, "error": "No valid layout worksheet found in document"}

    parties = []
    if is_gl:
        target_cols = [13, 15, 17, 19, 21, 23] if is_sub_request else [2, 4, 6, 8]  # 1-based coords
        leader_card_col = 26 if is_sub_request else 11  # Z (26) or K (11)
        max_row = 35
    else:
        target_cols = list(range(1, 35))
        leader_card_col = None
        max_row = 100

    leader_card_set = set()
    if leader_card_col is not None:
        for r in range(1, max_row + 1):
            raw_l = target_grid.get((r, leader_card_col), "")
            l_val = clean_pilot_name(raw_l).strip()
            if l_val and is_valid_member_ign(l_val):
                leader_card_set.add(l_val.lower())

    for c_idx in target_cols:
        r_idx = 1
        while r_idx <= max_row:
            cell_str = target_grid.get((r_idx, c_idx), "").strip()
            if header_pattern.match(cell_str):
                group_name = cell_str.upper()
                members = []
                # Pre-check if any party member is an explicitly designated leader
                group_has_card_leader = False
                for slot_offset in range(1, 7):
                    curr_r = r_idx + slot_offset
                    if curr_r <= max_row:
                        chk_m = clean_pilot_name(target_grid.get((curr_r, c_idx), "").strip())
                        if chk_m and is_valid_member_ign(chk_m) and chk_m.lower() in leader_card_set:
                            group_has_card_leader = True
                            break

                for slot_offset in range(1, 7):
                    curr_r = r_idx + slot_offset
                    if curr_r <= max_row:
                        raw_m = target_grid.get((curr_r, c_idx), "").strip()
                        if header_pattern.match(raw_m):
                            break
                        clean_m = clean_pilot_name(raw_m)
                        if clean_m and is_valid_member_ign(clean_m):
                            is_leader = (
                                "⭐" in raw_m or
                                "👑" in raw_m or
                                clean_m.lower() in leader_card_set or
                                (slot_offset == 1 and group_name not in ("DNP", "UNDECIDED") and not group_has_card_leader)
                            )
                            cls_name, cls_icon = resolve_class_info(clean_m)
                            members.append({
                                "ign": clean_m,
                                "is_leader": is_leader,
                                "class_name": cls_name,
                                "class_icon": cls_icon,
                                "slot": len(members) + 1
                            })
                if members:
                    parties.append({
                        "group": group_name,
                        "members": members,
                        "total_members": len(members)
                    })
            r_idx += 1

    return {
        "success": True,
        "tab_name": f"GL ({'Sub' if is_sub_request else 'Elite'})" if is_gl else target_ws_name,
        "total_parties": len(parties),
        "parties": parties
    }



async def get_structured_party_layout_async(sheet_tab: str = "Elite", custom_sheet_id: str = None) -> dict:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, get_structured_party_layout, sheet_tab, custom_sheet_id)


def save_structured_party_layout(
    division: str = "Elite",
    parties: List[dict] = None,
    updated_by: str = "web_officer",
    custom_sheet_id: str = None
) -> dict:
    """
    Safely saves and updates the tactical lineup to the LINEUP / GL sheet tab in Google Sheets.
    
    SAFETY INVARIANTS:
    1. NEVER touches formula cells in adjacent columns (C, E, G, I; N, P, R, T, V, X).
    2. Dynamic header scanning finds the exact current cell range of each party squad.
    3. Writes in a single batch_update request to avoid quota and rate limits.
    4. Automatically invokes sync_gl_lineup_icons() post-save to format crown 👑 and star ⭐ prefixes.
    """
    if not parties:
        return {"success": False, "error": "No parties provided to save."}

    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return {"success": False, "error": "gspread client unavailable."}

    is_sub = "sub" in division.lower()
    target_cols = [12, 14, 16, 18, 20, 22] if is_sub else [1, 3, 5, 7]
    header_pattern = re.compile(
        r"^(TOP|MID|BOT|FLEX|PZ|ALPHA)\b(\s*(\d+|MVP|TOP|MID|BOT))?(\s*[-:].*)?$|^DNP$|^UNDECIDED$",
        re.IGNORECASE
    )

    try:
        sh = client.open_by_key(sheet_id)
        ws = None
        for w in sh.worksheets():
            if w.title.strip().upper() in ("LINEUP", "GL", "GUILD LINEUP"):
                ws = w
                break
        if not ws:
            return {"success": False, "error": "LINEUP worksheet not found."}

        all_vals = ws.get_all_values()
        if not all_vals:
            return {"success": False, "error": "LINEUP tab is empty."}

        # Index incoming parties by normalized group name
        party_map = {}
        for p in parties:
            g = str(p.get("group", "")).strip().upper()
            if g:
                mems = p.get("members", [])
                clean_mems = []
                for m in mems:
                    ign_val = m.get("ign", "") if isinstance(m, dict) else str(m)
                    clean_mems.append(clean_pilot_name(ign_val).strip())
                party_map[g] = clean_mems

        batch_data = []
        updated_squads = []
        max_row = min(35, len(all_vals))

        for c_idx in target_cols:
            col_letter = chr(65 + c_idx)
            r_idx = 0
            while r_idx < max_row:
                cell_str = str(all_vals[r_idx][c_idx]).strip() if c_idx < len(all_vals[r_idx]) else ""
                if header_pattern.match(cell_str):
                    group_name = cell_str.upper()
                    if group_name in party_map:
                        new_members = party_map[group_name]
                        start_row = r_idx + 2  # 1-indexed (header is r_idx + 1, slot 1 is r_idx + 2)
                        end_row = r_idx + 6    # slot 5 is r_idx + 6
                        range_str = f"{col_letter}{start_row}:{col_letter}{end_row}"

                        values_block = []
                        for s_idx in range(5):
                            val = new_members[s_idx] if s_idx < len(new_members) else ""
                            values_block.append([val])

                        batch_data.append({
                            "range": range_str,
                            "values": values_block
                        })
                        updated_squads.append(group_name)
                r_idx += 1

        if not batch_data:
            return {"success": False, "error": "No matching party groups found on LINEUP tab."}

        # Execute single 2D batch update
        ws.batch_update(batch_data, value_input_option="USER_ENTERED")
        logger.info(f"Updated {len(batch_data)} party squads on Google Sheet {ws.title} tab by {updated_by}.")

        # Automatically format leadership icons (crowns 👑 and stars ⭐)
        try:
            sync_gl_lineup_icons(custom_sheet_id=sheet_id)
        except Exception as icon_err:
            logger.warning(f"sync_gl_lineup_icons warning after lineup save: {icon_err}")

        # Also persist to SQLite
        try:
            database.save_tactical_lineup_db(division, parties, updated_by=updated_by)
        except Exception as db_err:
            logger.warning(f"Database backup save error: {db_err}")

        return {
            "success": True,
            "division": "Sub" if is_sub else "Elite",
            "squads_updated": len(updated_squads),
            "updated_groups": updated_squads
        }

    except Exception as e:
        logger.error(f"Error saving party layout to Google Sheets: {e}")
        return {"success": False, "error": str(e)}


async def save_structured_party_layout_async(
    division: str = "Elite",
    parties: List[dict] = None,
    updated_by: str = "web_officer",
    custom_sheet_id: str = None
) -> dict:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, save_structured_party_layout, division, parties, updated_by, custom_sheet_id)



_ATTENDANCE_METADATA_CACHE: Dict[str, Dict[str, Any]] = {}
_ATTENDANCE_CACHE_LOCK = threading.Lock()
ATTENDANCE_CACHE_TTL_SECONDS = 30.0


def _get_attendance_cache_key(sheet_id: str, sheet_tab: str) -> str:
    return f"{sheet_id}:{str(sheet_tab).strip().lower()}"


def clear_attendance_metadata_cache() -> None:
    with _ATTENDANCE_CACHE_LOCK:
        _ATTENDANCE_METADATA_CACHE.clear()


def update_single_member_attendance_in_sheet(
    sheet_tab: str,
    member_name: str,
    is_attending: bool,
    column_name: str = None,
    sheet_id: Optional[str] = None
) -> bool:
    """Instantly updates a single member's attendance text ('Yes', 'No', 'Maybe') in Google Sheets Matrix tab."""
    from services.sheets_queue import pace_sheets_api_call
    try:
        s_id = sheet_id or "1uArTLErOlWqydv_so6VEw-jjMBPSwmIJ-NOLPsv-Ff4"
        client = get_gspread_client()
        if not client:
            return False

        cache_key = _get_attendance_cache_key(s_id, sheet_tab)
        now_mono = time.monotonic()
        cached_entry = None
        with _ATTENDANCE_CACHE_LOCK:
            entry = _ATTENDANCE_METADATA_CACHE.get(cache_key)
            if entry and entry.get("expires_at", 0) > now_mono:
                cached_entry = entry

        worksheet = None
        all_values = None

        if cached_entry:
            worksheet = cached_entry.get("worksheet")
            all_values = cached_entry.get("all_values")

        if not worksheet or not all_values:
            sheet = pace_sheets_api_call(client.open_by_key, s_id)
            target_ws_name = str(sheet_tab).strip()
            worksheets = pace_sheets_api_call(sheet.worksheets)
            for ws in worksheets:
                if target_ws_name.lower() == ws.title.lower() or target_ws_name.lower() in ws.title.lower():
                    worksheet = ws
                    break

            if not worksheet:
                return False

            all_values = pace_sheets_api_call(worksheet.get_all_values)
            if not all_values:
                return False

            with _ATTENDANCE_CACHE_LOCK:
                _ATTENDANCE_METADATA_CACHE[cache_key] = {
                    "worksheet": worksheet,
                    "all_values": all_values,
                    "expires_at": now_mono + ATTENDANCE_CACHE_TTL_SECONDS
                }

        header_row = all_values[0]
        date_col_idx = 1  # Default to Column B (index 1) when no column_name is specified

        if column_name and column_name.strip():
            c_target = column_name.strip().lower()
            matched_cols = [
                idx for idx, h in enumerate(header_row)
                if idx > 0 and str(h).strip().lower() == c_target
            ]
            if len(matched_cols) != 1:
                # If cached entry failed to locate unique column, invalidate and retry freshly once
                if cached_entry:
                    with _ATTENDANCE_CACHE_LOCK:
                        _ATTENDANCE_METADATA_CACHE.pop(cache_key, None)
                    return update_single_member_attendance_in_sheet(
                        sheet_tab=sheet_tab,
                        member_name=member_name,
                        is_attending=is_attending,
                        column_name=column_name,
                        sheet_id=sheet_id,
                    )
                logger.warning(
                    f"update_single_member_attendance_in_sheet: column '{column_name}' not uniquely found "
                    f"in header_row (matches={len(matched_cols)})."
                )
                return False
            date_col_idx = matched_cols[0]

        clean_target = clean_pilot_name(member_name).strip().lower()
        norm_target = normalize_ign_string(clean_target)
        if not clean_target:
            return False

        exact_row_indices = []
        norm_row_indices = []
        for r_idx in range(1, len(all_values)):
            row = all_values[r_idx]
            if not row:
                continue
            cell_val = str(row[0]).strip()
            cell_clean = clean_pilot_name(cell_val).strip().lower()
            if not cell_clean:
                continue
            if cell_clean == clean_target or cell_val.lower() == clean_target:
                exact_row_indices.append(r_idx)
            elif norm_target and normalize_ign_string(cell_clean) == norm_target:
                norm_row_indices.append(r_idx)

        if len(exact_row_indices) == 1:
            matched_r_idx = exact_row_indices[0]
        elif len(exact_row_indices) > 1:
            logger.warning(f"Ambiguous exact row matches for '{member_name}' in attendance sheet.")
            return False
        elif len(norm_row_indices) == 1:
            matched_r_idx = norm_row_indices[0]
        else:
            # If cached entry failed to locate member, invalidate and retry freshly once
            if cached_entry:
                with _ATTENDANCE_CACHE_LOCK:
                    _ATTENDANCE_METADATA_CACHE.pop(cache_key, None)
                return update_single_member_attendance_in_sheet(
                    sheet_tab=sheet_tab,
                    member_name=member_name,
                    is_attending=is_attending,
                    column_name=column_name,
                    sheet_id=sheet_id,
                )
            if len(norm_row_indices) > 1:
                logger.warning(f"Ambiguous normalized row matches for '{member_name}' in attendance sheet.")
            return False

        cell_a1 = gspread.utils.rowcol_to_a1(matched_r_idx + 1, date_col_idx + 1)
        st_upper = str(is_attending).upper()
        if is_attending is True or st_upper in ("TRUE", "YES"):
            val_to_write = "Yes"
        elif st_upper in ("NO", "FALSE", "ABSENT"):
            val_to_write = "No"
        elif st_upper == "MAYBE":
            val_to_write = "Maybe"
        else:
            val_to_write = ""

        try:
            pace_sheets_api_call(
                worksheet.update,
                range_name=cell_a1,
                values=[[val_to_write]],
                value_input_option="USER_ENTERED"
            )
        except Exception as update_err:
            with _ATTENDANCE_CACHE_LOCK:
                _ATTENDANCE_METADATA_CACHE.pop(cache_key, None)
            raise update_err

        return True
    except Exception as e:
        logger.error(f"Error updating single member attendance: {e}", exc_info=True)
        return False


def get_member_multi_column_history(member_name: str, custom_sheet_id: str = None, sheet_tab_override: str = None) -> dict:
    """Scans all attendance columns in a member's row across the Google Sheet tab."""
    sheet_id = custom_sheet_id or "1uArTLErOlWqydv_so6VEw-jjMBPSwmIJ-NOLPsv-Ff4"
    client = get_gspread_client()
    if not client:
        return {"success": False, "error": "Google Sheets client not configured."}

    try:
        spreadsheet = client.open_by_key(sheet_id)
        tabs_to_search = [sheet_tab_override] if sheet_tab_override else ["Elite", "Sub"]

        clean_target = clean_pilot_name(member_name).strip().lower()
        norm_target = normalize_ign_string(clean_target)
        if not clean_target:
            return {"success": False, "error": f"Member '{member_name}' not found."}

        for tab_name in tabs_to_search:
            try:
                ws = None
                for w in spreadsheet.worksheets():
                    if tab_name.lower() in w.title.lower():
                        ws = w
                        break
                if not ws:
                    continue

                all_values = ws.get_all_values()
                if not all_values:
                    continue

                header_row_idx = 0
                for idx, row in enumerate(all_values):
                    row_str = " ".join([str(c) for c in row]).lower()
                    if "tey" in row_str or "shadowgaming" in row_str or "attendance" in row_str:
                        header_row_idx = idx
                        break

                header_row = all_values[header_row_idx]

                exact_matches = []
                norm_matches = []
                for r_idx in range(header_row_idx + 1, len(all_values)):
                    row = all_values[r_idx]
                    for c_idx in range(0, len(row), 2):
                        cell_val = str(row[c_idx]).strip()
                        cell_clean = clean_pilot_name(cell_val).strip().lower()
                        if not cell_clean:
                            continue
                        if cell_clean == clean_target or cell_val.lower() == clean_target:
                            exact_matches.append((r_idx, cell_val))
                        elif norm_target and normalize_ign_string(cell_clean) == norm_target:
                            norm_matches.append((r_idx, cell_val))

                chosen_match = None
                if len(exact_matches) == 1:
                    chosen_match = exact_matches[0]
                elif len(exact_matches) == 0 and len(norm_matches) == 1:
                    chosen_match = norm_matches[0]

                if chosen_match is not None:
                    r_idx, cell_val = chosen_match
                    row = all_values[r_idx]
                    column_logs = []
                    for c in range(1, len(row), 2):
                        h_name = str(header_row[c]).strip() if c < len(header_row) else f"Col {(c//2)+1}"
                        c_val = str(row[c]).strip().upper()
                        c_att = c_val in ("TRUE", "CHECK", "CHECKED", "1", "YES", "☑️")
                        column_logs.append({"event": h_name if h_name else f"Col {(c//2)+1}", "attended": c_att})

                    total_events = len(column_logs)
                    attended_count = len([x for x in column_logs if x["attended"]])
                    absent_count = total_events - attended_count
                    rate_pct = round((attended_count / total_events * 100), 1) if total_events > 0 else 0.0

                    return {
                        "success": True,
                        "member_name": cell_val,
                        "tab_name": ws.title,
                        "total_events": total_events,
                        "attended_count": attended_count,
                        "absent_count": absent_count,
                        "rate_pct": rate_pct,
                                "column_logs": column_logs
                            }
            except Exception as tab_err:
                logger.warning(f"Error scanning tab {tab_name} for history: {tab_err}")

        return {"success": False, "error": f"Member '{member_name}' not found in sheet."}
    except Exception as e:
        logger.error(f"Error fetching member multi-column history: {e}")
        return {"success": False, "error": str(e)}


def sync_role_members_to_sheet(target_tab: str, members_data: List[dict]) -> dict:
    """Syncs member mapping data directly into the 'Mapping' tab in Google Sheets."""
    tab_title = str(target_tab or "Mapping").strip()
    sheet_id = config.GOOGLE_SHEET_ID
    if not sheet_id or sheet_id == "0":
        return {"success": False, "error": "Google Sheet ID is not configured."}

    client = get_gspread_client()
    if not client:
        return {"success": False, "error": "Google Sheets client failed to initialize."}

    try:
        spreadsheet = client.open_by_key(sheet_id)

        try:
            worksheet = spreadsheet.worksheet(tab_title)
        except Exception:
            logger.info(f"Tab '{tab_title}' not found. Creating new tab...")
            worksheet = spreadsheet.add_worksheet(title=tab_title, rows=1000, cols=6)
            headers = ["Discord ID", "Server Discord Name", "IGN of the Game", "Class / Role", "Status", "Last Updated"]
            worksheet.append_row(headers, value_input_option="USER_ENTERED")

        all_rows = worksheet.get_all_values()
        if not all_rows or (all_rows and all_rows[0] != ["Discord ID", "Server Discord Name", "IGN of the Game", "Class / Role", "Status", "Last Updated"]):
            headers = ["Discord ID", "Server Discord Name", "IGN of the Game", "Class / Role", "Status", "Last Updated"]
            if not all_rows:
                worksheet.append_row(headers, value_input_option="USER_ENTERED")
            else:
                worksheet.update(values=[headers], range_name="A1:F1", value_input_option="USER_ENTERED")
            all_rows = worksheet.get_all_values()

        id_to_row_idx = {}
        if all_rows:
            for idx, row in enumerate(all_rows):
                if idx == 0:
                    continue  # Skip header row
                if row and len(row) > 0 and row[0].strip():
                    id_to_row_idx[row[0].strip()] = idx + 1  # 1-indexed for gspread

        updated_count = 0
        appended_count = 0

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        new_rows = []
        updates_batch = []

        for m in members_data:
            m_id = str(m.get("user_id", "")).strip()
            if not m_id:
                continue

            ign_val = str(m.get("ign", "Unmapped")).strip()
            class_role = str(m.get("class_role", "N/A")).strip()

            has_ign = bool(ign_val and ign_val.lower() not in ("unmapped", "pending", "n/a"))
            has_role = bool(class_role and class_role.lower() not in ("n/a", "none", "unassigned", ""))

            status_val = m.get("status")
            if not status_val:
                status_val = "Mapped" if (has_ign and has_role) else "Pending"



            row_values = [
                m_id,
                sanitize_sheet_cell_text(m.get("display_name", "N/A")),
                sanitize_sheet_cell_text(ign_val),
                sanitize_sheet_cell_text(class_role),
                sanitize_sheet_cell_text(status_val),
                now_str
            ]

            if m_id in id_to_row_idx:
                r_idx = id_to_row_idx[m_id]
                cell_range = f"A{r_idx}:F{r_idx}"
                updates_batch.append({"range": cell_range, "values": [row_values]})
                updated_count += 1
            else:
                new_rows.append(row_values)
                appended_count += 1

        if updates_batch:
            worksheet.batch_update(updates_batch, value_input_option="USER_ENTERED")

        if new_rows:
            worksheet.append_rows(new_rows, value_input_option="USER_ENTERED")

        try:
            fresh_rows = worksheet.get_all_values()
            pending_matrix = [
                ["ACTION REQUIRED / ROSTER NOTICES", ""],
                ["Server Discord Name", "Reason / Status"]
            ]
            if fresh_rows and len(fresh_rows) > 1:
                for r in fresh_rows[1:]:
                    if len(r) >= 5:
                        d_name = r[1].strip()
                        ign_str = r[2].strip()
                        cls_str = r[3].strip() if len(r) > 3 else "N/A"
                        st_str = r[4].strip() if len(r) > 4 else "Pending"

                        no_i = (not ign_str or ign_str.lower() in ("unmapped", "pending", "n/a"))
                        no_r = (not cls_str or cls_str.lower() in ("n/a", "none", "", "unassigned"))

                        if st_str.lower() in ("left guild", "left server"):
                            pending_matrix.append([d_name, "🔴 Left Guild"])
                        elif st_str.lower() == "pending" or no_i or no_r:
                            if no_i and no_r:
                                reason = "❌ Missing Both (IGN & Role)"
                            elif no_i:
                                reason = "⚠️ Missing IGN"
                            else:
                                reason = "⚠️ Missing Class Role"
                            pending_matrix.append([d_name, reason])


            while len(pending_matrix) < 150:
                pending_matrix.append(["", ""])

            end_row = max(150, len(pending_matrix))
            if (
                hasattr(worksheet, "row_count")
                and isinstance(getattr(worksheet, "row_count", None), int)
                and worksheet.row_count < end_row
            ):
                try:
                    worksheet.add_rows(end_row - worksheet.row_count)
                except Exception:
                    pass

            worksheet.update(values=pending_matrix, range_name=f"H1:I{end_row}", value_input_option="USER_ENTERED")
        except Exception as p_err:
            logger.warning(f"Failed writing Pending Summary block: {p_err}")

        return {
            "success": True,
            "tab_name": tab_title,
            "updated_count": updated_count,
            "appended_count": appended_count,
            "total_processed": len(members_data)
        }

    except Exception as e:
        logger.warning(f"Note: Read-only or Office sheet mode for tab '{tab_title}': {e}")
        return {"success": False, "error": str(e)}


def get_role_tab_member_map(target_tab: str = "Mapping") -> dict:
    """Reads existing member rows from the 'Mapping' tab and returns dict of user_id -> Column C IGN."""
    tab_title = str(target_tab or "Mapping").strip()
    sheet_id = config.GOOGLE_SHEET_ID
    if not sheet_id or sheet_id == "0":
        return {"success": False, "id_to_ign": {}}

    client = get_gspread_client()
    if not client:
        return {"success": False, "id_to_ign": {}}

    try:
        spreadsheet = client.open_by_key(sheet_id)
        try:
            worksheet = spreadsheet.worksheet(tab_title)
        except Exception:
            return {"success": True, "id_to_ign": {}}

        rows = worksheet.get_all_values()
        id_to_ign = {}
        if rows and len(rows) > 1:
            for r in rows[1:]:
                if len(r) >= 3:
                    u_id = str(r[0]).strip()
                    ign_val = str(r[2]).strip()
                    if u_id and ign_val:
                        id_to_ign[u_id] = ign_val
        return {"success": True, "id_to_ign": id_to_ign}
    except Exception as e:
        logger.warning(f"Error reading role tab member map: {e}")
        return {"success": False, "id_to_ign": {}}





def get_k_grid_class_map() -> Dict[str, str]:
    """Reads IGN -> Class mappings from H2:U43 grid (Cols H-U, Rows 2-43) or DB tab (Col A -> Col B)."""
    grid_sheet_id = getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    sheet_id = config.GOOGLE_SHEET_ID or grid_sheet_id
    if not sheet_id or sheet_id == "0":
        return {}

    ign_to_class = {}

    # Try native gspread first
    client = get_gspread_client()
    if client:
        for sid in (sheet_id, grid_sheet_id):
            try:
                spreadsheet = client.open_by_key(sid)

                # 1. Try reading H2:U43 from Mapping, Line-up, or DB tabs
                for ws_name in ("Mapping", "Line-up", "Lineup", "DB"):
                    try:
                        ws = spreadsheet.worksheet(ws_name)
                        vals = ws.get("H2:U43")
                        if vals and len(vals) >= 2:
                            headers = [str(h).strip() for h in vals[0]]
                            for row in vals[1:]:
                                for col_idx, cell_val in enumerate(row):
                                    if col_idx < len(headers):
                                        c_name = headers[col_idx]
                                        ign_text = str(cell_val).strip()
                                        if ign_text and c_name and c_name.lower() in ("lord knight", "paladin", "high wizard", "sniper", "bard", "dancer", "high priest", "champion", "assassin x", "stalker", "whitesmith", "creator", "rebel", "druid"):
                                            if is_valid_member_ign(ign_text):
                                                norm_ign = normalize_ign_string(ign_text)
                                                if norm_ign:
                                                    ign_to_class[norm_ign] = c_name
                                                ign_to_class[ign_text.lower()] = c_name
                    except Exception:
                        pass

                # 2. Check DB worksheet Col A (IGN) -> Col B (CLASS)
                db_ws = None
                for w in spreadsheet.worksheets():
                    if w.title.strip().upper() == "DB":
                        db_ws = w
                        break

                if db_ws:
                    vals = db_ws.get_all_values()
                    if vals and len(vals) > 1:
                        for r in vals[1:]:
                            if len(r) >= 2:
                                ign_t = str(r[0]).strip()
                                cls_t = str(r[1]).strip()
                                if ign_t and cls_t and cls_t.lower() not in ("n/a", "none", "", "class"):
                                    norm_ign = normalize_ign_string(ign_t)
                                    if norm_ign:
                                        ign_to_class[norm_ign] = cls_t
                                    ign_to_class[ign_t.lower()] = cls_t

                if ign_to_class:
                    return ign_to_class

            except Exception as e:
                logger.info(f"gspread class map lookup for {sid} fallback to XLSX export: {e}")

    # Fallback to XLSX export parser for Office files or unauthenticated sheets
    xlsx_res = fetch_and_parse_xlsx_export(grid_sheet_id)
    if xlsx_res.get("success"):
        grids = xlsx_res.get("grids", {})
        target_grid = None
        for name, grid in grids.items():
            if "line-up" in name.lower() or "lineup" in name.lower() or name.strip().upper() == "DB":
                target_grid = grid
                break

        if not target_grid and grids:
            target_grid = list(grids.values())[0]

        # 1. Primary: Extract DB tab Col A (IGN) -> Col B (CLASS)
        db_grid = None
        for name, grid in grids.items():
            if name.strip().upper() == "DB":
                db_grid = grid
                break

        if db_grid:
            row_map = {}
            for (r_idx, c_idx), val in db_grid.items():
                if r_idx not in row_map:
                    row_map[r_idx] = {}
                row_map[r_idx][c_idx] = val

            for r_idx in sorted(row_map.keys()):
                if r_idx == 1:
                    continue  # skip header
                r_cells = row_map[r_idx]
                ign_t = str(r_cells.get(1, "")).strip()
                cls_t = str(r_cells.get(2, "")).strip()
                if ign_t and cls_t and cls_t.lower() not in ("n/a", "none", "", "class"):
                    if is_valid_member_ign(ign_t):
                        norm_ign = normalize_ign_string(ign_t)
                        if norm_ign:
                            ign_to_class[norm_ign] = cls_t
                        ign_to_class[ign_t.lower()] = cls_t

        # 2. Secondary fallback: Extract H2:U43 range (Cols 8 to 21, Rows 2 to 43) from Line-up
        lineup_grid = None
        for name, grid in grids.items():
            if "line-up" in name.lower() or "lineup" in name.lower():
                lineup_grid = grid
                break

        if lineup_grid:
            col_headers = {}
            for col_c in range(8, 22):
                h_val = str(lineup_grid.get((2, col_c), "")).strip()
                if h_val and h_val.lower() not in ("n/a", "none", ""):
                    col_headers[col_c] = h_val

            valid_classes = {
                "lord knight", "paladin", "high wizard", "sniper", "bard", "dancer",
                "high priest", "champion", "assassin x", "stalker", "whitesmith", "creator",
                "rebel", "druid"
            }

            for r_idx in range(3, 44):
                for col_c, c_name in col_headers.items():
                    if c_name.lower() in valid_classes:
                        ign_text = str(lineup_grid.get((r_idx, col_c), "")).strip()
                        if ign_text and ign_text.lower() not in ("n/a", "none", ""):
                            if is_valid_member_ign(ign_text):
                                norm_ign = normalize_ign_string(ign_text)
                                if norm_ign and norm_ign not in ign_to_class:
                                    ign_to_class[norm_ign] = c_name
                                if ign_text.lower() not in ign_to_class:
                                    ign_to_class[ign_text.lower()] = c_name

    return ign_to_class





def get_full_sheet_member_db(custom_sheet_id: str = None) -> Dict[str, dict]:
    """
    Reads the full DB tab from Master Roster spreadsheet:
    Col A (1): IGN
    Col B (2): CLASS
    Col C (3): GEAR RATING
    Col D (4): BUILD
    Col E (5): TITLE
    Col F (6): DISCORD
    Col G (7): ROLE
    Col H (8): HP
    Col I (9): BASE ATK
    Col J (10): BASE MATK
    Col K (11): DEF
    Col L (12): MDEF
    Col M (13): PDMG BONUS
    Col N (14): MDMG BONUS
    Col O (15): PATK %
    Col P (16): MATK%
    """
    grid_sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    members_db = {}

    # 1. Try native gspread API first (instant for native Google Sheets)
    client = get_gspread_client()
    if client:
        try:
            sh = client.open_by_key(grid_sheet_id)
            db_ws = None
            for ws in sh.worksheets():
                if ws.title.strip().upper() == "DB":
                    db_ws = ws
                    break
            if db_ws:
                all_vals = db_ws.get_all_values()
                if all_vals and len(all_vals) > 1:
                    for row_idx, r_cells in enumerate(all_vals[1:], start=2):
                        if len(r_cells) >= 2:
                            ign = str(r_cells[0]).strip()
                            cls_name = str(r_cells[1]).strip()
                            gear = str(r_cells[2]).strip() if len(r_cells) > 2 else ""
                            build = str(r_cells[3]).strip() if len(r_cells) > 3 else ""
                            title = str(r_cells[4]).strip() if len(r_cells) > 4 else ""
                            role = str(r_cells[6]).strip() if len(r_cells) > 6 else ""

                            hp = safe_int_stat(r_cells[7]) if len(r_cells) > 7 else 0
                            base_atk = safe_int_stat(r_cells[8]) if len(r_cells) > 8 else 0
                            base_matk = safe_int_stat(r_cells[9]) if len(r_cells) > 9 else 0
                            p_def = safe_int_stat(r_cells[10]) if len(r_cells) > 10 else 0
                            m_def = safe_int_stat(r_cells[11]) if len(r_cells) > 11 else 0
                            pdmg_bonus = safe_float_stat(r_cells[12], is_percentage=True) if len(r_cells) > 12 else 0.0
                            mdmg_bonus = safe_float_stat(r_cells[13], is_percentage=True) if len(r_cells) > 13 else 0.0
                            patk_percent = safe_float_stat(r_cells[14], is_percentage=True) if len(r_cells) > 14 else 0.0
                            matk_percent = safe_float_stat(r_cells[15], is_percentage=True) if len(r_cells) > 15 else 0.0

                            # Secondary PvP Combat Stats (Cols Q..Y / indices 16..24)
                            demi_human_dmg = safe_float_stat(r_cells[16], is_percentage=True) if len(r_cells) > 16 else 0.0
                            medium_dmg = safe_float_stat(r_cells[17], is_percentage=True) if len(r_cells) > 17 else 0.0
                            reduction_druid = safe_float_stat(r_cells[18], is_percentage=True) if len(r_cells) > 18 else 0.0
                            reduction_merchant = safe_float_stat(r_cells[19], is_percentage=True) if len(r_cells) > 19 else 0.0
                            reduction_mage = safe_float_stat(r_cells[20], is_percentage=True) if len(r_cells) > 20 else 0.0
                            pdmg_reduction = safe_float_stat(r_cells[21], is_percentage=True) if len(r_cells) > 21 else 0.0
                            mdmg_reduction = safe_float_stat(r_cells[22], is_percentage=True) if len(r_cells) > 22 else 0.0
                            medium_reduction = safe_float_stat(r_cells[23], is_percentage=True) if len(r_cells) > 23 else 0.0
                            demi_human_reduction = safe_float_stat(r_cells[24], is_percentage=True) if len(r_cells) > 24 else 0.0

                            # Equipment Enhancements (Cols Z, AA, AB / indices 25, 26, 27)
                            wep_str, wep_int = safe_enhancement_stat(r_cells[25] if len(r_cells) > 25 else "")
                            acce_str, acce_int = safe_enhancement_stat(r_cells[26] if len(r_cells) > 26 else "")
                            arm_str, arm_int = safe_enhancement_stat(r_cells[27] if len(r_cells) > 27 else "")

                            if ign and is_valid_member_ign(ign) and cls_name and cls_name.lower() not in ("n/a", "none", "", "class"):
                                norm_ign = normalize_ign_string(ign)
                                is_magic = any(m in cls_name.lower() for m in ("wizard", "mage", "warlock", "priest", "acolyte", "sage", "professor"))
                                info = {
                                    "row": row_idx,
                                    "ign": ign,
                                    "class": cls_name,
                                    "gear": gear,
                                    "gear_rating": safe_int_stat(gear),
                                    "build": build,
                                    "title": title,
                                    "role": role,
                                    "hp": hp,
                                    "base_atk": base_atk,
                                    "base_matk": base_matk,
                                    "p_def": p_def,
                                    "m_def": m_def,
                                    "pdmg_bonus": pdmg_bonus,
                                    "mdmg_bonus": mdmg_bonus,
                                    "patk_percent": patk_percent,
                                    "matk_percent": matk_percent,
                                    "demi_human_dmg": demi_human_dmg,
                                    "medium_dmg": medium_dmg,
                                    "reduction_druid": reduction_druid,
                                    "reduction_merchant": reduction_merchant,
                                    "reduction_mage": reduction_mage,
                                    "pdmg_reduction": pdmg_reduction,
                                    "mdmg_reduction": mdmg_reduction,
                                    "medium_reduction": medium_reduction,
                                    "demi_human_reduction": demi_human_reduction,
                                    "enhancement_weapon": wep_str or (str(wep_int) if wep_int > 0 else ""),
                                    "enhancement_weapon_int": wep_int,
                                    "enhancement_accessories": acce_str or (str(acce_int) if acce_int > 0 else ""),
                                    "enhancement_accessories_int": acce_int,
                                    "enhancement_armor": arm_str or (str(arm_int) if arm_int > 0 else ""),
                                    "enhancement_armor_int": arm_int,
                                    # Backward-compatibility aliases
                                    "dmg_bonus": mdmg_bonus if is_magic else (pdmg_bonus if pdmg_bonus > 0 else mdmg_bonus),
                                    "atk_matk_percent": matk_percent if is_magic else (patk_percent if patk_percent > 0 else matk_percent),
                                    "has_ultimate": (str(r_cells[28]).strip().upper() in ("TRUE", "YES", "1")) if len(r_cells) > 28 else False
                                }
                                if norm_ign:
                                    members_db[norm_ign] = info
                                members_db[ign.lower()] = info
                    if members_db:
                        return members_db
        except Exception as e:
            logger.info(f"gspread native DB lookup fallback to XLSX: {e}")

    # 2. Fallback to XLSX export parser
    xlsx_res = fetch_and_parse_xlsx_export(grid_sheet_id)
    if not xlsx_res.get("success"):
        return members_db

    grids = xlsx_res.get("grids", {})
    db_grid = None
    for name, grid in grids.items():
        if name.strip().upper() == "DB":
            db_grid = grid
            break

    if not db_grid and grids:
        db_grid = list(grids.values())[0]

    if db_grid:
        row_map = {}
        for (r_idx, c_idx), val in db_grid.items():
            if r_idx not in row_map:
                row_map[r_idx] = {}
            row_map[r_idx][c_idx] = val

        for r_idx in sorted(row_map.keys()):
            if r_idx == 1:
                continue  # Skip header
            r_cells = row_map[r_idx]
            ign = str(r_cells.get(1, "")).strip()
            cls_name = str(r_cells.get(2, "")).strip()
            gear = str(r_cells.get(3, "")).strip()
            build = str(r_cells.get(4, "")).strip()
            title = str(r_cells.get(5, "")).strip()
            role = str(r_cells.get(7, "")).strip()

            hp = safe_int_stat(r_cells.get(8))
            base_atk = safe_int_stat(r_cells.get(9))
            base_matk = safe_int_stat(r_cells.get(10))
            p_def = safe_int_stat(r_cells.get(11))
            m_def = safe_int_stat(r_cells.get(12))
            pdmg_bonus = safe_float_stat(r_cells.get(13), is_percentage=True)
            mdmg_bonus = safe_float_stat(r_cells.get(14), is_percentage=True)
            patk_percent = safe_float_stat(r_cells.get(15), is_percentage=True)
            matk_percent = safe_float_stat(r_cells.get(16), is_percentage=True)

            # Secondary PvP Combat Stats (Cols 17..25)
            demi_human_dmg = safe_float_stat(r_cells.get(17), is_percentage=True)
            medium_dmg = safe_float_stat(r_cells.get(18), is_percentage=True)
            reduction_druid = safe_float_stat(r_cells.get(19), is_percentage=True)
            reduction_merchant = safe_float_stat(r_cells.get(20), is_percentage=True)
            reduction_mage = safe_float_stat(r_cells.get(21), is_percentage=True)
            pdmg_reduction = safe_float_stat(r_cells.get(22), is_percentage=True)
            mdmg_reduction = safe_float_stat(r_cells.get(23), is_percentage=True)
            medium_reduction = safe_float_stat(r_cells.get(24), is_percentage=True)
            demi_human_reduction = safe_float_stat(r_cells.get(25), is_percentage=True)

            # Enhancements (Cols 26..28)
            wep_str, wep_int = safe_enhancement_stat(r_cells.get(26))
            acce_str, acce_int = safe_enhancement_stat(r_cells.get(27))
            arm_str, arm_int = safe_enhancement_stat(r_cells.get(28))

            if ign and is_valid_member_ign(ign) and cls_name and cls_name.lower() not in ("n/a", "none", "", "class"):
                norm_ign = normalize_ign_string(ign)
                is_magic = any(m in cls_name.lower() for m in ("wizard", "mage", "warlock", "priest", "acolyte", "sage", "professor"))
                info = {
                    "ign": ign,
                    "class": cls_name,
                    "gear": gear,
                    "gear_rating": safe_int_stat(gear),
                    "build": build,
                    "title": title,
                    "role": role,
                    "hp": hp,
                    "base_atk": base_atk,
                    "base_matk": base_matk,
                    "p_def": p_def,
                    "m_def": m_def,
                    "pdmg_bonus": pdmg_bonus,
                    "mdmg_bonus": mdmg_bonus,
                    "patk_percent": patk_percent,
                    "matk_percent": matk_percent,
                    "demi_human_dmg": demi_human_dmg,
                    "medium_dmg": medium_dmg,
                    "reduction_druid": reduction_druid,
                    "reduction_merchant": reduction_merchant,
                    "reduction_mage": reduction_mage,
                    "pdmg_reduction": pdmg_reduction,
                    "mdmg_reduction": mdmg_reduction,
                    "medium_reduction": medium_reduction,
                    "demi_human_reduction": demi_human_reduction,
                    "enhancement_weapon": wep_str or (str(wep_int) if wep_int > 0 else ""),
                    "enhancement_weapon_int": wep_int,
                    "enhancement_accessories": acce_str or (str(acce_int) if acce_int > 0 else ""),
                    "enhancement_accessories_int": acce_int,
                    "enhancement_armor": arm_str or (str(arm_int) if arm_int > 0 else ""),
                    "enhancement_armor_int": arm_int,
                    # Backward-compatibility aliases
                    "dmg_bonus": mdmg_bonus if is_magic else (pdmg_bonus if pdmg_bonus > 0 else mdmg_bonus),
                    "atk_matk_percent": matk_percent if is_magic else (patk_percent if patk_percent > 0 else matk_percent)
                }
                if norm_ign:
                    members_db[norm_ign] = info
                members_db[ign.lower()] = info
        return members_db


_SHEET_MAPPING_CACHE: Dict[str, dict] = {}
_SHEET_MAPPING_CACHE_TS: float = 0.0
_SHEET_MAPPING_CACHE_BY_ID: Dict[str, Dict[str, Any]] = {}

_INACTIVE_MAPPING_STATUSES = frozenset({
    "inactive", "retired", "removed", "deleted", "unmapped", "kicked", "left", "banned"
})


def clear_sheet_mapping_cache():
    """Clears the in-memory Mapping tab cache in both sheets and sheets_engine."""
    global _SHEET_MAPPING_CACHE, _SHEET_MAPPING_CACHE_TS, _SHEET_MAPPING_CACHE_BY_ID
    _SHEET_MAPPING_CACHE = {}
    _SHEET_MAPPING_CACHE_TS = 0.0
    _SHEET_MAPPING_CACHE_BY_ID = {}
    try:
        from services.sheets_engine import client as _se_client
        _se_client.clear_sheet_mapping_cache()
    except Exception:
        pass


def get_sheet_mapping_members(custom_sheet_id: str = None, force_refresh: bool = False) -> Dict[str, dict]:
    """
    Reads the 'Mapping' tab from Attendance spreadsheet:
    Col A: Discord ID
    Col B: Discord Server Name
    Col C: Character IGN
    Col D: Class / Role
    Col E: Status (optional; skips Inactive/Retired/Removed/Deleted/Unmapped rows)

    Returns a dictionary keyed by:
      - str(discord_id)
      - ign.lower()
      - normalize_ign_string(ign)
    Value:
      {'user_id': discord_id, 'discord_name': dname, 'ign': ign, 'class': cls_name}
    Cached in-memory for 5 minutes (300 seconds), scoped by sheet_id (B05-F07).
    """
    global _SHEET_MAPPING_CACHE, _SHEET_MAPPING_CACHE_TS, _SHEET_MAPPING_CACHE_BY_ID
    sheet_id = custom_sheet_id or getattr(config, "GOOGLE_SHEET_ID", "1uArTLErOlWqydv_so6VEw-jjMBPSwmIJ-NOLPsv-Ff4")
    cache_key = str(sheet_id or "default")
    now = time.time()

    cached_entry = _SHEET_MAPPING_CACHE_BY_ID.get(cache_key)
    if not force_refresh and cached_entry is not None and (now - cached_entry.get("ts", 0.0) < 300):
        return cached_entry["data"]

    client = get_gspread_client()
    if not client:
        return cached_entry["data"] if cached_entry is not None else {}

    try:
        sh = client.open_by_key(sheet_id)
        ws_map = None
        for ws in sh.worksheets():
            if ws.title.strip().lower() == "mapping":
                ws_map = ws
                break
        if not ws_map:
            logger.warning("Mapping tab not found in attendance sheet.")
            return cached_entry["data"] if cached_entry is not None else {}

        mapping_rows = ws_map.get_all_values()
        if not mapping_rows or len(mapping_rows) <= 1:
            _SHEET_MAPPING_CACHE_BY_ID[cache_key] = {"data": {}, "ts": now}
            if custom_sheet_id is None:
                _SHEET_MAPPING_CACHE = {}
                _SHEET_MAPPING_CACHE_TS = now
            return {}

        result = {}
        for r in mapping_rows[1:]:
            if len(r) >= 4:
                status_col = str(r[4]).strip().lower() if len(r) >= 5 else ""
                if status_col in _INACTIVE_MAPPING_STATUSES:
                    continue
                uid = str(r[0]).strip()
                dname = str(r[1]).strip()
                ign = str(r[2]).strip()
                cls_name = str(r[3]).strip()
                if not ign or ign.lower() in ("unmapped", "pending", "n/a", "none", "null"):
                    continue
                if cls_name and cls_name.lower() not in ("n/a", "none", "adventurer", "null", ""):
                    entry = {
                        "user_id": uid,
                        "discord_name": dname,
                        "ign": ign,
                        "class": cls_name
                    }
                    if uid:
                        result[uid] = entry
                    if ign:
                        result[ign.lower()] = entry
                        norm = normalize_ign_string(ign)
                        if norm and norm not in result:
                            result[norm] = entry

        _SHEET_MAPPING_CACHE_BY_ID[cache_key] = {"data": result, "ts": now}
        _SHEET_MAPPING_CACHE = result
        _SHEET_MAPPING_CACHE_TS = now
        return result
    except Exception as e:
        logger.error(f"Error loading Mapping tab from Google Sheets: {e}", exc_info=True)
        return cached_entry["data"] if cached_entry is not None else {}


def sync_all_member_names_from_sheet(custom_sheet_id: str = None) -> dict:
    """
    Scans the Google Sheets 'Mapping' tab and synchronizes any name changes into the SQL database.
    Compares Google Sheet IGN against SQL applications and member_profiles tables.
    Updates applications, member_profiles, and guild_settings via database.sync_member_name_change.
    Returns summary: {'total_checked': int, 'synced_count': int, 'changes': list, 'errors': list}
    """
    sheet_id = custom_sheet_id or getattr(config, "GOOGLE_SHEET_ID", "1uArTLErOlWqydv_so6VEw-jjMBPSwmIJ-NOLPsv-Ff4")
    client = get_gspread_client()
    res = {
        "total_checked": 0,
        "synced_count": 0,
        "changes": [],
        "errors": []
    }
    if not client:
        res["errors"].append("Google Sheets client unavailable (missing credentials).")
        return res

    try:
        sh = client.open_by_key(sheet_id)
        ws_map = None
        for ws in sh.worksheets():
            if ws.title.strip().lower() == "mapping":
                ws_map = ws
                break
        if not ws_map:
            res["errors"].append("Mapping tab not found in attendance spreadsheet.")
            return res

        rows = ws_map.get_all_values()
        if not rows or len(rows) <= 1:
            return res

        # Fetch all approved members from applications table
        db_members = database.get_all_approved_members() or []
        db_by_id = {str(m.get("user_id")): m for m in db_members if m.get("user_id")}

        invalid_igns = {"", "unmapped", "pending", "n/a", "-", "none", "null"}

        for idx, row in enumerate(rows[1:], start=2):
            if len(row) < 3:
                continue

            uid_str = str(row[0]).strip()
            if not uid_str.isdigit() or len(uid_str) < 15:
                continue

            user_id = int(uid_str)
            dname = str(row[1]).strip() if len(row) > 1 else ""
            sheet_ign = clean_pilot_name(str(row[2]).strip())

            if not sheet_ign or sheet_ign.lower() in invalid_igns:
                continue

            res["total_checked"] += 1
            db_m = db_by_id.get(uid_str)

            if db_m:
                db_ign = (db_m.get("ign") or "").strip()
                if db_ign and db_ign.strip() != sheet_ign:
                    # Name change detected!
                    database.sync_member_name_change(user_id=user_id, new_ign=sheet_ign, old_ign=db_ign)
                    res["changes"].append({
                        "user_id": user_id,
                        "old_ign": db_ign,
                        "new_ign": sheet_ign,
                        "discord_name": dname
                    })
                    res["synced_count"] += 1
            else:
                # User mapped in Google Sheets but not yet registered in applications
                database.register_member_ign(user_id=user_id, ign=sheet_ign, username=dname)
                res["changes"].append({
                    "user_id": user_id,
                    "old_ign": "None (New Entry)",
                    "new_ign": sheet_ign,
                    "discord_name": dname
                })
                res["synced_count"] += 1

        # Clear in-memory mapping cache so callers get fresh data
        clear_sheet_mapping_cache()

    except Exception as e:
        logger.error(f"Error syncing member names from sheet: {e}", exc_info=True)
        res["errors"].append(str(e))

    return res


def _resolve_unique_row_index(rows: list, ign: str, *, skip_header: bool = True) -> tuple[int, str]:
    """
    Two-pass unique row resolver (B05-F06):
      Pass 1: Exact case-insensitive match on raw or clean_pilot_name(col A).
      Pass 2: Normalized alphanumeric match via normalize_ign_string(col A).
    Rejects ambiguous multi-row matches in either pass by returning (-1, "").
    Returns (0-based row index in `rows`, matched clean IGN string).
    """
    if not ign or not rows:
        return -1, ""
    raw_target = str(ign).strip().lower()
    clean_target = clean_pilot_name(ign).strip().lower()
    norm_target = normalize_ign_string(clean_target or raw_target)
    if not raw_target and not clean_target:
        return -1, ""

    exact_matches: List[tuple[int, str]] = []
    norm_matches: List[tuple[int, str]] = []
    start_idx = 1 if skip_header else 0

    for idx in range(start_idx, len(rows)):
        row = rows[idx]
        if not row or not str(row[0]).strip():
            continue
        raw_cell = str(row[0]).strip()
        clean_cell = clean_pilot_name(raw_cell).strip()
        if not clean_cell:
            continue
        if raw_cell.lower() == raw_target or clean_cell.lower() == clean_target:
            exact_matches.append((idx, clean_cell))
        elif norm_target and normalize_ign_string(clean_cell) == norm_target:
            norm_matches.append((idx, clean_cell))

    if len(exact_matches) == 1:
        return exact_matches[0]
    if len(exact_matches) > 1:
        logger.warning(f"Ambiguous duplicate exact row matches for IGN '{ign}' ({len(exact_matches)} rows).")
        return -1, ""
    if len(norm_matches) == 1:
        return norm_matches[0]
    if len(norm_matches) > 1:
        logger.warning(f"Ambiguous normalized row collision for IGN '{ign}' ({len(norm_matches)} rows).")
    return -1, ""


def find_db_member_row(all_vals: list, ign: str, custom_sheet_id: str = None) -> int:
    """
    Finds 1-indexed row index in DB tab for a member IGN.
    Tries:
    1. Two-pass unique exact then unique normalized match on Col A (B05-F06).
    2. Dynamic SQLite previous_ign / alias resolution with fetch_all=True and ambiguity check (B05-F05).
    3. Sheet Mapping tab resolution (discord_name / alias -> active IGN).
    """
    if not ign or not all_vals:
        return -1

    # 1 & 2. Exact match first, then unique normalized match
    direct_idx, _ = _resolve_unique_row_index(all_vals, ign, skip_header=True)
    if direct_idx != -1:
        return direct_idx + 1

    # If direct resolution failed because of an exact or normalized collision on `ign` itself, do not fall through
    raw_target = str(ign).strip().lower()
    clean_target = clean_pilot_name(ign).strip().lower()
    norm_target = normalize_ign_string(clean_target or raw_target)
    direct_candidates = [
        idx for idx in range(1, len(all_vals))
        if all_vals[idx] and str(all_vals[idx][0]).strip() and (
            str(all_vals[idx][0]).strip().lower() == raw_target
            or clean_pilot_name(str(all_vals[idx][0]).strip()).strip().lower() == clean_target
            or (norm_target and normalize_ign_string(clean_pilot_name(str(all_vals[idx][0]).strip())) == norm_target)
        )
    ]
    if len(direct_candidates) > 1:
        return -1

    ign_clean = clean_target or raw_target

    # 3. Dynamic Alias / Previous IGN lookup from SQLite (B05-F05: pass fetch_all=True)
    try:
        import database
        alias_rows = database.execute_query(
            "SELECT ign, previous_ign FROM applications WHERE previous_ign IS NOT NULL AND previous_ign != '' "
            "UNION "
            "SELECT ign, previous_ign FROM member_profiles WHERE previous_ign IS NOT NULL AND previous_ign != ''",
            fetch_all=True,
        ) or []
        if isinstance(alias_rows, dict):
            alias_rows = [alias_rows]
        possible_igns = set()
        for r in alias_rows:
            if not isinstance(r, dict):
                continue
            cur_i = clean_pilot_name(r.get("ign") or "").strip().lower()
            prev_i = clean_pilot_name(r.get("previous_ign") or "").strip().lower()
            if ign_clean == prev_i and cur_i:
                possible_igns.add(cur_i)
            elif ign_clean == cur_i and prev_i:
                possible_igns.add(prev_i)

        matched_alias_rows = set()
        for p_ign in sorted(possible_igns):
            a_idx, _ = _resolve_unique_row_index(all_vals, p_ign, skip_header=True)
            if a_idx != -1:
                matched_alias_rows.add(a_idx + 1)

        if len(matched_alias_rows) == 1:
            resolved_row = next(iter(matched_alias_rows))
            logger.info(f"Resolved member '{ign}' to DB tab row {resolved_row} via alias history.")
            return resolved_row
        elif len(matched_alias_rows) > 1:
            logger.warning(f"Ambiguous alias history for '{ign}' matched multiple DB rows: {sorted(matched_alias_rows)}")
            return -1
    except Exception as e_alias:
        logger.debug(f"Alias resolution error in find_db_member_row: {e_alias}")

    # 4. Sheet Mapping tab resolution (discord_name / alias -> active IGN)
    try:
        mapping = get_sheet_mapping_members(custom_sheet_id=custom_sheet_id)
        map_match = mapping.get(ign_clean) or (mapping.get(norm_target) if norm_target else None)
        if map_match and map_match.get("ign"):
            m_idx, _ = _resolve_unique_row_index(all_vals, map_match["ign"], skip_header=True)
            if m_idx != -1:
                logger.info(f"Resolved member '{ign}' to DB tab row {m_idx + 1} via Mapping tab.")
                return m_idx + 1
    except Exception as e_map:
        logger.debug(f"Mapping tab lookup error in find_db_member_row: {e_map}")

    return -1


COALESCED_STATS_KEYS = (
    "hp",
    "base_atk",
    "base_matk",
    "p_def",
    "def",
    "m_def",
    "mdef",
    "pdmg_bonus",
    "mdmg_bonus",
    "dmg_bonus",
    "patk_percent",
    "atk_percent",
    "matk_percent",
    "atk_matk_percent",
    "gear_rating",
    "gear",
    "title",
    "role",
    "enhancement_weapon",
    "enh_weapon",
    "enhancement_accessories",
    "enh_accessories",
    "enhancement_armor",
    "enh_armor",
    "demi_human_dmg",
    "medium_dmg",
    "reduction_druid",
    "reduction_merchant",
    "reduction_mage",
    "pdmg_reduction",
    "mdmg_reduction",
    "medium_reduction",
    "demi_human_reduction",
)

SECONDARY_PVP_MODIFIER_COLUMNS = (
    ("demi_human_dmg", "Q"),
    ("medium_dmg", "R"),
    ("reduction_druid", "S"),
    ("reduction_merchant", "T"),
    ("reduction_mage", "U"),
    ("pdmg_reduction", "V"),
    ("mdmg_reduction", "W"),
    ("medium_reduction", "X"),
    ("demi_human_reduction", "Y"),
)


def _lookup_explicit_stat(stats: dict, *keys: str) -> tuple[bool, Any]:
    """Returns (is_explicitly_provided, value) ignoring None and empty-string omissions."""
    for key in keys:
        if key in stats:
            val = stats[key]
            if val is not None and val != "":
                return True, val
    return False, None


def _format_sheet_percentage(val: Any) -> Optional[str]:
    """Formats numeric or string percentage inputs as 'X.XX%', returning None for invalid/empty inputs."""
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return f"{float(val):.2f}%"
    s = str(val).strip()
    if not s:
        return None
    raw_num = s[:-1].strip() if s.endswith("%") else s
    try:
        return f"{float(raw_num):.2f}%"
    except (ValueError, TypeError):
        return None


def _is_zero_percentage_str(pct_str: Optional[str]) -> bool:
    if not pct_str:
        return False
    try:
        return float(pct_str.rstrip("%").strip()) == 0.0
    except (ValueError, TypeError):
        return False


def _canonicalize_sheet_class(new_class: Any) -> str:
    """Normalizes user/OCR class names to canonical DB Column B class labels."""
    class_clean = str(new_class or "").strip()
    if not class_clean:
        return ""
    c_lower = class_clean.lower()
    canonical_classes = {
        "lord knight": "Lord Knight",
        "lk": "Lord Knight",
        "paladin": "Paladin",
        "high wizard": "High Wizard",
        "hw": "High Wizard",
        "wizard": "High Wizard",
        "druid": "Druid",
        "high priest": "High Priest",
        "hp": "High Priest",
        "priest": "High Priest",
        "champion": "Champion",
        "whitesmith": "Whitesmith",
        "ws": "Whitesmith",
        "creator": "Creator",
        "alchemist": "Creator",
        "sniper": "Sniper",
        "hunter": "Sniper",
        "bard": "Bard",
        "clown": "Bard",
        "dancer": "Dancer",
        "gypsy": "Dancer",
        "assassin x": "Assassin X",
        "assassin cross": "Assassin X",
        "sinx": "Assassin X",
        "rebel": "Rebel",
        "gunslinger": "Rebel",
        "professor": "Professor",
        "sage": "Professor",
        "sorcerer": "Professor",
        "stalker": "Stalker",
        "rogue": "Stalker",
        "shadow chaser": "Stalker",
    }
    if c_lower in canonical_classes:
        return canonical_classes[c_lower]
    words = c_lower.split()
    for k, v in canonical_classes.items():
        if k in words:
            return v
    return class_clean.title()


def _parse_card_census_choice(choice: Any) -> Optional[List[bool]]:
    """Maps weapon card census choice strings to DB Columns AE:AH boolean checkboxes."""
    if choice is None:
        return None
    choice_clean = str(choice).strip().lower()
    if choice_clean == "both":
        return [True, True, True, False]
    if choice_clean in ("hydra", "hydra card"):
        return [True, False, False, False]
    if choice_clean in ("skel_worker", "skel worker", "skel"):
        return [False, True, False, False]
    if choice_clean in ("none", "neither"):
        return [False, False, False, True]
    return None


def _build_member_stats_cell_updates(stats: dict, target_row_idx: int) -> List[Dict[str, Any]]:
    """
    Builds DB-tab cell range updates for combat stats (H:L), percentage bonuses (M:P),
    secondary PvP modifiers (Q:Y), gear rating (C), title (E), role (G), and enhancements (Z:AB).

    Preserves deliberate omission semantics:
    - `None` and `""` always omit updating that column.
    - Full AI-Vision OCR payloads (`model_used` or `is_refine_screen` present) omit `0`/`0.0` defaults
      from unscanned sub-screens unless `allow_zero_reset=True`.
    - Multi-field core combat modal bundles (3+ core combat fields with at least one positive value)
      omit `0` on unpopulated counterpart fields (e.g. `base_matk=0` on physical builds) unless `allow_zero_reset=True`.
    - Explicit targeted updates and zero-resets (`0`, `0.0`, `"0"`, `"0%"`) write exact zero values.
    """
    if not isinstance(stats, dict) or not stats:
        return []

    is_ocr_payload = bool("model_used" in stats or "is_refine_screen" in stats)
    allow_zero_reset = bool(stats.get("allow_zero_reset"))
    omit_zero_pct = is_ocr_payload and not allow_zero_reset

    core_specs = (
        (("hp",), "H"),
        (("base_atk", "patk"), "I"),
        (("base_matk", "matk"), "J"),
        (("p_def", "def", "defense"), "K"),
        (("m_def", "mdef", "magicDefense"), "L"),
    )
    present_core: List[tuple[str, Any, int]] = []
    for aliases, col_ltr in core_specs:
        has_val, raw_val = _lookup_explicit_stat(stats, *aliases)
        if has_val and not isinstance(raw_val, bool):
            raw_str = str(raw_val).replace(",", "").replace("+", "").rstrip("%").strip()
            try:
                float(raw_str)
            except (ValueError, TypeError):
                continue
            present_core.append((col_ltr, raw_val, safe_int_stat(raw_val)))

    is_partial_modal_bundle = (
        len(present_core) >= 3
        and any(parsed > 0 for _, _, parsed in present_core)
        and not allow_zero_reset
    )
    omit_zero_int = (is_ocr_payload or is_partial_modal_bundle) and not allow_zero_reset

    updates: List[Dict[str, Any]] = []

    # 1. Core Combat Stats (Cols H..L)
    for col_ltr, _raw_val, parsed_int in present_core:
        if parsed_int < 0:
            continue
        if parsed_int == 0 and omit_zero_int:
            continue
        updates.append({"range": f"{col_ltr}{target_row_idx}", "values": [[parsed_int]]})

    # 2. Primary Percentage Bonuses (Cols M..P) — decoupled from H..L combat updates (B05-F03)
    cls_name = str(stats.get("class") or "").lower()
    is_magic = any(
        m in cls_name
        for m in ("wizard", "mage", "warlock", "priest", "acolyte", "sage", "professor", "druid")
    )
    is_hybrid = any(
        h in cls_name
        for h in ("assassin", "sinx", "paladin", "crusader", "lord knight", "knight", "stalker", "creator", "alchemist")
    )

    has_pdmg, raw_pdmg = _lookup_explicit_stat(stats, "pdmg_bonus", "physicalDamageBonus")
    has_mdmg, raw_mdmg = _lookup_explicit_stat(stats, "mdmg_bonus", "magicDamageBonus")
    has_patk, raw_patk = _lookup_explicit_stat(stats, "patk_percent", "atk_percent", "physicalAttackPercent")
    has_matk, raw_matk = _lookup_explicit_stat(stats, "matk_percent", "magicAttackPercent")

    pdmg_str = _format_sheet_percentage(raw_pdmg) if has_pdmg else None
    mdmg_str = _format_sheet_percentage(raw_mdmg) if has_mdmg else None
    patk_str = _format_sheet_percentage(raw_patk) if has_patk else None
    matk_str = _format_sheet_percentage(raw_matk) if has_matk else None

    # Legacy single-value fallbacks ONLY when legacy key is explicitly provided
    if not has_pdmg and not has_mdmg:
        has_legacy_dmg, raw_legacy_dmg = _lookup_explicit_stat(stats, "dmg_bonus")
        if has_legacy_dmg:
            legacy_dmg_str = _format_sheet_percentage(raw_legacy_dmg)
            if legacy_dmg_str is not None and not (omit_zero_pct and _is_zero_percentage_str(legacy_dmg_str)):
                if is_magic:
                    mdmg_str = legacy_dmg_str
                    pdmg_str = "0.00%"
                elif is_hybrid:
                    pdmg_str = legacy_dmg_str
                else:
                    pdmg_str = legacy_dmg_str
                    mdmg_str = "0.00%"

    if not has_patk and not has_matk:
        has_legacy_pct, raw_legacy_pct = _lookup_explicit_stat(stats, "atk_matk_percent")
        if has_legacy_pct:
            legacy_pct_str = _format_sheet_percentage(raw_legacy_pct)
            if legacy_pct_str is not None and not (omit_zero_pct and _is_zero_percentage_str(legacy_pct_str)):
                if is_magic:
                    matk_str = legacy_pct_str
                    patk_str = "0.00%"
                elif is_hybrid:
                    patk_str = legacy_pct_str
                else:
                    patk_str = legacy_pct_str
                    matk_str = "0.00%"

    for pct_str, was_explicit, col_ltr in (
        (pdmg_str, has_pdmg, "M"),
        (mdmg_str, has_mdmg, "N"),
        (patk_str, has_patk, "O"),
        (matk_str, has_matk, "P"),
    ):
        if pct_str is None:
            continue
        if was_explicit and omit_zero_pct and _is_zero_percentage_str(pct_str):
            continue
        updates.append({"range": f"{col_ltr}{target_row_idx}", "values": [[pct_str]]})

    # 3. Role update (Col G)
    has_role, raw_role = _lookup_explicit_stat(stats, "role")
    if has_role:
        role_clean = str(raw_role).strip().upper()
        if role_clean in ("DPS", "UTILITY"):
            updates.append({"range": f"G{target_row_idx}", "values": [[role_clean]]})

    # 4. Gear Rating update (Col C)
    has_gear, gear_val = _lookup_explicit_stat(stats, "gear_rating", "gearRating", "gear", "score")
    if has_gear and not isinstance(gear_val, bool):
        try:
            gear_int = int(float(str(gear_val).replace(",", "").strip()))
            if gear_int > 0 or (gear_int == 0 and not omit_zero_int):
                updates.append({"range": f"C{target_row_idx}", "values": [[gear_int]]})
        except (ValueError, TypeError):
            pass

    # 5. Title update (Col E) — strictly whitelist-validated against DB!D154:D178
    has_title, title_val = _lookup_explicit_stat(stats, "title")
    if has_title:
        valid_title = sanitize_title(title_val)
        if valid_title:
            updates.append({"range": f"E{target_row_idx}", "values": [[valid_title]]})

    # 6. Enhancements (Cols Z, AA, AB) — supports both enhancement_* and enh_* aliases + explicit 0
    enh_specs = (
        (("enhancement_weapon", "enh_weapon"), "Z", True),
        (("enhancement_accessories", "enh_accessories"), "AA", False),
        (("enhancement_armor", "enh_armor"), "AB", False),
    )
    for aliases, col_ltr, cast_digit_to_int in enh_specs:
        has_enh, enh_val = _lookup_explicit_stat(stats, *aliases)
        if not has_enh or isinstance(enh_val, bool):
            continue
        raw_enh_str = str(enh_val).strip()
        if raw_enh_str in ("0", "0.0"):
            if not omit_zero_int:
                zero_cell: Any = 0 if cast_digit_to_int else "0"
                updates.append({"range": f"{col_ltr}{target_row_idx}", "values": [[zero_cell]]})
            continue
        enh_str = format_enhancement_for_sheet(enh_val)
        if enh_str:
            val_to_write: Any = int(enh_str) if (cast_digit_to_int and enh_str.isdigit()) else enh_str
            updates.append({"range": f"{col_ltr}{target_row_idx}", "values": [[val_to_write]]})

    # 7. Secondary PvP Modifiers & Reductions (Cols Q..Y / 17..25)
    sec_aliases = {
        "demi_human_dmg": ("demi_human_dmg", "demiHumanDamage"),
        "medium_dmg": ("medium_dmg", "mediumDamage"),
        "reduction_druid": ("reduction_druid", "dmgRedDruid"),
        "reduction_merchant": ("reduction_merchant", "dmgRedMerch"),
        "reduction_mage": ("reduction_mage", "dmgRedMage"),
        "pdmg_reduction": ("pdmg_reduction", "physicalDamageReduction"),
        "mdmg_reduction": ("mdmg_reduction", "magicDamageReduction"),
        "medium_reduction": ("medium_reduction", "mediumReduction"),
        "demi_human_reduction": ("demi_human_reduction", "demiHumanReduction"),
    }
    for stat_key, col_ltr in SECONDARY_PVP_MODIFIER_COLUMNS:
        has_sec, sec_val = _lookup_explicit_stat(stats, *sec_aliases.get(stat_key, (stat_key,)))
        if not has_sec:
            continue
        sec_pct = _format_sheet_percentage(sec_val)
        if sec_pct is None:
            continue
        if omit_zero_pct and _is_zero_percentage_str(sec_pct):
            continue
        updates.append({"range": f"{col_ltr}{target_row_idx}", "values": [[sec_pct]]})

    return updates


def update_sheet_member_stats(ign: str, stats: dict, custom_sheet_id: str = None) -> bool:
    """Updates Columns in DB tab (HP, ATK, MATK, DEF, MDEF, PDMG, MDMG, PATK%, MATK%, Secondary PvP Modifiers, Gear Rating, Title, Role, Enhancements)."""
    if not ign or not isinstance(stats, dict) or not stats:
        return False

    # Pre-validate that at least one supported DB cell update is produced (no empty-success True on no-op/unsupported inputs)
    preview_updates = _build_member_stats_cell_updates(stats, 2)
    if not preview_updates:
        return False

    # Dual-write sync to Supabase Cloud Database (runs fail-safe off-thread)
    try:
        from services import supabase_service
        supabase_service.sync_member_profile_to_supabase(ign, stats)
    except Exception as _sb_e:
        logger.debug(f"Dual-write Supabase sync skipped: {_sb_e}")

    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return False

    from services.sheets_queue import pace_sheets_api_call

    try:
        sh = pace_sheets_api_call(client.open_by_key, sheet_id)
        db_ws = None
        for ws in pace_sheets_api_call(sh.worksheets):
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return False

        all_vals = pace_sheets_api_call(db_ws.get_all_values)
        target_row_idx = find_db_member_row(all_vals, ign)

        if target_row_idx != -1:
            updates = _build_member_stats_cell_updates(stats, target_row_idx)
            if not updates:
                return False
            pace_sheets_api_call(db_ws.batch_update, updates, value_input_option="USER_ENTERED")
            logger.info(f"✅ Updated {len(updates)} cells in Google Sheet DB tab for {ign} at row {target_row_idx}")
            if any(k in stats for k in ("gear_rating", "gearRating", "gear_score", "score")):
                try:
                    sort_db_roster_by_gear_rating(sh, db_ws)
                except Exception as sort_err:
                    logger.warning(f"Auto-sort DB by Gear Rating skipped after stats update for {ign}: {sort_err}")
            return True
    except Exception as e:
        logger.warning(f"Note on Google Sheet stats sync for {ign}: {e}")
    return False


def execute_coalesced_member_update(ign: str, data: dict, custom_sheet_id: str = None) -> bool:
    """
    Executes a coalesced member update from SheetWriteQueue against the Master Roster DB tab.
    Consolidates stats, percentage bonuses, secondary PvP modifiers, enhancements, class, role,
    build, ultimate_skill, and card_census into a SINGLE DB worksheet read + batched batch_update
    to minimize Google Sheets API request volume (B05-F03, B05-F23).
    """
    from services.sheets_queue import (
        SheetsPermanentError,
        SheetsTransientError,
        pace_sheets_api_call,
        record_coalesced_error,
    )

    if not ign or not str(ign).strip() or not isinstance(data, dict) or not data:
        record_coalesced_error(SheetsPermanentError("Empty or invalid coalesced member update payload."))
        return False

    has_stats_keys = any(k in data for k in COALESCED_STATS_KEYS)
    preview_stats_updates = _build_member_stats_cell_updates(data, 2) if has_stats_keys else []

    has_class_op = bool("class" in data and data.get("update_class") and str(data.get("class") or "").strip())
    class_clean = _canonicalize_sheet_class(data.get("class")) if has_class_op else ""

    has_build_op = bool("build" in data and data.get("build") is not None and str(data.get("build")).strip())
    build_clean = str(data.get("build")).strip() if has_build_op else ""

    has_ult_op = bool(
        "has_ultimate" in data
        and data.get("has_ultimate") is not None
        and data.get("has_ultimate") != ""
    )
    has_ult_val = bool(data.get("has_ultimate")) if has_ult_op else False

    raw_card_choice = data.get("card_census")
    has_card_key = bool("card_census" in data and raw_card_choice is not None and str(raw_card_choice).strip() != "")
    card_row_vals = _parse_card_census_choice(raw_card_choice) if has_card_key else None
    if has_card_key and card_row_vals is None:
        logger.warning(f"Invalid card census choice in coalesced update for {ign}: '{raw_card_choice}'")
        record_coalesced_error(SheetsPermanentError(f"Invalid card_census choice: {raw_card_choice!r}"))
        return False

    if not (preview_stats_updates or has_class_op or has_build_op or has_ult_op or card_row_vals):
        record_coalesced_error(SheetsPermanentError(f"No writable Google Sheets fields in payload for '{ign}'."))
        return False

    # Preserve fail-safe Supabase dual-writes for applicable mutations
    try:
        from services import supabase_service
        if preview_stats_updates:
            supabase_service.sync_member_profile_to_supabase(ign, data)
            if "role" in data and str(data.get("role") or "").strip().upper() in ("DPS", "UTILITY"):
                supabase_service.update_member_role_in_supabase(ign, str(data["role"]).strip().upper())
        if has_class_op and class_clean:
            supabase_service.update_member_class_in_supabase(ign, class_clean)
        if has_build_op and build_clean:
            supabase_service.update_member_build_in_supabase(ign, build_clean)
    except Exception as _sb_e:
        logger.debug(f"Dual-write Supabase sync skipped during coalesced update: {_sb_e}")

    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        record_coalesced_error(SheetsTransientError("Google Sheets client unavailable."))
        return False

    try:
        sh = pace_sheets_api_call(client.open_by_key, sheet_id)
        db_ws = None
        for ws in pace_sheets_api_call(sh.worksheets):
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            record_coalesced_error(SheetsPermanentError("DB worksheet not found in Master Roster spreadsheet."))
            return False

        all_vals = pace_sheets_api_call(db_ws.get_all_values)
        target_row_idx = find_db_member_row(all_vals, ign)
        if target_row_idx == -1:
            logger.warning(f"Could not find member '{ign}' in DB tab for coalesced update.")
            record_coalesced_error(SheetsPermanentError(f"Member '{ign}' not found in DB tab."))
            return False

        batch_updates: List[Dict[str, Any]] = []
        if preview_stats_updates:
            batch_updates.extend(_build_member_stats_cell_updates(data, target_row_idx))
        if has_class_op and class_clean:
            batch_updates.append({"range": f"B{target_row_idx}", "values": [[class_clean]]})
        if has_build_op and build_clean:
            batch_updates.append({"range": f"D{target_row_idx}", "values": [[sanitize_sheet_cell_text(build_clean)]]})
        if has_ult_op:
            resp_str = "YES" if has_ult_val else "NO"
            batch_updates.append(
                {
                    "range": f"AC{target_row_idx}:AD{target_row_idx}",
                    "values": [[has_ult_val, resp_str]],
                }
            )
        if card_row_vals is not None:
            batch_updates.append(
                {
                    "range": f"AE{target_row_idx}:AH{target_row_idx}",
                    "values": [card_row_vals],
                }
            )

        if not batch_updates:
            record_coalesced_error(SheetsPermanentError(f"No writable cells generated for '{ign}'."))
            return False

        pace_sheets_api_call(db_ws.batch_update, batch_updates, value_input_option="USER_ENTERED")
        logger.info(
            f"✅ Consolidated update wrote {len(batch_updates)} range(s) in Google Sheet DB tab for {ign} at row {target_row_idx}"
        )

        if any(k in data for k in ("gear_rating", "gearRating", "gear_score", "score")):
            try:
                sort_db_roster_by_gear_rating(sh, db_ws)
            except Exception as sort_err:
                logger.warning(f"Auto-sort DB by Gear Rating skipped after coalesced update for {ign}: {sort_err}")

        if has_ult_op:
            try:
                sync_gl_lineup_icons(custom_sheet_id=sheet_id)
            except Exception as gl_err:
                logger.warning(f"Could not auto-sync GL lineup icons after coalesced update: {gl_err}")

        return True
    except Exception as e:
        record_coalesced_error(e)
        logger.warning(f"Error executing coalesced Google Sheet update for {ign}: {e}")
        return False


def update_sheet_member_role(ign: str, role: str, custom_sheet_id: str = None) -> bool:
    """Updates Column 7 (G) ROLE ('DPS' or 'UTILITY') in DB tab for a member."""
    if not ign or not role:
        return False
    role_clean = str(role).strip().upper()
    if role_clean not in ("DPS", "UTILITY"):
        return False

    # Dual-write sync to Supabase Cloud Database
    try:
        from services import supabase_service
        supabase_service.update_member_role_in_supabase(ign, role_clean)
    except Exception as _sb_e:
        logger.debug(f"Dual-write Supabase role sync skipped: {_sb_e}")

    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return False

    try:
        sh = client.open_by_key(sheet_id)
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return False

        all_vals = db_ws.get_all_values()
        target_row_idx = find_db_member_row(all_vals, ign)

        if target_row_idx != -1:
            db_ws.update(f"G{target_row_idx}", [[role_clean]], value_input_option="USER_ENTERED")
            logger.info(f"✅ Updated role in Google Sheet DB tab for {ign} to {role_clean} at row {target_row_idx}")
            return True
    except Exception as e:
        logger.warning(f"Error updating Google Sheet role for {ign}: {e}")
    return False


def update_sheet_member_class(ign: str, new_class: str, custom_sheet_id: str = None) -> bool:
    """Updates Column 2 (B) CLASS in DB tab for a member."""
    if not ign or not new_class:
        return False

    # Canonicalize class name
    class_clean = str(new_class).strip()
    c_lower = class_clean.lower()
    CANONICAL_CLASSES = {
        "lord knight": "Lord Knight",
        "lk": "Lord Knight",
        "paladin": "Paladin",
        "high wizard": "High Wizard",
        "hw": "High Wizard",
        "wizard": "High Wizard",
        "druid": "Druid",
        "high priest": "High Priest",
        "hp": "High Priest",
        "priest": "High Priest",
        "champion": "Champion",
        "whitesmith": "Whitesmith",
        "ws": "Whitesmith",
        "creator": "Creator",
        "alchemist": "Creator",
        "sniper": "Sniper",
        "hunter": "Sniper",
        "bard": "Bard",
        "clown": "Bard",
        "dancer": "Dancer",
        "gypsy": "Dancer",
        "assassin x": "Assassin X",
        "assassin cross": "Assassin X",
        "sinx": "Assassin X",
        "rebel": "Rebel",
        "gunslinger": "Rebel",
        "professor": "Professor",
        "sage": "Professor",
        "sorcerer": "Professor",
        "stalker": "Stalker",
        "rogue": "Stalker",
        "shadow chaser": "Stalker",
    }
    if c_lower in CANONICAL_CLASSES:
        class_clean = CANONICAL_CLASSES[c_lower]
    else:
        words = c_lower.split()
        matched = False
        for k, v in CANONICAL_CLASSES.items():
            if k in words:
                class_clean = v
                matched = True
                break
        if not matched:
            class_clean = str(new_class).strip().title()

    # Dual-write sync to Supabase Cloud Database
    try:
        from services import supabase_service
        supabase_service.update_member_class_in_supabase(ign, class_clean)
    except Exception as _sb_e:
        logger.debug(f"Dual-write Supabase class sync skipped: {_sb_e}")

    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return False

    try:
        sh = client.open_by_key(sheet_id)
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return False

        all_vals = db_ws.get_all_values()
        target_row_idx = find_db_member_row(all_vals, ign)

        if target_row_idx != -1:
            row_cells = all_vals[target_row_idx - 1] if 0 <= target_row_idx - 1 < len(all_vals) else []
            prev_class = str(row_cells[1] if len(row_cells) > 1 else "").strip()
            prev_build = str(row_cells[3] if len(row_cells) > 3 else "").strip()
            db_ws.update(f"B{target_row_idx}", [[class_clean]], value_input_option="USER_ENTERED")
            if prev_class.lower() != class_clean.lower() and prev_build:
                db_ws.update(f"D{target_row_idx}", [[""]], value_input_option="USER_ENTERED")
            logger.info(f"✅ Updated class in Google Sheet DB tab for {ign} to {class_clean} at row {target_row_idx}")
            return True
        else:
            logger.warning(f"Could not find member {ign} in DB tab for class update.")
    except Exception as e:
        logger.warning(f"Error updating Google Sheet class for {ign}: {e}")
    return False


def update_sheet_member_build(ign: str, build: str, custom_sheet_id: str = None) -> bool:
    """Updates Column 4 (D) BUILD in DB tab for a member."""
    if not ign or not build:
        return False

    build_clean = str(build).strip()

    # Dual-write sync to Supabase Cloud Database
    try:
        from services import supabase_service
        supabase_service.update_member_build_in_supabase(ign, build_clean)
    except Exception as _sb_e:
        logger.debug(f"Dual-write Supabase build sync skipped: {_sb_e}")

    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return False

    try:
        sh = client.open_by_key(sheet_id)
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return False

        all_vals = db_ws.get_all_values()
        target_row_idx = find_db_member_row(all_vals, ign)

        if target_row_idx != -1:
            db_ws.update(f"D{target_row_idx}", [[sanitize_sheet_cell_text(build_clean)]], value_input_option="USER_ENTERED")
            logger.info(f"✅ Updated build in Google Sheet DB tab for {ign} to {build_clean} at row {target_row_idx}")
            return True
        else:
            logger.warning(f"Could not find member {ign} in DB tab for build update.")
    except Exception as e:
        logger.warning(f"Error updating Google Sheet build for {ign}: {e}")
    return False


def update_sheet_member_ultimate_skill(ign: str, has_ultimate: bool, custom_sheet_id: str = None) -> tuple[bool, str]:
    """
    Updates the ultimate-skill checkbox and response in DB columns AC:AD.
    Writes native Boolean True / False which checks or unchecks the Google Sheets Checkbox.
    Returns (success, matched_ign).
    """
    if not ign:
        return False, ""
    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return False, ""

    try:
        sh = client.open_by_key(sheet_id)
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return False, ""

        all_vals = db_ws.get_all_values()
        target_row_idx = find_db_member_row(all_vals, ign)
        matched_ign = ign
        if target_row_idx != -1 and target_row_idx <= len(all_vals):
            matched_ign = all_vals[target_row_idx - 1][0] or ign

        if target_row_idx != -1:
            # Column AC is index 28 (29th col: Ultimate Skills), Column AD is index 29 (30th col: Census Response) in DB
            resp_str = "YES" if has_ultimate else "NO"
            db_ws.update(
                range_name=f"AC{target_row_idx}:AD{target_row_idx}",
                values=[[bool(has_ultimate), resp_str]],
                value_input_option="USER_ENTERED"
            )
            logger.info(f"✅ Updated Ultimate Skill in Google Sheet DB tab for {matched_ign} to {has_ultimate} ({resp_str}) at row {target_row_idx}")
            try:
                sync_gl_lineup_icons(custom_sheet_id=sheet_id)
            except Exception as e:
                logger.warning(f"Could not auto-sync GL lineup icons: {e}")
            return True, matched_ign
        else:
            logger.warning(f"Could not find member '{ign}' in DB tab to update Ultimate Skill.")
            return False, ""
    except Exception as e:
        logger.error(f"Error updating Ultimate Skill for {ign}: {e}")
        return False, ""


def get_ultimate_skill_census_summary(custom_sheet_id: str = None) -> dict:
    """
    Fetches aggregate census statistics for Ultimate Skill status from DB tab (Columns A, AC, and AD).
    Returns dict with total_members, unlocked_count (YES), not_yet_count (NO), pending_count, percent_unlocked, etc.
    """
    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    default_res = {
        "success": False,
        "total_members": 0,
        "unlocked_count": 0,
        "not_yet_count": 0,
        "pending_count": 0,
        "percent_unlocked": 0.0,
        "percent_not_yet": 0.0,
        "percent_pending": 0.0
    }
    if not client:
        return default_res

    try:
        sh = client.open_by_key(sheet_id)
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return default_res

        col_a_ad = db_ws.get("A2:AD")
        if not col_a_ad:
            return default_res

        total = 0
        unlocked = 0
        not_yet = 0
        pending = 0

        for row in col_a_ad:
            if not row or not row[0].strip():
                continue
            ign = str(row[0]).strip()
            if not is_valid_member_ign(ign):
                continue
            total += 1
            # Column AC is index 28, Column AD is index 29 if present
            t_val = str(row[28]).strip().upper() if len(row) > 28 else ""
            u_val = str(row[29]).strip().upper() if len(row) > 29 else ""

            if u_val == "YES" or (not u_val and t_val in ("TRUE", "1", "YES", "UNLOCKED")):
                unlocked += 1
            elif u_val == "NO":
                not_yet += 1
            else:
                pending += 1

        pct = (unlocked / total * 100) if total > 0 else 0.0
        not_yet_pct = (not_yet / total * 100) if total > 0 else 0.0
        pending_pct = (pending / total * 100) if total > 0 else 0.0
        return {
            "success": True,
            "total_members": total,
            "unlocked_count": unlocked,
            "not_yet_count": not_yet,
            "pending_count": pending,
            "percent_unlocked": round(pct, 1),
            "percent_not_yet": round(not_yet_pct, 1),
            "percent_pending": round(pending_pct, 1)
        }
    except Exception as e:
        logger.error(f"Error fetching Ultimate Skill census summary: {e}")
        return default_res


def get_all_ultimate_skill_data(custom_sheet_id: str = None) -> tuple[dict, dict[str, Optional[bool]], dict[str, str]]:
    """
    Fetches census summary, status map, and official ign map in ONE single Google Sheets call.
    Returns (summary_dict, status_map, official_ign_map).
    status_map maps lowercase IGN -> True (Yes), False (No), or None (Pending/Not voted).
    """
    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    default_summary = {
        "success": False,
        "total_members": 149,
        "unlocked_count": 0,
        "not_yet_count": 0,
        "pending_count": 149,
        "percent_unlocked": 0.0,
        "percent_not_yet": 0.0,
        "percent_pending": 0.0
    }
    if not client:
        return default_summary, {}, {}

    try:
        sh = client.open_by_key(sheet_id)
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return default_summary, {}, {}

        col_a_ad = db_ws.get("A2:AD")
        if not col_a_ad:
            return default_summary, {}, {}

        total = 0
        unlocked = 0
        not_yet = 0
        pending = 0
        status_map: dict[str, Optional[bool]] = {}
        official_ign_map: dict[str, str] = {}

        for row in col_a_ad:
            if not row or not row[0].strip():
                continue
            ign = str(row[0]).strip()
            if not is_valid_member_ign(ign):
                continue
            total += 1
            t_val = str(row[28]).strip().upper() if len(row) > 28 else ""
            u_val = str(row[29]).strip().upper() if len(row) > 29 else ""

            member_status: Optional[bool] = None
            if u_val == "YES" or (not u_val and t_val in ("TRUE", "1", "YES", "UNLOCKED")):
                unlocked += 1
                member_status = True
            elif u_val == "NO":
                not_yet += 1
                member_status = False
            else:
                pending += 1
                member_status = None

            clean_k = clean_pilot_name(ign).strip().lower()
            status_map[clean_k] = member_status
            official_ign_map[clean_k] = ign

        pct = (unlocked / total * 100) if total > 0 else 0.0
        not_yet_pct = (not_yet / total * 100) if total > 0 else 0.0
        pending_pct = (pending / total * 100) if total > 0 else 0.0
        summary = {
            "success": True,
            "total_members": total,
            "unlocked_count": unlocked,
            "not_yet_count": not_yet,
            "pending_count": pending,
            "percent_unlocked": round(pct, 1),
            "percent_not_yet": round(not_yet_pct, 1),
            "percent_pending": round(pending_pct, 1)
        }
        return summary, status_map, official_ign_map
    except Exception as e:
        logger.error(f"Error fetching all ultimate skill census data: {e}")
        return default_summary, {}, {}


def get_member_ultimate_skill_status(ign: str, custom_sheet_id: str = None) -> tuple[bool, Optional[bool], str]:
    """
    Checks member's current recorded status in DB Columns AC and AD.
    Returns (found, is_unlocked, official_ign) where is_unlocked is:
      True  -> Yes (unlocked)
      False -> No (not yet)
      None  -> Pending (not voted yet)
    """
    if not ign:
        return False, None, ""
    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return False, None, ""

    try:
        sh = client.open_by_key(sheet_id)
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return False, None, ""

        col_a_ad = db_ws.get("A2:AD")
        matched_idx, row_ign = _resolve_unique_row_index(col_a_ad, ign, skip_header=False)
        if matched_idx != -1:
            row = col_a_ad[matched_idx]
            t_val = str(row[28]).strip().upper() if len(row) > 28 else ""
            u_val = str(row[29]).strip().upper() if len(row) > 29 else ""
            if u_val == "YES" or (not u_val and t_val in ("TRUE", "1", "YES", "UNLOCKED")):
                return True, True, row_ign
            elif u_val == "NO":
                return True, False, row_ign
            else:
                return True, None, row_ign

        return False, None, ""
    except Exception as e:
        logger.error(f"Error fetching member ultimate status for {ign}: {e}")
        return False, None, ""


def update_sheet_member_card_census(ign: str, choice: str, custom_sheet_id: str = None) -> tuple[bool, str]:
    """
    Updates Columns AE to AH ('Hydra', 'Skel Worker', 'Both', 'None') in the DB tab for a member.
    Option B mapping (Semantic Truth):
      'both'        -> [True, True, True, False]
      'hydra'       -> [True, False, False, False]
      'skel_worker' -> [False, True, False, False]
      'none'        -> [False, False, False, True]
    Returns (success, matched_ign).
    """
    if not ign:
        return False, ""
    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return False, ""

    choice_clean = str(choice).strip().lower()
    if choice_clean == "both":
        row_vals = [True, True, True, False]
    elif choice_clean in ("hydra", "hydra card"):
        row_vals = [True, False, False, False]
    elif choice_clean in ("skel_worker", "skel worker", "skel"):
        row_vals = [False, True, False, False]
    elif choice_clean in ("none", "neither"):
        row_vals = [False, False, False, True]
    else:
        logger.warning(f"Invalid card census choice: '{choice}'")
        return False, ""

    try:
        sh = client.open_by_key(sheet_id)
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return False, ""

        all_vals = db_ws.get_all_values()
        matched_0_idx, matched_ign = _resolve_unique_row_index(all_vals, ign, skip_header=True)
        target_row_idx = matched_0_idx + 1 if matched_0_idx != -1 else -1

        if target_row_idx != -1:
            # Columns AE to AH are columns 31 to 34
            db_ws.update(
                range_name=f"AE{target_row_idx}:AH{target_row_idx}",
                values=[row_vals],
                value_input_option="USER_ENTERED"
            )
            logger.info(f"✅ Updated Card Census in Google Sheet DB tab for {matched_ign} to {choice_clean} at row {target_row_idx}")
            return True, matched_ign
        else:
            logger.warning(f"Could not find member '{ign}' in DB tab to update Card Census.")
            return False, ""
    except Exception as e:
        logger.error(f"Error updating Card Census for {ign}: {e}")
        return False, ""


def get_card_census_summary(custom_sheet_id: str = None) -> dict:
    """
    Fetches aggregate census statistics for Weapon Card status from DB tab (Columns A and AE:AH).
    Returns dict with counts and percentages for hydra, skel, both, none, and pending.
    """
    summary, _, _ = get_all_card_census_data(custom_sheet_id=custom_sheet_id)
    return summary


def get_all_card_census_data(custom_sheet_id: str = None) -> tuple[dict, dict[str, Optional[str]], dict[str, str]]:
    """
    Fetches weapon card census summary, status map, and official ign map in ONE single Google Sheets call.
    Returns (summary_dict, status_map, official_ign_map).
    status_map maps lowercase IGN -> 'both', 'hydra', 'skel_worker', 'none', or None (Pending).
    """
    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    default_summary = {
        "success": False,
        "total_members": 149,
        "hydra_count": 0,
        "skel_count": 0,
        "both_count": 0,
        "none_count": 0,
        "pending_count": 149,
        "percent_hydra": 0.0,
        "percent_skel": 0.0,
        "percent_both": 0.0,
        "percent_none": 0.0,
        "percent_pending": 0.0
    }
    if not client:
        return default_summary, {}, {}

    try:
        sh = client.open_by_key(sheet_id)
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return default_summary, {}, {}

        col_a_y = db_ws.get("A2:AH")
        if not col_a_y:
            return default_summary, {}, {}

        total = 0
        hydra_count = 0
        skel_count = 0
        both_count = 0
        none_count = 0
        pending_count = 0
        status_map: dict[str, Optional[str]] = {}
        official_ign_map: dict[str, str] = {}

        for row in col_a_y:
            if not row or not row[0].strip():
                continue
            ign = str(row[0]).strip()
            if not is_valid_member_ign(ign):
                continue
            total += 1

            # Columns AE:AH are indices 30:33
            v_val = str(row[30]).strip().upper() in ("TRUE", "1", "YES") if len(row) > 30 else False
            w_val = str(row[31]).strip().upper() in ("TRUE", "1", "YES") if len(row) > 31 else False
            x_val = str(row[32]).strip().upper() in ("TRUE", "1", "YES") if len(row) > 32 else False
            y_val = str(row[33]).strip().upper() in ("TRUE", "1", "YES") if len(row) > 33 else False

            if x_val or (v_val and w_val):
                choice = "both"
                both_count += 1
            elif v_val:
                choice = "hydra"
                hydra_count += 1
            elif w_val:
                choice = "skel_worker"
                skel_count += 1
            elif y_val:
                choice = "none"
                none_count += 1
            else:
                choice = None
                pending_count += 1

            clean_k = clean_pilot_name(ign).strip().lower()
            status_map[clean_k] = choice
            official_ign_map[clean_k] = ign

        pct_hydra = round(hydra_count / total * 100, 1) if total > 0 else 0.0
        pct_skel = round(skel_count / total * 100, 1) if total > 0 else 0.0
        pct_both = round(both_count / total * 100, 1) if total > 0 else 0.0
        pct_none = round(none_count / total * 100, 1) if total > 0 else 0.0
        pct_pending = round(pending_count / total * 100, 1) if total > 0 else 0.0

        summary = {
            "success": True,
            "total_members": total,
            "hydra_count": hydra_count,
            "skel_count": skel_count,
            "both_count": both_count,
            "none_count": none_count,
            "pending_count": pending_count,
            "percent_hydra": pct_hydra,
            "percent_skel": pct_skel,
            "percent_both": pct_both,
            "percent_none": pct_none,
            "percent_pending": pct_pending
        }
        return summary, status_map, official_ign_map
    except Exception as e:
        logger.error(f"Error fetching all card census data: {e}")
        return default_summary, {}, {}


def get_member_card_census_status(ign: str, custom_sheet_id: str = None) -> tuple[bool, Optional[str], str]:
    """
    Checks member's current recorded status in DB Columns AE to AH (indices 30..33).
    Returns (found, choice, official_ign) where choice is:
      'both', 'hydra', 'skel_worker', 'none', or None (Pending).
    """
    if not ign:
        return False, None, ""
    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return False, None, ""

    try:
        sh = client.open_by_key(sheet_id)
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() == "DB":
                db_ws = ws
                break
        if not db_ws:
            return False, None, ""

        col_a_ah = db_ws.get("A2:AH")
        matched_idx, row_ign = _resolve_unique_row_index(col_a_ah, ign, skip_header=False)
        if matched_idx != -1:
            row = col_a_ah[matched_idx]
            v_val = str(row[30]).strip().upper() in ("TRUE", "1", "YES") if len(row) > 30 else False
            w_val = str(row[31]).strip().upper() in ("TRUE", "1", "YES") if len(row) > 31 else False
            x_val = str(row[32]).strip().upper() in ("TRUE", "1", "YES") if len(row) > 32 else False
            y_val = str(row[33]).strip().upper() in ("TRUE", "1", "YES") if len(row) > 33 else False

            if x_val or (v_val and w_val):
                choice = "both"
            elif v_val:
                choice = "hydra"
            elif w_val:
                choice = "skel_worker"
            elif y_val:
                choice = "none"
            else:
                choice = None

            return True, choice, row_ign

        return False, None, ""
    except Exception as e:
        logger.error(f"Error fetching member card census status for {ign}: {e}")
        return False, None, ""

def get_gl_leadership_state(custom_sheet_id: str = None) -> tuple | None:
    """Reads active commander and leader values on LINEUP / GL tab to detect live edits."""
    client = get_gspread_client()
    if not client:
        return None
    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    try:
        sh = client.open_by_key(sheet_id)
        lineup_title = "LINEUP"
        for ws in sh.worksheets():
            if ws.title.strip().upper() in ("LINEUP", "GL"):
                lineup_title = ws.title
                break
        meta = client.http_client.request(
            'get',
            f'https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}?ranges={lineup_title}!K2:K25&ranges={lineup_title}!Z2:Z30&fields=sheets(data/rowData/values/userEnteredValue)'
        ).json()
        sheets = meta.get('sheets', [])
        if not sheets:
            return None
        data = sheets[0].get('data', [])
        vals = []
        for grid in data:
            for row in grid.get('rowData', []):
                v_list = row.get('values', [])
                val = v_list[0].get('userEnteredValue', {}).get('stringValue', '') if v_list else ''
                vals.append(clean_pilot_name(val).strip().lower())
        return tuple(vals)
    except Exception as e:
        logger.debug(f"Error checking GL leadership state: {e}")
        return None


def detect_gl_anchors(row_data, label_col="J", val_col="K"):
    """
    Scans GL sheet row_data for Raid Commanders and Party Leaders anchors.
    Accepts row_data as a list of dicts with 'values' (Google Sheets API format) or column-keyed dicts.
    Returns (raid_ldr_cells, commander_cells).
    """
    def _col_to_idx(col_str):
        idx = 0
        for ch in col_str.upper():
            idx = idx * 26 + (ord(ch) - ord('A') + 1)
        return idx - 1

    def _get_cell_val(col_letter, row_num):
        r_idx = row_num - 1
        if r_idx < len(row_data):
            row = row_data[r_idx]
            if isinstance(row, dict):
                if col_letter in row:
                    return str(row[col_letter]).strip()
                cell_list = row.get('values', [])
                c_idx = _col_to_idx(col_letter)
                if c_idx < len(cell_list):
                    return str(cell_list[c_idx].get('userEnteredValue', {}).get('stringValue', '')).strip()
        return ""

    raid_ldr_cells = []
    commander_cells = []
    in_raid = False
    in_cmd = False
    for r in range(1, len(row_data) + 1):
        lbl = _get_cell_val(label_col, r).upper()
        val = _get_cell_val(val_col, r)
        if "RAID LEADERS" in lbl or "RAID COMMANDERS" in lbl:
            in_raid = True
            in_cmd = False
            continue
        if "COMMANDERS" in lbl or "PARTY LEADERS" in lbl:
            in_raid = False
            in_cmd = True
            continue
        if in_raid:
            if val:
                raid_ldr_cells.append(f"{val_col}{r}")
            elif not lbl and r > 8:
                in_raid = False
        elif in_cmd:
            if val:
                commander_cells.append(f"{val_col}{r}")
            elif not lbl and r > 25:
                in_cmd = False
    return raid_ldr_cells, commander_cells


def sync_gl_lineup_icons(custom_sheet_id: str = None) -> dict:
    """
    Synchronizes leadership prefix icons (👑 Raid Commander, ⭐ Party Leader)
    and Ultimate Skill suffix icons (⚡) across all party cards in the LINEUP / GL tab.
    Preserves raw cell strings by applying non-destructive custom number formats:
      - Plain: '@'
      - Plain + Ult: '@" ⚡"'
      - Leader: '"⭐ "@'
      - Leader + Ult: '"⭐ "@" ⚡"'
      - Commander: '"👑 "@'
      - Commander + Ult: '"👑 "@" ⚡"'
    """
    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return {"success": False, "error": "Google Sheets client not configured."}

    try:
        sh = client.open_by_key(sheet_id)
        gl_ws = None
        db_ws = None
        for ws in sh.worksheets():
            if ws.title.strip().upper() in ("LINEUP", "GL"):
                gl_ws = ws
            elif ws.title.strip().upper() == "DB":
                db_ws = ws

        if not gl_ws or not db_ws:
            return {"success": False, "error": "LINEUP or DB worksheet not found."}

        gl_sheet_id = gl_ws.id
        lineup_title = gl_ws.title

        # 1. Fetch DB Ultimate Skills
        db_vals = db_ws.get_all_values()
        if not db_vals:
            return {"success": False, "error": "DB tab is empty."}

        headers = db_vals[0]
        ult_col_idx = None
        for idx, h in enumerate(headers):
            if "ultimate" in h.lower():
                ult_col_idx = idx
                break

        ult_set = set()
        if ult_col_idx is not None:
            for row in db_vals[1:]:
                if len(row) > ult_col_idx and row[0].strip():
                    val = row[ult_col_idx].strip().upper()
                    if val in ("TRUE", "YES", "1"):
                        clean_ign = clean_pilot_name(row[0]).strip().lower()
                        ult_set.add(clean_ign)

        # 2. Read Lineup data up to row 36 (covers adjusted layouts, leadership cards, and undecided/dnp slots)
        meta = client.http_client.request(
            'get',
            f'https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}?ranges={lineup_title}!A1:AA36&fields=sheets(data/rowData/values(userEnteredValue,userEnteredFormat/numberFormat))'
        ).json()

        row_data = meta['sheets'][0]['data'][0].get('rowData', [])

        def _col_to_idx(col_letter):
            idx = 0
            for ch in col_letter:
                idx = idx * 26 + (ord(ch.upper()) - ord('A') + 1)
            return idx - 1

        def _get_cell_val(col_letter, row_num):
            r_idx = row_num - 1
            c_idx = _col_to_idx(col_letter)
            if r_idx < len(row_data):
                row = row_data[r_idx].get('values', [])
                if c_idx < len(row):
                    cell = row[c_idx]
                    return str(cell.get('userEnteredValue', {}).get('stringValue', '')).strip()
            return ""

        # 3. Dynamic Leadership Anchor Detection
        elite_raid_cells, elite_cmd_cells = detect_gl_anchors(row_data, "J", "K")
        sub_raid_cells, sub_cmd_cells = detect_gl_anchors(row_data, "Y", "Z")

        # Fallback coordinates if dynamic scanning found fewer than expected
        if len(elite_raid_cells) < 3:
            elite_raid_cells = ["K6", "K7", "K8"]
        if len(sub_raid_cells) < 3:
            sub_raid_cells = ["Z3", "Z4", "Z5"]

        if not elite_cmd_cells:
            elite_cmd_cells = [f"K{r}" for r in range(11, 23)]
        if not sub_cmd_cells:
            sub_cmd_cells = [f"Z{r}" for r in range(8, 26)]

        # 4. Party Box Definitions
        # Elite: Rows 6-10 (Top), 14-18 (Mid), 22-26 (Bot) across Cols B, D, F, H
        # Sub: Rows 6-10 (Top), 13-17 (Mid), 20-24 (Bot) across Cols M, O, Q, S, U, W
        party_ranges = []
        for start_r, end_r in [(6, 10), (14, 18), (22, 26)]:
            for col in ["B", "D", "F", "H"]:
                party_ranges.append((col, start_r, end_r))

        for start_r, end_r in [(6, 10), (13, 17), (20, 24)]:
            for col in ["M", "O", "Q", "S", "U", "W"]:
                party_ranges.append((col, start_r, end_r))

        # Build raid_leaders set and commanders set
        raid_leaders = set()
        for ref in elite_raid_cells + sub_raid_cells:
            col = ''.join([ch for ch in ref if ch.isalpha()])
            row = int(''.join([ch for ch in ref if ch.isdigit()]))
            val = _get_cell_val(col, row)
            if val:
                raid_leaders.add(clean_pilot_name(val).strip().lower())

        commanders = set()
        for ref in elite_cmd_cells + sub_cmd_cells:
            col = ''.join([ch for ch in ref if ch.isalpha()])
            row = int(''.join([ch for ch in ref if ch.isdigit()]))
            val = _get_cell_val(col, row)
            if val:
                commanders.add(clean_pilot_name(val).strip().lower())

        requests = []
        stats = {"total_slots": 0, "crowns": 0, "stars": 0, "ult_slots": 0}

        for col_letter, start_row, end_row in party_ranges:
            col_idx = _col_to_idx(col_letter)
            for r_num in range(start_row, end_row + 1):
                stats["total_slots"] += 1
                raw_ign = _get_cell_val(col_letter, r_num)
                clean_ign = clean_pilot_name(raw_ign).strip().lower() if raw_ign else ""
                has_ult = clean_ign in ult_set if clean_ign else False

                pattern = "@"
                if clean_ign:
                    is_raid = clean_ign in raid_leaders
                    is_cmd = clean_ign in commanders

                    if is_raid:
                        pattern = '"👑 "@'
                        stats["crowns"] += 1
                        if has_ult:
                            stats["ult_slots"] += 1
                    elif is_cmd:
                        pattern = '"⭐ "@'
                        stats["stars"] += 1
                        if has_ult:
                            stats["ult_slots"] += 1
                    else:
                        pattern = "@"
                        if has_ult:
                            stats["ult_slots"] += 1

                r_idx = r_num - 1
                requests.append({
                    "repeatCell": {
                        "range": {
                            "sheetId": gl_sheet_id,
                            "startRowIndex": r_idx,
                            "endRowIndex": r_idx + 1,
                            "startColumnIndex": col_idx,
                            "endColumnIndex": col_idx + 1
                        },
                        "cell": {
                            "userEnteredFormat": {
                                "numberFormat": {
                                    "type": "TEXT",
                                    "pattern": pattern
                                }
                            }
                        },
                        "fields": "userEnteredFormat.numberFormat"
                    }
                })

        client.http_client.request(
            'post',
            f'https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}:batchUpdate',
            json={"requests": requests}
        )
        logger.info(
            f"✅ Synchronized GL lineup icons across {stats['total_slots']} slots "
            f"(Crowns: {stats['crowns']}, Stars: {stats['stars']}, Ults: {stats['ult_slots']})."
        )
        return {"success": True, **stats}

    except Exception as e:
        logger.error(f"Error synchronizing GL lineup icons: {e}", exc_info=True)
        return {"success": False, "error": str(e)}


def rename_member_in_master_roster(old_ign: str, new_ign: str, custom_sheet_id: Optional[str] = None) -> dict:
    """
    Renames a member from old_ign to new_ign across the Master Roster spreadsheet; reports required-step failures:
    1. 'DB' tab: Column A (Rows 2–151)
    2. 'Guidelines' tab: Column A (Rows 2–151)
    3. 'Attendance' tab: Column A (Rows 2–151)
    4. 'GL' tab: All party boxes and leader dropdowns

    Returns:
        {
            "success": bool,
            "renamed": bool,
            "locations": list of str (e.g. ["DB Tab (Row 45)", "Guidelines Tab (Row 12)", ...]),
            "error": Optional[str]
        }
    """
    if not old_ign or not new_ign:
        return {"success": False, "renamed": False, "locations": [], "error": "Missing old_ign or new_ign"}

    target_old = clean_pilot_name(old_ign).lower().strip()
    target_new = str(new_ign).strip()

    if not target_old or not target_new or target_old == target_new.lower():
        return {"success": True, "renamed": False, "locations": [], "error": None}

    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return {"success": False, "renamed": False, "locations": [], "error": "Google Sheets client unavailable"}

    locations = []
    try:
        sh = client.open_by_key(sheet_id)

        # 1. DB tab (Col A)
        try:
            db_ws = sh.worksheet("DB")
            db_vals = db_ws.get_values("A2:A151")
            for idx, r in enumerate(db_vals):
                val = r[0].strip() if r else ""
                if clean_pilot_name(val).lower() == target_old:
                    row_num = idx + 2
                    db_ws.update_acell(f"A{row_num}", target_new)
                    locations.append(f"DB Tab (Row {row_num})")
                    break
        except Exception as e:
            logger.warning(f"Error checking DB tab during rename: {e}")

        # 2. Guidelines tab (Col A)
        try:
            gl_ws = sh.worksheet("Guidelines")
            gl_vals = gl_ws.get_values("A2:A151")
            for idx, r in enumerate(gl_vals):
                val = r[0].strip() if r else ""
                if clean_pilot_name(val).lower() == target_old:
                    row_num = idx + 2
                    gl_ws.update_acell(f"A{row_num}", target_new)
                    locations.append(f"Guidelines Tab (Row {row_num})")
                    break
        except Exception as e:
            logger.warning(f"Error checking Guidelines tab during rename: {e}")

        # 3. Attendance tab (Col A)
        try:
            att_ws = sh.worksheet("Attendance")
            att_vals = att_ws.get_values("A2:A151")
            for idx, r in enumerate(att_vals):
                val = r[0].strip() if r else ""
                if clean_pilot_name(val).lower() == target_old:
                    row_num = idx + 2
                    att_ws.update_acell(f"A{row_num}", target_new)
                    locations.append(f"Attendance Tab (Row {row_num})")
                    break
        except Exception as e:
            logger.warning(f"Error checking Attendance tab during rename: {e}")

        # 4. GL tab (Lineup Party Boxes)
        try:
            lineup_ws = None
            for ws in sh.worksheets():
                if ws.title.lower() in ("gl", "line-up", "lineup", "guild lineup"):
                    lineup_ws = ws
                    break
            if lineup_ws:
                gl_data = lineup_ws.get_all_values()
                batch_updates = []
                for r_idx, row in enumerate(gl_data):
                    for c_idx, cell in enumerate(row):
                        if cell and clean_pilot_name(cell).lower() == target_old:
                            col_letter = gspread.utils.rowcol_to_a1(r_idx + 1, c_idx + 1)
                            batch_updates.append({"range": col_letter, "values": [[target_new]]})
                if batch_updates:
                    lineup_ws.batch_update(batch_updates)
                    locations.append(f"GL Lineup ({len(batch_updates)} slot(s))")
        except Exception as e:
            logger.warning(f"Error checking GL tab during rename: {e}")

        # 5. Guild Auction tab (Active Col B rows + Stealth Priority Columns P:T)
        try:
            auction_tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
            auc_ws = None
            for ws in sh.worksheets():
                if ws.title.lower() == auction_tab_name.lower():
                    auc_ws = ws
                    break
            if auc_ws:
                auc_data = auc_ws.get_all_values()
                auc_updates = []
                prio_col_letters = [(15, "P"), (16, "Q"), (17, "R"), (18, "S"), (19, "T")]
                for r_idx, row in enumerate(auc_data[1:], start=2):
                    row_status = (row[5].strip().lower() if len(row) > 5 else "")
                    # Preserve historical Awarded / Cancelled audit rows; only rename active Pending / On Hold bids
                    if row_status in ("pending", "on hold", ""):
                        if len(row) > 1 and row[1]:
                            if clean_pilot_name(row[1]).lower() == target_old:
                                auc_updates.append({"range": f"B{r_idx}", "values": [[target_new]]})
                    # Also cascade IGN rename across Stealth Priority Columns P:T
                    for col_idx, col_letter in prio_col_letters:
                        if len(row) > col_idx and row[col_idx]:
                            if clean_pilot_name(row[col_idx]).lower() == target_old:
                                auc_updates.append({"range": f"{col_letter}{r_idx}", "values": [[target_new]]})
                if auc_updates:
                    auc_ws.batch_update(auc_updates)
                    locations.append(f"Guild Auction Tab ({len(auc_updates)} cell(s))")
        except Exception as e:
            logger.warning(f"Error checking Guild Auction tab during rename: {e}")

        logger.info(f"✅ Renamed '{old_ign}' ➔ '{target_new}' across Master Roster: {locations}")
        return {
            "success": True,
            "renamed": len(locations) > 0,
            "locations": locations,
            "error": None
        }
    except Exception as err:
        logger.error(f"Error renaming member in Master Roster: {err}", exc_info=True)
        return {"success": False, "renamed": False, "locations": locations, "error": str(err)}


_discord_username_cache: Dict[int, str] = {}

def get_discord_username(user_id: int) -> str:
    """Resolves a Discord user ID to their readable username handle (e.g. '@meowi')."""
    if not user_id:
        return ""
    if user_id in _discord_username_cache:
        return _discord_username_cache[user_id]

    try:
        import requests
        resp = requests.get(
            f"https://discord.com/api/v10/users/{user_id}",
            headers={"Authorization": f"Bot {config.DISCORD_BOT_TOKEN}"},
            timeout=3
        )
        if resp.status_code == 200:
            data = resp.json()
            uname = data.get("username")
            if uname:
                handle = f"@{uname}"
                _discord_username_cache[user_id] = handle
                return handle
    except Exception as e:
        logger.debug(f"Failed to fetch discord username for {user_id}: {e}")

    fallback = f"@{user_id}"
    _discord_username_cache[user_id] = fallback
    return fallback


MAX_5V5_SHEET_TEAMS = 20
MAX_5V5_SHEET_FREE_AGENTS = 50
MAX_5V5_TEAM_STARTERS = 5
MAX_5V5_TEAM_RESERVES = 1

_last_5v5_export_report: Dict[str, Any] = {}


def get_last_5v5_export_report() -> Dict[str, Any]:
    """Returns a copy of the most recent 5v5 Google Sheet export capacity/truncation report."""
    return dict(_last_5v5_export_report)


def sync_5v5_pvp_to_sheet(
    teams: List[Dict],
    free_agents: List[Dict],
    *,
    return_details: bool = False,
):
    """
    Synchronizes 5v5 PvP teams and Free Members into the streamlined 5v5_PvP tab in Master Sheet.
    Directly writes:
    - Col A: Team header name
    - Col D: Team status (RECRUITING / FULL)
    - Col E: Captain name
    - Col C: Tournament IGN (Starters & Reserves)
    - Col D: Tournament Class / Job (Starters & Reserves)
    - Col E: Discord Username (e.g. '@meowi')
    - Col G..J: Solo Free Members (IGN, Class, Discord Username, Role/Note)

    Capacity limits of the fixed 5v5_PvP template (`MAX_5V5_SHEET_TEAMS=20`,
    `MAX_5V5_SHEET_FREE_AGENTS=50`, 5 starters + 1 reserve per team) are enforced
    explicitly: if input exceeds template capacity, the available slots are exported,
    exact exported/omitted counts are logged and stored in `get_last_5v5_export_report()`,
    and the function returns `False` (`truncated=True`, `ok=False`) instead of silently
    claiming complete export (B05-F23).
    """
    global _last_5v5_export_report

    teams_list = list(teams or [])
    free_agents_list = list(free_agents or [])

    teams_total = len(teams_list)
    teams_exported = min(teams_total, MAX_5V5_SHEET_TEAMS)
    teams_omitted = max(0, teams_total - MAX_5V5_SHEET_TEAMS)

    free_agents_total = len(free_agents_list)
    free_agents_exported = min(free_agents_total, MAX_5V5_SHEET_FREE_AGENTS)
    free_agents_omitted = max(0, free_agents_total - MAX_5V5_SHEET_FREE_AGENTS)

    report: Dict[str, Any] = {
        "ok": False,
        "sheet_written": False,
        "truncated": False,
        "max_teams": MAX_5V5_SHEET_TEAMS,
        "max_free_agents": MAX_5V5_SHEET_FREE_AGENTS,
        "teams_total": teams_total,
        "teams_exported": 0,
        "teams_omitted": teams_omitted,
        "free_agents_total": free_agents_total,
        "free_agents_exported": 0,
        "free_agents_omitted": free_agents_omitted,
        "role_members_omitted": 0,
    }

    client = get_gspread_client()
    if not client:
        logger.error("Failed to acquire Google Sheets client for 5v5 sync.")
        report["error"] = "client_unavailable"
        _last_5v5_export_report = dict(report)
        return dict(report) if return_details else False

    from services.sheets_queue import pace_sheets_api_call

    try:
        sheet_id = getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
        sh = pace_sheets_api_call(client.open_by_key, sheet_id)
        ws = None
        for w in pace_sheets_api_call(sh.worksheets):
            if w.title.strip().lower() == "5v5_pvp":
                ws = w
                break
        if not ws:
            logger.warning("5v5_PvP worksheet not found in Master Spreadsheet.")
            report["error"] = "worksheet_not_found"
            _last_5v5_export_report = dict(report)
            return dict(report) if return_details else False

        team_start_rows = [4 + i * 9 for i in range(MAX_5V5_SHEET_TEAMS)]
        batch_updates = []
        role_members_omitted = 0

        # 1. Update Team Cards (up to MAX_5V5_SHEET_TEAMS = 20 teams)
        for idx, start_row in enumerate(team_start_rows):
            if idx < len(teams_list):
                t = teams_list[idx]
                t_name = t.get("team_name", f"Team {idx+1}")
                status = t.get("status", "RECRUITING")
                c_ign = t.get("captain_ign", "")
                mems = t.get("members", [])

                # Header
                batch_updates.append({"range": f"A{start_row}", "values": [[f"TEAM {idx+1}: {t_name}"]]})
                batch_updates.append({"range": f"D{start_row}", "values": [[status]]})
                batch_updates.append({"range": f"E{start_row}", "values": [[f"CAPTAIN: {c_ign}"]]})

                # Starters (up to 5)
                starters = [m for m in mems if m.get("role_type") == "STARTER"]
                if len(starters) > MAX_5V5_TEAM_STARTERS:
                    role_members_omitted += len(starters) - MAX_5V5_TEAM_STARTERS
                for s_idx in range(MAX_5V5_TEAM_STARTERS):
                    if s_idx < len(starters):
                        m = starters[s_idx]
                        ign = m.get("ign", "")
                        cls = m.get("class_name", "")
                        disc = get_discord_username(m.get("user_id")) if m.get("user_id") else ""
                    else:
                        ign = "[Open Slot - Recruiting]" if status == "RECRUITING" else ""
                        cls = "TBD" if status == "RECRUITING" else ""
                        disc = ""
                    batch_updates.append({"range": f"C{start_row + 2 + s_idx}:E{start_row + 2 + s_idx}", "values": [[ign, cls, disc]]})

                # Reserve (slot 6)
                reserves = [m for m in mems if m.get("role_type") == "RESERVE"]
                if len(reserves) > MAX_5V5_TEAM_RESERVES:
                    role_members_omitted += len(reserves) - MAX_5V5_TEAM_RESERVES
                if reserves:
                    rm = reserves[0]
                    res_ign = rm.get("ign", "")
                    res_cls = rm.get("class_name", "")
                    res_disc = get_discord_username(rm.get("user_id")) if rm.get("user_id") else ""
                else:
                    res_ign = ""
                    res_cls = ""
                    res_disc = ""
                batch_updates.append({"range": f"C{start_row + 7}:E{start_row + 7}", "values": [[res_ign, res_cls, res_disc]]})

                other_roles = [m for m in mems if m.get("role_type") not in ("STARTER", "RESERVE")]
                if other_roles:
                    role_members_omitted += len(other_roles)
            else:
                # Blank out empty team block
                batch_updates.append({"range": f"A{start_row}", "values": [[f"TEAM {idx+1}: [AVAILABLE]"]]})
                batch_updates.append({"range": f"D{start_row}", "values": [["OPEN"]]})
                batch_updates.append({"range": f"E{start_row}", "values": [[""]]})
                for s_idx in range(6):
                    batch_updates.append({"range": f"C{start_row + 2 + s_idx}:E{start_row + 2 + s_idx}", "values": [["", "", ""]]})

        # 2. Update Free Member Pool (Rows G6:J55, up to MAX_5V5_SHEET_FREE_AGENTS = 50 free members)
        fa_data = []
        for fa in free_agents_list[:MAX_5V5_SHEET_FREE_AGENTS]:
            f_ign = fa.get("ign", "")
            f_cls = fa.get("class_name", "")
            f_disc = get_discord_username(fa.get("user_id")) if fa.get("user_id") else ""
            f_role = fa.get("role_type", "FREE_MEMBER")
            fa_data.append([f_ign, f_cls, f_disc, f_role])
        while len(fa_data) < MAX_5V5_SHEET_FREE_AGENTS:
            fa_data.append(["", "", "", ""])
        batch_updates.append({"range": "G6:J55", "values": fa_data})

        # Execute single atomic paced batch update (1 HTTP request)
        pace_sheets_api_call(ws.batch_update, batch_updates)

        truncated = bool(teams_omitted > 0 or free_agents_omitted > 0 or role_members_omitted > 0)
        report.update(
            {
                "ok": not truncated,
                "sheet_written": True,
                "truncated": truncated,
                "teams_exported": teams_exported,
                "free_agents_exported": free_agents_exported,
                "role_members_omitted": role_members_omitted,
            }
        )
        _last_5v5_export_report = dict(report)

        if truncated:
            logger.warning(
                f"⚠️ 5v5_PvP export exceeded fixed template capacity: "
                f"teams exported={teams_exported}/{teams_total} (omitted={teams_omitted}), "
                f"free_agents exported={free_agents_exported}/{free_agents_total} (omitted={free_agents_omitted}), "
                f"team_role_members_omitted={role_members_omitted}."
            )
        else:
            logger.info(
                f"✅ Successfully synced {teams_exported} 5v5 teams and {free_agents_exported} free members to 5v5_PvP tab."
            )

        return dict(report) if return_details else (not truncated)
    except Exception as e:
        logger.error(f"Error syncing 5v5 PvP to Google Sheet: {e}", exc_info=True)
        report["error"] = str(e)
        _last_5v5_export_report = dict(report)
        return dict(report) if return_details else False


async def sync_5v5_pvp_to_sheet_async(
    teams: List[Dict],
    free_agents: List[Dict],
    *,
    return_details: bool = False,
):
    """Non-blocking asynchronous wrapper for 5v5 sheet sync."""
    import asyncio
    return await asyncio.to_thread(
        sync_5v5_pvp_to_sheet,
        teams,
        free_agents,
        return_details=return_details,
    )


# ==============================================================================
# LUNARIS 150-MEMBER ROSTER CAPACITY & BATCH REPLACEMENT ENGINE
# ==============================================================================

def get_roster_occupancy(custom_sheet_id: Optional[str] = None) -> dict:
    """
    Authoritatively checks the 150-member capacity of the Master Roster.
    AUTHORITATIVE SOURCE: PostgreSQL public.members via get_sql_roster_capacity().
    Fails closed if SQL is unreachable.
    Resolves first_empty_row by checking for blank rows or inactive ghost rows on Sheet.
    """
    # 1. Authoritative SQL capacity check
    from services import supabase_service
    sql_cap = supabase_service.get_sql_roster_capacity()
    if not sql_cap.get("success"):
        logger.error(f"Authoritative SQL capacity check failed: {sql_cap.get('error')}")
        return {
            "success": False,
            "total_slots": 150,
            "occupied_count": 0,
            "vacant_count": 0,
            "is_full": True,  # Fail closed: reject new additions when DB is unreachable
            "first_empty_row": None,
            "members": [],
            "error": f"Authoritative SQL capacity check failed: {sql_cap.get('error')}"
        }

    active_count = sql_cap.get("active_count", 0)
    vacant_count = sql_cap.get("vacant_count", 0)
    is_full = sql_cap.get("is_full", False)

    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return {
            "success": False,
            "total_slots": 150,
            "occupied_count": active_count,
            "vacant_count": vacant_count,
            "is_full": is_full,
            "first_empty_row": None,
            "members": [],
            "error": "Google Sheets client unavailable"
        }

    try:
        sh = _paced_call(client.open_by_key, sheet_id)
        db_ws = _paced_call(sh.worksheet, "DB")
        raw_rows = _paced_call(db_ws.get_values, "A2:D151")

        members = []
        first_blank_row = None
        ghost_candidate_row = None

        # Fetch active SQL members to detect ghost rows
        active_sql_members = supabase_service.get_all_active_members_sql()
        active_igns_clean = {clean_pilot_name(m["ign"]).strip().lower() for m in active_sql_members}

        for idx in range(150):
            row_num = idx + 2
            row_data = raw_rows[idx] if idx < len(raw_rows) else []
            ign_val = str(row_data[0]).strip() if len(row_data) > 0 and row_data[0] else ""
            col_b = str(row_data[1]).strip() if len(row_data) > 1 and row_data[1] else ""
            col_d = str(row_data[3]).strip() if len(row_data) > 3 and row_data[3] else ""
            class_val = col_b if (col_b and not col_b.startswith("=")) else col_d

            if ign_val:
                members.append({
                    "row": row_num,
                    "ign": ign_val,
                    "class": class_val
                })
                # Check if this row is an inactive ghost occupant
                clean_ign = clean_pilot_name(ign_val).strip().lower()
                if clean_ign not in active_igns_clean and ghost_candidate_row is None:
                    ghost_candidate_row = row_num
            elif first_blank_row is None:
                first_blank_row = row_num

        # Resolve first available row for recruitment/placement
        first_empty_row = None
        if not is_full:
            first_empty_row = first_blank_row if first_blank_row is not None else ghost_candidate_row

        return {
            "success": True,
            "total_slots": 150,
            "occupied_count": active_count,
            "vacant_count": vacant_count,
            "is_full": is_full,
            "first_empty_row": first_empty_row,
            "members": members,
            "error": None
        }
    except Exception as e:
        logger.error(f"Error checking roster occupancy: {e}", exc_info=True)
        return {
            "success": False,
            "total_slots": 150,
            "occupied_count": active_count,
            "vacant_count": vacant_count,
            "is_full": is_full,
            "first_empty_row": None,
            "members": [],
            "error": str(e)
        }


def fuzzy_match_roster_member(query: str, custom_sheet_id: Optional[str] = None) -> List[dict]:
    """
    Performs normalized fuzzy matching against all occupied members in DB!A2:A151.
    Tolerates Ragnarok symbol prefixes/suffixes, case differences, and typos.
    Returns up to 3 best candidates sorted by match score.
    """
    import difflib
    if not query:
        return []

    occupancy = get_roster_occupancy(custom_sheet_id=custom_sheet_id)
    if not occupancy.get("success") or not occupancy.get("members"):
        return []

    q_clean = clean_pilot_name(query).lower().strip()
    q_norm = re.sub(r"[^a-zA-Z0-9]", "", q_clean)

    scored = []
    for m in occupancy["members"]:
        ign = m["ign"]
        m_clean = clean_pilot_name(ign).lower().strip()
        m_norm = re.sub(r"[^a-zA-Z0-9]", "", m_clean)

        # 1. Exact match
        if q_clean == m_clean or (q_norm and q_norm == m_norm):
            score = 1.0
        # 2. Substring containment
        elif (q_norm and q_norm in m_norm) or (m_norm and m_norm in q_norm):
            score = 0.85
        # 3. Normalized difflib SequenceMatcher ratio
        else:
            ratio_clean = difflib.SequenceMatcher(None, q_clean, m_clean).ratio()
            ratio_norm = difflib.SequenceMatcher(None, q_norm, m_norm).ratio() if q_norm and m_norm else 0.0
            score = max(ratio_clean, ratio_norm)

        if score >= 0.40:
            scored.append({
                "row": m["row"],
                "ign": ign,
                "class": m.get("class", "Unknown"),
                "score": round(score, 3)
            })

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:3]


_ROSTER_MUTATION_LOCK = threading.RLock()


def _paced_call(fn, *args, **kwargs):
    """Routes a synchronous gspread API call through the global rate pacer with 429/5xx retry backoff."""
    from services.sheets_queue import pace_sheets_api_call
    return pace_sheets_api_call(fn, *args, **kwargs)


ARCHIVE_HEADERS = [
    "Archived Date",       # Col A (1)
    "Displaced IGN",       # Col B (2)
    "Class",               # Col C (3)
    "Gear Rating",         # Col D (4)
    "Title",               # Col E (5)
    "Build",               # Col F (6)
    "Role",                # Col G (7)
    "Enhancements",        # Col H (8)
    "Replaced By IGN",     # Col I (9)
    "Officer",             # Col J (10)
    "Full Stats JSON",     # Col K (11)
    "Member UUID",         # Col L (12)
    "Guild ID",            # Col M (13)
    "Original Sheet Row",  # Col N (14)
    "Operation ID",        # Col O (15)
]


def ensure_archive_worksheet(spreadsheet, worksheets: Optional[list] = None):
    """Finds or creates the ARCHIVE worksheet with full 15-column headers."""
    archive_ws = None
    ws_list = worksheets if worksheets is not None else _paced_call(spreadsheet.worksheets)
    for ws in ws_list:
        if ws.title.strip().upper() == "ARCHIVE":
            archive_ws = ws
            break

    if not archive_ws:
        archive_ws = _paced_call(spreadsheet.add_worksheet, title="ARCHIVE", rows=500, cols=16)
        _paced_call(archive_ws.update, values=[ARCHIVE_HEADERS], range_name="A1:O1", value_input_option="RAW")
        return archive_ws

    try:
        existing_headers = _paced_call(archive_ws.row_values, 1)
        if len(existing_headers) < len(ARCHIVE_HEADERS):
            if archive_ws.col_count < len(ARCHIVE_HEADERS):
                _paced_call(archive_ws.add_cols, len(ARCHIVE_HEADERS) - archive_ws.col_count)
            _paced_call(archive_ws.update, values=[ARCHIVE_HEADERS], range_name="A1:O1", value_input_option="RAW")
    except Exception as e:
        logger.warning(f"Could not verify/expand ARCHIVE tab headers: {e}")

    return archive_ws


def find_durable_archive_record(
    spreadsheet,
    guild_id: Optional[str],
    member_id: str,
    sheet_row: int,
    operation_id: Optional[str] = None,
    worksheets: Optional[list] = None
) -> Optional[Dict[str, Any]]:
    """
    Inspects ARCHIVE tab and verifies proof that a specific member and row
    were durably archived. Matches primarily on immutable member_id and original
    sheet_row, and operation_id when provided.
    """
    try:
        archive_ws = None
        ws_list = worksheets if worksheets is not None else _paced_call(spreadsheet.worksheets)
        for ws in ws_list:
            if ws.title.strip().upper() == "ARCHIVE":
                archive_ws = ws
                break
        if not archive_ws:
            return None

        raw_rows = _paced_call(archive_ws.get_all_values)
        if len(raw_rows) <= 1:
            return None

        target_mid = str(member_id or "").strip().lower()
        target_row = str(sheet_row or "").strip()
        target_op = str(operation_id or "").strip()
        target_gid = str(guild_id or "").strip().lower()

        for idx, row in enumerate(raw_rows[1:], start=2):
            row_mid = str(row[11]).strip().lower() if len(row) > 11 and row[11] else ""
            row_gid = str(row[12]).strip().lower() if len(row) > 12 and row[12] else ""
            row_srow = str(row[13]).strip() if len(row) > 13 and row[13] else ""
            row_op = str(row[14]).strip() if len(row) > 14 and row[14] else ""

            # Fallback: inspect Col K (Full Stats JSON)
            json_mid = ""
            json_gid = ""
            json_srow = ""
            json_op = ""
            if len(row) > 10 and row[10]:
                try:
                    parsed = json.loads(row[10])
                    if isinstance(parsed, dict):
                        json_mid = str(parsed.get("member_id") or "").strip().lower()
                        json_gid = str(parsed.get("guild_id") or "").strip().lower()
                        json_srow = str(parsed.get("sheet_row") or parsed.get("original_sheet_row") or "").strip()
                        json_op = str(parsed.get("operation_id") or "").strip()
                except Exception:
                    pass

            effective_mid = row_mid or json_mid
            effective_gid = row_gid or json_gid
            effective_srow = row_srow or json_srow
            effective_op = row_op or json_op

            # Check member match (mandatory when target_mid provided)
            if target_mid and (not effective_mid or target_mid != effective_mid):
                continue

            # Check row match (mandatory when target_row provided)
            if target_row and (not effective_srow or target_row != effective_srow):
                continue

            # Check guild match (if specified)
            if target_gid and (not effective_gid or target_gid != effective_gid):
                continue

            # Check operation match (if specified)
            if target_op and (not effective_op or target_op != effective_op):
                continue

            # Found verified archive record!
            return {
                "row_number": idx,
                "archived_date": row[0] if len(row) > 0 else "",
                "ign": row[1] if len(row) > 1 else "",
                "class": row[2] if len(row) > 2 else "",
                "member_id": effective_mid,
                "guild_id": effective_gid,
                "sheet_row": effective_srow,
                "operation_id": effective_op,
                "raw": row,
            }

        return None
    except Exception as e:
        logger.error(f"Error inspecting ARCHIVE tab for durable proof: {e}")
        return None


def archive_displaced_member(spreadsheet, member_snapshot: dict, worksheets: Optional[list] = None) -> bool:
    """
    Appends a displaced member's full snapshot into the ARCHIVE tab with durable identity.
    Checks for existing identical archive record to prevent duplicates on retries,
    while preserving separate legitimate archival events.
    """
    try:
        archive_ws = ensure_archive_worksheet(spreadsheet, worksheets=worksheets)
        if not archive_ws:
            return False

        member_id = str(member_snapshot.get("member_id") or "").strip()
        guild_id = str(member_snapshot.get("guild_id") or "").strip()
        sheet_row = member_snapshot.get("sheet_row") or ""
        operation_id = str(member_snapshot.get("operation_id") or "").strip()

        # Durable Idempotency Check:
        # If this exact member was already archived for this operation / row, skip append
        if member_id:
            existing = find_durable_archive_record(
                spreadsheet=spreadsheet,
                guild_id=guild_id,
                member_id=member_id,
                sheet_row=sheet_row,
                operation_id=operation_id,
                worksheets=worksheets,
            )
            if existing:
                logger.info(
                    f"Displaced member '{member_snapshot.get('ign')}' ({member_id}) is "
                    f"already archived in ARCHIVE tab (row {existing['row_number']}, op={operation_id}). "
                    f"Skipping duplicate append."
                )
                return True

        now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

        # Embed metadata into Col K stats JSON
        stats_payload = {
            "member_id": member_id,
            "guild_id": guild_id,
            "sheet_row": sheet_row,
            "slot_number": member_snapshot.get("slot_number"),
            "operation_id": operation_id,
            "stats": member_snapshot.get("stats", {}),
            "stats_raw": member_snapshot.get("stats_json", ""),
        }

        row = [
            now_str,
            sanitize_sheet_cell_text(member_snapshot.get("ign", "N/A")),
            sanitize_sheet_cell_text(member_snapshot.get("class", "N/A")),
            sanitize_sheet_cell_text(member_snapshot.get("gear_rating", "")),
            sanitize_sheet_cell_text(member_snapshot.get("title", "")),
            sanitize_sheet_cell_text(member_snapshot.get("build", "")),
            sanitize_sheet_cell_text(member_snapshot.get("role", "")),
            sanitize_sheet_cell_text(member_snapshot.get("enhancements", "")),
            sanitize_sheet_cell_text(member_snapshot.get("replaced_by_ign", member_snapshot.get("replaced_by", "N/A"))),
            sanitize_sheet_cell_text(member_snapshot.get("officer", "Officer")),
            sanitize_sheet_cell_text(json.dumps(stats_payload)),
            sanitize_sheet_cell_text(member_id),
            sanitize_sheet_cell_text(guild_id),
            str(sheet_row),
            sanitize_sheet_cell_text(operation_id),
        ]

        _paced_call(archive_ws.append_row, row, value_input_option="USER_ENTERED", table_range="A1")
        logger.info(f"💾 Successfully archived displaced member '{member_snapshot.get('ign')}' ({member_id}) to ARCHIVE tab.")
        return True
    except Exception as e:
        logger.error(f"Error archiving displaced member: {e}", exc_info=True)
        return False


def _build_guidelines_row_formulas(r: int) -> List[str]:
    """Builds the standard Columns B..X VLOOKUP/LET formulas for row `r` on the Guidelines worksheet."""
    fmt_lambda = (
        'LAMBDA(v, LET(s, SUBSTITUTE(TRIM(v), "..", "."), '
        'IF(OR(s="", s="—", s="0", s="0%", s="0.00%"), "", '
        'IF(ISNUMBER(v), IF(v=0, "", IF(v<=1, TEXT(v, "0.00%"), TEXT(v/100, "0.00%"))), '
        'IF(RIGHT(s, 1)="%", s, s & "%")))))'
    )
    hybrid_cond = f'OR(ISNUMBER(SEARCH("Assassin", cls)), ISNUMBER(SEARCH("Knight", cls)), ISNUMBER(SEARCH("Paladin", cls)))'
    magic_cond = f'OR(ISNUMBER(SEARCH("Wizard", cls)), ISNUMBER(SEARCH("Priest", cls)), ISNUMBER(SEARCH("Sage", cls)), ISNUMBER(SEARCH("Professor", cls)))'
    pair_select = 'IF(isHybrid, IF(AND(pVal<>"", mVal<>""), pVal & " / " & mVal, IF(pVal<>"", pVal, IF(mVal<>"", mVal, "—"))), IF(isMagic, IF(mVal<>"", mVal, IF(pVal<>"", pVal, "—")), IF(pVal<>"", pVal, IF(mVal<>"", mVal, "—"))))'
    return [
        f'=IF(IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 2, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 2, FALSE), ""))="", "—", IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 2, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 2, FALSE), "")))',
        f'=IF(IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 4, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 4, FALSE), ""))="", "—", IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 4, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 4, FALSE), "")))',
        f'=IF(B{r}="High Priest", "Priest", IF(OR(B{r}="Paladin", AND(B{r}="Lord Knight", C{r}="Tank")), "Tank", IF(IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 7, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 7, FALSE), ""))="UTILITY", "Other", "DPS")))',
        "PASS",
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 3, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 3, FALSE), "")), IF(OR(v="", v="—", v=0), "—", VALUE(v)))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 8, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 8, FALSE), "")), IF(OR(v="", v="—", v=0), "—", VALUE(v)))',
        f'=LET(atk, IFERROR(VALUE(IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 9, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 9, FALSE), ""))), 0), matk, IFERROR(VALUE(IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 10, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 10, FALSE), ""))), 0), m, MAX(atk, matk), IF(m>0, m, "—"))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 11, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 11, FALSE), "")), IF(OR(v="", v="—", v=0), "—", VALUE(v)))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 12, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 12, FALSE), "")), IF(OR(v="", v="—", v=0), "—", VALUE(v)))',
        f'=LET(cls, B{r}, p, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 13, FALSE), ""), m, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 14, FALSE), ""), isHybrid, {hybrid_cond}, isMagic, {magic_cond}, fmt, {fmt_lambda}, pVal, fmt(p), mVal, fmt(m), {pair_select})',
        f'=LET(cls, B{r}, p, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 15, FALSE), ""), m, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 16, FALSE), ""), isHybrid, {hybrid_cond}, isMagic, {magic_cond}, fmt, {fmt_lambda}, pVal, fmt(p), mVal, fmt(m), {pair_select})',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 17, FALSE), ""), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 18, FALSE), ""), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 19, FALSE), ""), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 20, FALSE), ""), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 21, FALSE), ""), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 22, FALSE), ""), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 23, FALSE), ""), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 24, FALSE), ""), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 25, FALSE), ""), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 26, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 26, FALSE), "")), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 27, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 27, FALSE), "")), IF(OR(v="", v="—"), "—", v))',
        f'=LET(v, IFERROR(VLOOKUP($A{r}, DB!$A:$AC, 28, FALSE), IFERROR(VLOOKUP("[SSR]-" & $A{r}, DB!$A:$AC, 28, FALSE), "")), IF(OR(v="", v="—"), "—", v))',
    ]


def _resolve_aux_row_for_replacement(ws, old_ign: str, fallback_row: int) -> int:
    """Resolves the 1-based row of `old_ign` on an auxiliary worksheet (Guidelines/Attendance), falling back to `fallback_row` in mocks."""
    try:
        col_a = _paced_call(ws.col_values, 1)
        if isinstance(col_a, list) and len(col_a) > 1 and all(isinstance(x, str) for x in col_a[:2]):
            target_clean = clean_pilot_name(old_ign).strip().lower()
            for idx, val in enumerate(col_a, start=1):
                if idx == 1 or not val or not val.strip():
                    continue
                if clean_pilot_name(val).strip().lower() == target_clean:
                    return idx
    except Exception:
        pass
    return fallback_row


def _resolve_aux_row_for_new_member(ws, new_ign: str, fallback_row: int, active_igns_clean: Optional[set] = None) -> int:
    """
    Resolves a safe row for `new_ign` on an auxiliary worksheet (Guidelines/Attendance) without overwriting
    an active member if the DB tab was sorted independently of the auxiliary tab.
    """
    try:
        col_a = _paced_call(ws.col_values, 1)
        if isinstance(col_a, list) and len(col_a) > 1 and all(isinstance(x, str) for x in col_a[:2]):
            new_clean = clean_pilot_name(new_ign).strip().lower()
            for idx, val in enumerate(col_a, start=1):
                if idx == 1 or not val or not val.strip():
                    continue
                if clean_pilot_name(val).strip().lower() == new_clean:
                    return idx
            # Check if fallback_row is already blank or occupied by an inactive ghost
            fb_val = col_a[fallback_row - 1].strip() if fallback_row - 1 < len(col_a) else ""
            if not fb_val:
                return fallback_row
            if active_igns_clean is not None and clean_pilot_name(fb_val).strip().lower() not in active_igns_clean:
                return fallback_row
            # Find first blank or inactive ghost row in 2..151
            for r in range(2, 152):
                cell_v = col_a[r - 1].strip() if r - 1 < len(col_a) else ""
                if not cell_v:
                    return r
            if active_igns_clean is not None:
                for r in range(2, 152):
                    cell_v = col_a[r - 1].strip() if r - 1 < len(col_a) else ""
                    if cell_v and clean_pilot_name(cell_v).strip().lower() not in active_igns_clean:
                        return r
    except Exception:
        pass
    return fallback_row


def sort_db_roster_by_gear_rating(sh, db_ws=None, guild_id: Optional[str] = None) -> bool:
    """
    Atomically sorts DB!A2:AH151 by Gear Rating descending (Col C DESC, Col A ASC) using Google Sheets'
    native server-side `sortRange` API, and immediately synchronizes `public.guild_roster_slots` in
    Supabase so SQL `sheet_row` (2..151) and `slot_number` (1..150) match the sorted sheet order.
    """
    try:
        if db_ws is None and sh is not None:
            db_ws = sh.worksheet("DB")
        ws_id = getattr(db_ws, "id", None)
        if not isinstance(ws_id, int) or sh is None or not hasattr(sh, "batch_update"):
            # Mock worksheet in unit tests -> skip native sortRange & SQL slot re-indexing
            return False

        from services.sheets_queue import pace_sheets_api_call

        sort_req = {
            "requests": [
                {
                    "sortRange": {
                        "range": {
                            "sheetId": ws_id,
                            "startRowIndex": 1,
                            "endRowIndex": 151,
                            "startColumnIndex": 0,
                            "endColumnIndex": 34,
                        },
                        "sortSpecs": [
                            {"dimensionIndex": 2, "sortOrder": "DESCENDING"},
                            {"dimensionIndex": 0, "sortOrder": "ASCENDING"},
                        ],
                    }
                }
            ]
        }
        pace_sheets_api_call(sh.batch_update, sort_req)

        # Immediately synchronize public.guild_roster_slots in Supabase with post-sort DB!A2:A151
        try:
            from services import supabase_service
            col_a_rows = pace_sheets_api_call(db_ws.get_values, "A2:A151") or []
            resolved_gid = guild_id or supabase_service.get_sql_roster_capacity().get("guild_id")
            if resolved_gid:
                active_members = supabase_service.get_all_active_members_sql(resolved_gid)
                ign_to_member_id = {
                    clean_pilot_name(m["ign"]).strip().lower(): m["id"]
                    for m in active_members
                    if m.get("ign") and m.get("id")
                }
                conn = supabase_service.get_pg_connection()
                if conn:
                    try:
                        with conn.cursor() as cur:
                            # Temporarily clear member_id to avoid unique constraint collisions during row permutation
                            cur.execute(
                                """
                                UPDATE public.guild_roster_slots
                                SET member_id = NULL,
                                    slot_state = 'AVAILABLE',
                                    updated_at = now()
                                WHERE guild_id = %s AND sheet_row BETWEEN 2 AND 151
                                """,
                                (resolved_gid,),
                            )
                            used_member_ids = set()
                            for idx in range(150):
                                s_row = idx + 2
                                s_num = idx + 1
                                raw_ign = str(col_a_rows[idx][0]).strip() if idx < len(col_a_rows) and col_a_rows[idx] and col_a_rows[idx][0] else ""
                                m_id = ign_to_member_id.get(clean_pilot_name(raw_ign).strip().lower()) if raw_ign else None
                                if m_id and m_id not in used_member_ids:
                                    used_member_ids.add(m_id)
                                    cur.execute(
                                        """
                                        UPDATE public.guild_roster_slots
                                        SET member_id = %s,
                                            slot_state = 'OCCUPIED',
                                            notes = %s,
                                            updated_at = now()
                                        WHERE guild_id = %s AND slot_number = %s
                                        """,
                                        (m_id, f"Auto-sorted DB row {s_row} ({raw_ign})", resolved_gid, s_num),
                                    )
                        conn.commit()
                    finally:
                        conn.close()
        except Exception as e_slot_sync:
            logger.warning(f"Note syncing guild_roster_slots after DB Gear Rating sort: {e_slot_sync}")

        logger.info("✅ Auto-sorted DB!A2:AH151 by highest Gear Rating and synchronized SQL roster slots.")
        return True
    except Exception as e:
        logger.warning(f"Auto-sort DB by Gear Rating failed: {e}")
        return False


def _clear_attendance_row_history(att_tab, target_row: int, safe_new_ign: str) -> None:
    """Updates Attendance!A{target_row}, preserves standard B:J summary formulas, and clears stale event cells K.. on that row (B05-F13)."""
    _paced_call(att_tab.update_acell, f"A{target_row}", safe_new_ign)
    try:
        row_vals_fn = getattr(att_tab, "row_values", None)
        existing_row = _paced_call(row_vals_fn, target_row) if callable(row_vals_fn) else None
        if not existing_row:
            get_vals_fn = getattr(att_tab, "get_values", None)
            if callable(get_vals_fn):
                fetched = _paced_call(get_vals_fn, f"A{target_row}:ZZ{target_row}")
                existing_row = fetched[0] if fetched and isinstance(fetched, list) else []
        num_cols_to_clear = max(len(existing_row) - 1, 25) if existing_row else 25
        end_col_a1 = gspread.utils.rowcol_to_a1(target_row, num_cols_to_clear + 1)
        r = target_row
        att_formulas = [
            f'=IFERROR(VLOOKUP($A{r}, DB!$A:$S, 2, FALSE), "—")',
            f'=IFERROR(VLOOKUP($A{r}, Guidelines!$A:$D, 4, FALSE), "—")',
            f'=COUNTA($K{r}:$ZZ{r})',
            f'=COUNTIF($K{r}:$ZZ{r}, "Absent") + COUNTIF($K{r}:$ZZ{r}, "*❌*")',
            f'=COUNTIF($K{r}:$ZZ{r}, "Excused") + COUNTIF($K{r}:$ZZ{r}, "*⚠️*")',
            f'=COUNTIF($K{r}:$ZZ{r}, "Late") + COUNTIF($K{r}:$ZZ{r}, "*⏰*")',
            f'=COUNTIF($K{r}:$ZZ{r}, "Incomplete") + COUNTIF($K{r}:$ZZ{r}, "*⏳*")',
            f'=COUNTIF($K{r}:$ZZ{r}, "AFK") + COUNTIF($K{r}:$ZZ{r}, "*💤*")',
            f'=IF(D{r}=0, 1, (D{r}-E{r}-I{r})/D{r})',
        ]
        extra_clear = [""] * max(num_cols_to_clear - len(att_formulas), 0)
        row_payload = (att_formulas + extra_clear)[:num_cols_to_clear]
        _paced_call(
            att_tab.batch_update,
            [{"range": f"B{target_row}:{end_col_a1}", "values": [row_payload]}],
            value_input_option="USER_ENTERED",
        )
    except Exception as e_att_clear:
        logger.debug(f"Attendance row history clear note at row {target_row}: {e_att_clear}")


def replace_roster_member(
    old_ign: str,
    target_row: int,
    new_member_data: dict,
    officer_name: str = "Officer",
    custom_sheet_id: Optional[str] = None
) -> dict:
    """
    Replaces the selected roster row and updates related sheets; reports required-step failures:
    1. Serializes mutations under _ROSTER_MUTATION_LOCK and verifies current occupant & duplicate IGNs (B05-F14).
    2. Snapshots full A:AH row (including Q:Y modifiers & AC:AH census) to ARCHIVE tab and aborts if archive fails (B05-F13).
    3. Clears old member from GL Lineup party boxes and Guild Auction tab bids.
    4. Resets full A:AH row in DB tab (A:G, H:Y, Z:AB, AC:AH) with formula-injection sanitization (B05-F13, B05-F17).
    5. Updates Guidelines!A{target_row} and Attendance!A{target_row} while clearing old Attendance row history (B05-F13).
    """
    if target_row < 2 or target_row > 151:
        return {"success": False, "error": f"Invalid target_row {target_row}. Must be between 2 and 151."}

    new_ign = str(new_member_data.get("ign", "")).strip()
    new_class = str(new_member_data.get("class", "")).strip()
    if not new_ign:
        return {"success": False, "error": "Missing new recruit IGN."}
    if not old_ign or not str(old_ign).strip():
        return {"success": False, "error": "Missing displaced member IGN."}

    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return {"success": False, "error": "Google Sheets client unavailable."}

    with _ROSTER_MUTATION_LOCK:
        try:
            sh = _paced_call(client.open_by_key, sheet_id)
            db_ws = _paced_call(sh.worksheet, "DB")

            # 1. Fetch full row A:AH for occupant verification and complete snapshot (B05-F13, B05-F14)
            old_row_data = _paced_call(db_ws.get_values, f"A{target_row}:AH{target_row}")
            old_cells = old_row_data[0] if old_row_data and len(old_row_data) > 0 else []

            actual_ign = str(old_cells[0]).strip() if len(old_cells) > 0 and old_cells[0] else ""
            expected_clean = clean_pilot_name(old_ign).strip().lower()
            actual_clean = clean_pilot_name(actual_ign).strip().lower()
            expected_norm = normalize_ign_string(expected_clean)
            actual_norm = normalize_ign_string(actual_clean)

            if not actual_ign or (
                actual_clean != expected_clean
                and (not expected_norm or actual_norm != expected_norm)
            ):
                return {
                    "success": False,
                    "error": (
                        f"Roster row {target_row} occupant mismatch: expected '{old_ign}', "
                        f"found '{actual_ign or 'EMPTY'}'."
                    ),
                }

            # Check duplicate new_ign across DB!A2:A151 before mutating (B05-F14)
            new_clean = clean_pilot_name(new_ign).strip().lower()
            new_norm = normalize_ign_string(new_clean)
            try:
                roster_col_a = _paced_call(db_ws.get_values, "A2:A151") or []
                if len(roster_col_a) > 1:
                    for idx_zero, r_a in enumerate(roster_col_a):
                        r_num = idx_zero + 2
                        if r_num == target_row or not r_a or not str(r_a[0]).strip():
                            continue
                        existing_ign = clean_pilot_name(str(r_a[0]).strip()).strip().lower()
                        if existing_ign == new_clean or (new_norm and normalize_ign_string(existing_ign) == new_norm):
                            return {
                                "success": False,
                                "error": f"Recruit IGN '{new_ign}' already exists at DB row {r_num}.",
                            }
            except Exception:
                pass

            snapshot_ign = actual_ign
            col_b_val = old_cells[1].strip() if len(old_cells) > 1 and old_cells[1] else ""
            col_d_val = old_cells[3].strip() if len(old_cells) > 3 and old_cells[3] else ""
            snapshot_class = col_b_val if (col_b_val and not col_b_val.startswith("=")) else col_d_val
            snapshot_gear = old_cells[2].strip() if len(old_cells) > 2 else ""
            snapshot_build = col_d_val if (col_b_val and not col_b_val.startswith("=")) else (old_cells[5].strip() if len(old_cells) > 5 else "")
            snapshot_title = old_cells[4].strip() if len(old_cells) > 4 else ""
            snapshot_role = old_cells[6].strip() if len(old_cells) > 6 else ""

            enh_wep = old_cells[25].strip() if len(old_cells) > 25 else ""
            enh_arm = old_cells[26].strip() if len(old_cells) > 26 else ""
            enh_acc = old_cells[27].strip() if len(old_cells) > 27 else ""
            enh_summary = f"{enh_wep}/{enh_arm}/{enh_acc}".strip("/")

            stats_dict = {}
            stat_names = [
                "hp", "atk", "matk", "p_def", "m_def", "pdmg", "mdmg", "patk_pct", "matk_pct",
                "pvp_pdmg", "pvp_mdmg", "pvp_pdmg_red", "pvp_mdmg_red", "crit_dmg",
                "crit_res", "ignore_pdef", "ignore_mdef", "skill_dmg_red",
            ]
            for s_idx, s_name in enumerate(stat_names):
                c_idx = 7 + s_idx
                stats_dict[s_name] = old_cells[c_idx].strip() if len(old_cells) > c_idx else ""

            census_names = ["ult_checkbox", "ult_response", "card_hydra", "card_skel", "card_both", "card_none"]
            for c_offset, c_name in enumerate(census_names):
                c_idx = 28 + c_offset
                stats_dict[c_name] = old_cells[c_idx] if len(old_cells) > c_idx else ""

            member_snapshot = {
                "ign": snapshot_ign,
                "class": snapshot_class,
                "gear_rating": snapshot_gear,
                "title": snapshot_title,
                "build": snapshot_build,
                "role": snapshot_role,
                "enhancements": enh_summary,
                "replaced_by_ign": new_ign,
                "officer": officer_name,
                "stats": stats_dict
            }

            worksheets_list = _paced_call(sh.worksheets)

            # 2. Archive displaced member — abort if archiving fails (B05-F13)
            if not archive_displaced_member(sh, member_snapshot, worksheets=worksheets_list):
                return {
                    "success": False,
                    "error": f"Failed to archive displaced member '{snapshot_ign}' to ARCHIVE tab; replacement aborted.",
                }

            # 3. Clear old member from GL Lineups
            target_old_clean = clean_pilot_name(snapshot_ign).lower().strip()
            gl_cleared = 0
            try:
                lineup_ws = None
                for ws in worksheets_list:
                    if ws.title.lower() in ("gl", "line-up", "lineup", "guild lineup"):
                        lineup_ws = ws
                        break
                if lineup_ws:
                    gl_data = _paced_call(lineup_ws.get_all_values)
                    gl_updates = []
                    for r_idx, row in enumerate(gl_data):
                        for c_idx, cell in enumerate(row):
                            if cell and clean_pilot_name(cell).lower() == target_old_clean:
                                col_letter = gspread.utils.rowcol_to_a1(r_idx + 1, c_idx + 1)
                                gl_updates.append({"range": col_letter, "values": [[""]]})
                    if gl_updates:
                        _paced_call(lineup_ws.batch_update, gl_updates)
                        gl_cleared = len(gl_updates)
                        logger.info(f"🧹 Cleared '{snapshot_ign}' from {gl_cleared} GL party box slot(s).")
            except Exception as e_gl:
                logger.warning(f"Error scrubbing GL lineups: {e_gl}")

            # 4. Clear old member from Guild Auction tab
            auc_cleared = 0
            try:
                auction_tab_name = getattr(config, "GUILD_AUCTION_SHEET_TAB", "Guild Auction")
                auc_ws = None
                for ws in worksheets_list:
                    if ws.title.lower() == auction_tab_name.lower():
                        auc_ws = ws
                        break
                if auc_ws:
                    auc_data = _paced_call(auc_ws.get_all_values)
                    auc_updates = []
                    for r_idx, row in enumerate(auc_data[1:], start=2):
                        if len(row) > 1 and row[1] and clean_pilot_name(row[1]).lower() == target_old_clean:
                            auc_updates.append({"range": f"B{r_idx}", "values": [[""]]})
                    if auc_updates:
                        _paced_call(auc_ws.batch_update, auc_updates)
                        auc_cleared = len(auc_updates)
                        logger.info(f"🧹 Cleared '{snapshot_ign}' from {auc_cleared} Auction bid slot(s).")
            except Exception as e_auc:
                logger.warning(f"Error scrubbing auction tab: {e_auc}")

            # 5. Batched Overwrite & Full A:AH Ghost Stats/Modifiers/Census Wipeout in DB tab (B05-F13, B05-F17)
            safe_new_ign = sanitize_sheet_cell_text(new_ign)
            safe_new_class = sanitize_sheet_cell_text(new_class)
            db_updates = [
                {"range": f"A{target_row}:G{target_row}", "values": [[safe_new_ign, safe_new_class, "", "", "", "", ""]]},
                {"range": f"H{target_row}:P{target_row}", "values": [[""] * 9]},
                {"range": f"Q{target_row}:Y{target_row}", "values": [[""] * 9]},
                {"range": f"Z{target_row}:AB{target_row}", "values": [["", "", ""]]},
                {"range": f"AC{target_row}:AH{target_row}", "values": [[False, "", "", "", "", ""]]},
            ]
            _paced_call(db_ws.batch_update, db_updates, value_input_option="USER_ENTERED")

            # 6. Update Guidelines and Attendance tabs (resolve displaced member row by IGN + clear Attendance event history)
            try:
                gl_tab = _paced_call(sh.worksheet, "Guidelines")
                gl_row = _resolve_aux_row_for_replacement(gl_tab, snapshot_ign, target_row)
                _paced_call(gl_tab.update_acell, f"A{gl_row}", safe_new_ign)
            except Exception:
                pass

            try:
                att_tab = _paced_call(sh.worksheet, "Attendance")
                att_row = _resolve_aux_row_for_replacement(att_tab, snapshot_ign, target_row)
                _clear_attendance_row_history(att_tab, att_row, safe_new_ign)
            except Exception:
                pass

            clear_sheet_mapping_cache()

            # 7. Dual-Write to Supabase PostgreSQL (Fail-Safe)
            try:
                from services.supabase_service import replace_member_in_supabase
                replace_member_in_supabase(snapshot_ign, new_member_data, officer_name=officer_name)
            except Exception as e_sb:
                logger.warning(f"Dual-write to Supabase skipped or failed during roster replacement: {e_sb}")

            # 8. Auto-sort DB by highest Gear Rating and re-index SQL roster slots
            sort_db_roster_by_gear_rating(sh, db_ws)

            logger.info(f"✅ Roster replacement complete at Row {target_row}: Displaced '{snapshot_ign}' ➔ New '{new_ign}' ({new_class})")
            return {
                "success": True,
                "row": target_row,
                "old_ign": snapshot_ign,
                "new_ign": new_ign,
                "new_class": new_class,
                "gl_cleared": gl_cleared,
                "auc_cleared": auc_cleared,
                "error": None
            }
        except Exception as err:
            logger.error(f"Error replacing roster member: {err}", exc_info=True)
            return {"success": False, "error": str(err)}


def add_new_roster_member_at_row(
    target_row: int,
    new_member_data: dict,
    officer_name: str = "Officer",
    custom_sheet_id: Optional[str] = None
) -> dict:
    """
    Writes a new member into target_row when the roster has vacant capacity (< 150 members).
    Verifies row vacancy and duplicate IGNs under _ROSTER_MUTATION_LOCK (B05-F14) and initializes clean A:AH stats (B05-F13, B05-F17).
    """
    if target_row < 2 or target_row > 151:
        return {"success": False, "error": f"Invalid target_row {target_row}. Must be between 2 and 151."}

    new_ign = str(new_member_data.get("ign", "")).strip()
    new_class = str(new_member_data.get("class", "")).strip()
    if not new_ign:
        return {"success": False, "error": "Missing new recruit IGN."}

    sheet_id = custom_sheet_id or getattr(config, "MASTER_ROSTER_SHEET_ID", "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE")
    _guard_sheets_mutation(sheet_id, "replace_roster_member")
    client = get_gspread_client()
    if not client:
        return {"success": False, "error": "Google Sheets client unavailable."}

    with _ROSTER_MUTATION_LOCK:
        try:
            sh = _paced_call(client.open_by_key, sheet_id)
            db_ws = _paced_call(sh.worksheet, "DB")

            # Verify target_row is currently vacant and new_ign is not duplicated (B05-F14)
            new_clean = clean_pilot_name(new_ign).strip().lower()
            new_norm = normalize_ign_string(new_clean)
            row_check = _paced_call(db_ws.get_values, f"A{target_row}:A{target_row}") or []
            current_occupant = str(row_check[0][0]).strip() if row_check and row_check[0] and row_check[0][0] else ""
            if current_occupant and is_valid_member_ign(current_occupant):
                # Verify if current_occupant is an active SQL member or an inactive ghost
                occ_clean = clean_pilot_name(current_occupant).strip().lower()
                active_igns = None
                try:
                    from services import supabase_service
                    active_sql_members = supabase_service.get_all_active_members_sql()
                    if active_sql_members:
                        active_igns = {clean_pilot_name(m["ign"]).strip().lower() for m in active_sql_members}
                except Exception:
                    active_igns = None

                if active_igns is None or occ_clean in active_igns:
                    return {
                        "success": False,
                        "error": f"Roster row {target_row} is already occupied by '{current_occupant}'.",
                    }
                else:
                    # Current occupant is Inactive in SQL: archive to ARCHIVE tab and reclaim slot
                    logger.info(f"Target row {target_row} occupied by inactive ghost '{current_occupant}'. Archiving before assigning new member.")
                    old_row_data = _paced_call(db_ws.get_values, f"A{target_row}:AH{target_row}") or []
                    old_full = old_row_data[0] if old_row_data else []
                    snapshot = {
                        "ign": current_occupant,
                        "class": old_full[1] if len(old_full) > 1 else "N/A",
                        "gear_rating": old_full[2] if len(old_full) > 2 else "",
                        "title": old_full[4] if len(old_full) > 4 else "",
                        "build": old_full[5] if len(old_full) > 5 else "",
                        "role": old_full[6] if len(old_full) > 6 else "",
                        "enhancements": ", ".join(old_full[25:28]) if len(old_full) > 27 else "",
                        "replaced_by": new_ign,
                        "officer": officer_name,
                        "stats_json": str(old_full),
                    }
                    archive_displaced_member(sh, snapshot)
                    try:
                        att_ws = _paced_call(sh.worksheet, "Attendance")
                        ghost_att_row = _resolve_aux_row_for_replacement(att_ws, current_occupant, target_row)
                        _paced_call(att_ws.update_acell, f"A{ghost_att_row}", "")
                    except Exception:
                        pass

            try:
                roster_col_a = _paced_call(db_ws.get_values, "A2:A151") or []
                if len(roster_col_a) > 1:
                    for idx_zero, r_a in enumerate(roster_col_a):
                        r_num = idx_zero + 2
                        if not r_a or not str(r_a[0]).strip():
                            continue
                        existing_raw = str(r_a[0]).strip()
                        if r_num == target_row and is_valid_member_ign(existing_raw):
                            return {
                                "success": False,
                                "error": f"Roster row {target_row} is already occupied by '{existing_raw}'.",
                            }
                        existing_ign = clean_pilot_name(existing_raw).strip().lower()
                        if existing_ign == new_clean or (new_norm and normalize_ign_string(existing_ign) == new_norm):
                            return {
                                "success": False,
                                "error": f"Recruit IGN '{new_ign}' already exists at DB row {r_num}.",
                            }
            except Exception:
                pass

            safe_new_ign = sanitize_sheet_cell_text(new_ign)
            safe_new_class = sanitize_sheet_cell_text(new_class)
            db_updates = [
                {"range": f"A{target_row}:G{target_row}", "values": [[safe_new_ign, safe_new_class, "", "", "", "", ""]]},
                {"range": f"H{target_row}:P{target_row}", "values": [[""] * 9]},
                {"range": f"Q{target_row}:Y{target_row}", "values": [[""] * 9]},
                {"range": f"Z{target_row}:AB{target_row}", "values": [["", "", ""]]},
                {"range": f"AC{target_row}:AH{target_row}", "values": [[False, "", "", "", "", ""]]},
            ]
            _paced_call(db_ws.batch_update, db_updates, value_input_option="USER_ENTERED")

            active_igns_for_aux = None
            try:
                from services import supabase_service as _sb_aux
                _act_sql = _sb_aux.get_all_active_members_sql()
                if _act_sql:
                    active_igns_for_aux = {clean_pilot_name(m["ign"]).strip().lower() for m in _act_sql}
            except Exception:
                active_igns_for_aux = None

            try:
                gl_tab = _paced_call(sh.worksheet, "Guidelines")
                gl_row = _resolve_aux_row_for_new_member(gl_tab, safe_new_ign, target_row, active_igns_for_aux)
                _paced_call(gl_tab.update_acell, f"A{gl_row}", safe_new_ign)
                if isinstance(getattr(gl_tab, "id", None), int):
                    b_check = _paced_call(gl_tab.get_values, f"B{gl_row}:B{gl_row}", value_render_option="FORMULA") or [[]]
                    if not (b_check and b_check[0] and str(b_check[0][0]).startswith("=")):
                        _paced_call(
                            gl_tab.batch_update,
                            [{"range": f"B{gl_row}:X{gl_row}", "values": [_build_guidelines_row_formulas(gl_row)]}],
                            value_input_option="USER_ENTERED",
                        )
            except Exception:
                pass

            try:
                att_tab = _paced_call(sh.worksheet, "Attendance")
                att_row = _resolve_aux_row_for_new_member(att_tab, safe_new_ign, target_row, active_igns_for_aux)
                _clear_attendance_row_history(att_tab, att_row, safe_new_ign)
            except Exception:
                pass

            clear_sheet_mapping_cache()

            # Dual-Write to Supabase PostgreSQL (Fail-Safe)
            try:
                from services.supabase_service import sync_member_profile_to_supabase
                sync_member_profile_to_supabase(new_ign, {"class": new_class})
            except Exception as e_sb:
                if "CRITICAL ISOLATION BREACH" in str(e_sb):
                    raise
                logger.warning(f"Dual-write to Supabase skipped or failed during new member add: {e_sb}")

            # Auto-sort DB by highest Gear Rating and re-index SQL roster slots
            sort_db_roster_by_gear_rating(sh, db_ws)

            logger.info(f"✅ Added new member '{new_ign}' ({new_class}) to vacant Row {target_row}.")
            return {"success": True, "row": target_row, "new_ign": new_ign, "new_class": new_class, "error": None}
        except Exception as e:
            if "CRITICAL ISOLATION BREACH" in str(e):
                raise
            logger.error(f"Error adding new roster member: {e}", exc_info=True)
            return {"success": False, "error": str(e)}


async def replace_roster_member_async(old_ign: str, target_row: int, new_member_data: dict, officer_name: str = "Officer") -> dict:
    """Non-blocking async wrapper for replace_roster_member."""
    import asyncio
    return await asyncio.to_thread(replace_roster_member, old_ign, target_row, new_member_data, officer_name)


async def add_new_roster_member_at_row_async(target_row: int, new_member_data: dict, officer_name: str = "Officer") -> dict:
    """Non-blocking async wrapper for add_new_roster_member_at_row."""
    import asyncio
    return await asyncio.to_thread(add_new_roster_member_at_row, target_row, new_member_data, officer_name)


async def get_roster_occupancy_async() -> dict:
    """Non-blocking async wrapper for get_roster_occupancy."""
    import asyncio
    return await asyncio.to_thread(get_roster_occupancy)


async def fuzzy_match_roster_member_async(query: str) -> List[dict]:
    """Non-blocking async wrapper for fuzzy_match_roster_member."""
    import asyncio
    return await asyncio.to_thread(fuzzy_match_roster_member, query)
