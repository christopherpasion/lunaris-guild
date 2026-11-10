import json
import logging
import gspread
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional, Union

import config
import database
from services.sheets import get_gspread_client

logger = logging.getLogger("GLAbsentSync")

UTC7 = timezone(timedelta(hours=7))
SPREADSHEET_ID = config.MASTER_ROSTER_SHEET_ID
GL_TAB_NAME = "LINEUP"
ATTENDANCE_TAB_NAME = "Attendance"
ATTENDANCE_GID = 69905909

def get_lineup_worksheet(sh):
    """Retrieves the lineup worksheet, checking for LINEUP first, then falling back to GL."""
    for name in ("LINEUP", "GL"):
        try:
            return sh.worksheet(name)
        except Exception:
            pass
    return sh.worksheet("LINEUP")

def resolve_active_gl_date_utc7() -> str:
    """
    Returns the active Guild League date (YYYY-MM-DD) in game timezone (UTC+7).
    If today is Tuesday (weekday 1) or Thursday (weekday 3), returns today.
    Otherwise, returns the next upcoming Tuesday or Thursday.
    """
    now = datetime.now(UTC7)
    weekday = now.weekday()
    
    if weekday in (1, 3):
        return now.strftime("%Y-%m-%d")
        
    for d in range(1, 8):
        future_dt = now + timedelta(days=d)
        if future_dt.weekday() in (1, 3):
            return future_dt.strftime("%Y-%m-%d")
            
    return now.strftime("%Y-%m-%d")

def ensure_gl_roster_formulas():
    """
    Ensures LINEUP!Q26:R32 (UNDECIDED) and LINEUP!Q34:R48 (ABSENT) contain the live dynamic formulas
    connecting the Attendance tab directly to the LINEUP tab, and ensures the spreadsheet
    timezone is set to Asia/Manila.
    """
    try:
        gc = get_gspread_client()
        sh = gc.open_by_key(SPREADSHEET_ID)
        
        # 1. Check & ensure timezone
        if sh.timezone != "Asia/Manila":
            sh.batch_update({
                "requests": [{
                    "updateSpreadsheetProperties": {
                        "properties": {"timeZone": "Asia/Manila"},
                        "fields": "timeZone"
                    }
                }]
            })
            logger.info("Spreadsheet timezone updated to Asia/Manila.")
            
        ws_gl = get_lineup_worksheet(sh)

        # 2. Populate live formulas in Q27:R33 for UNDECIDED (7 slots)
        undecided_start = 27
        undecided_slots = 7
        undecided_end = undecided_start + undecided_slots - 1
        undecided_rows = []
        for slot_idx in range(1, undecided_slots + 1):
            row_num = undecided_start + slot_idx - 1
            name_formula = (
                f'=IFERROR(INDEX(LET(\n'
                f'  target_date, TEXT(TODAY() + CHOOSE(WEEKDAY(TODAY()), 0, 1, 0, 1, 0, 2, 1), "yyyy-mm-dd"),\n'
                f'  headers, Attendance!$K$1:$ZZ$1,\n'
                f'  event_cols, FILTER(Attendance!$K$2:$ZZ$151, ISNUMBER(SEARCH(target_date, headers))),\n'
                f'  is_undecided, BYROW(event_cols, LAMBDA(r, COUNTIF(r, "Undecided") > 0)),\n'
                f'  FILTER(Attendance!$A$2:$A$151, is_undecided)\n'
                f'), {slot_idx}), "")'
            )
            icon_formula = (
                f'=IF(Q{row_num}="", "", IFERROR(LET(ign, TRIM(SUBSTITUTE(SUBSTITUTE(SUBSTITUTE(Q{row_num}, "👑", ""), "⭐", ""), "★", "")), '
                f'IF(AND(VLOOKUP(ign, DB!$A$2:$AC$151, 29, FALSE)=TRUE, '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE)<>""), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 2, FALSE))), ""))'
            )
            undecided_rows.append([name_formula, icon_formula])
        ws_gl.update(range_name=f"Q{undecided_start}:R{undecided_end}", values=undecided_rows, value_input_option="USER_ENTERED")

        # 3. Populate live formulas in Q35:R50 for ABSENT (16 slots)
        absent_start = 35
        absent_slots = 16
        absent_end = absent_start + absent_slots - 1
        absent_rows = []
        for slot_idx in range(1, absent_slots + 1):
            row_num = absent_start + slot_idx - 1
            name_formula = (
                f'=IFERROR(INDEX(LET(\n'
                f'  target_date, TEXT(TODAY() + CHOOSE(WEEKDAY(TODAY()), 0, 1, 0, 1, 0, 2, 1), "yyyy-mm-dd"),\n'
                f'  headers, Attendance!$K$1:$ZZ$1,\n'
                f'  event_cols, FILTER(Attendance!$K$2:$ZZ$151, ISNUMBER(SEARCH(target_date, headers))),\n'
                f'  is_absent, BYROW(event_cols, LAMBDA(r, COUNTIF(r, "Absent") + COUNTIF(r, "Excused") + COUNTIF(r, "Incomplete") > 0)),\n'
                f'  FILTER(Attendance!$A$2:$A$151, is_absent)\n'
                f'), {slot_idx}), "")'
            )
            icon_formula = (
                f'=IF(Q{row_num}="", "", IFERROR(LET(ign, TRIM(SUBSTITUTE(SUBSTITUTE(SUBSTITUTE(Q{row_num}, "👑", ""), "⭐", ""), "★", "")), '
                f'IF(AND(VLOOKUP(ign, DB!$A$2:$AC$151, 29, FALSE)=TRUE, '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE)<>""), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 2, FALSE))), ""))'
            )
            absent_rows.append([name_formula, icon_formula])
        ws_gl.update(range_name=f"Q{absent_start}:R{absent_end}", values=absent_rows, value_input_option="USER_ENTERED")

        logger.info("Successfully refreshed dynamic formulas on GL!Q26:R33 (UNDECIDED) and GL!Q34:R50 (ABSENT).")
        return True
    except Exception as e:
        logger.error(f"Failed ensuring GL formulas: {e}", exc_info=True)
        return False

def ensure_woe_roster_formulas() -> bool:
    """
    Ensures WOE!L2:M9 (UNDECIDED) and WOE!L11:M26 (ABSENT) contain live dynamic formulas
    filtering the Attendance tab for the upcoming Sunday's Siege event.
    """
    try:
        gc = get_gspread_client()
        sh = gc.open_by_key(SPREADSHEET_ID)
        ws_woe = sh.worksheet("WOE")
        if ws_woe.col_count < 14:
            ws_woe.add_cols(14 - ws_woe.col_count)

        woe_undecided_rows = []
        for slot_idx in range(1, 8):
            row_num = 2 + slot_idx
            name_f = (
                f'=IFERROR(INDEX(LET(\n'
                f'  target_date, TEXT(TODAY() + CHOOSE(WEEKDAY(TODAY()), 0, 6, 5, 4, 3, 2, 1), "yyyy-mm-dd"),\n'
                f'  headers, Attendance!$K$1:$DK$1,\n'
                f'  woe_cols, FILTER(Attendance!$K$2:$DK$151, ISNUMBER(SEARCH(target_date, headers)) * ISNUMBER(SEARCH("Siege", headers))),\n'
                f'  is_undecided, BYROW(woe_cols, LAMBDA(r, COUNTIF(r, "Undecided") > 0)),\n'
                f'  FILTER(Attendance!$A$2:$A$151, is_undecided)\n'
                f'), {slot_idx}), "")'
            )
            icon_f = (
                f'=IF(L{row_num}="", "", IFERROR(LET(ign, TRIM(SUBSTITUTE(SUBSTITUTE(SUBSTITUTE(L{row_num}, "👑", ""), "⭐", ""), "★", "")), '
                f'IF(AND(VLOOKUP(ign, DB!$A$2:$AC$151, 29, FALSE)=TRUE, '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE)<>""), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 2, FALSE))), ""))'
            )
            woe_undecided_rows.append([name_f, icon_f])

        woe_absent_rows = []
        for slot_idx in range(1, 16):
            row_num = 11 + slot_idx
            name_f = (
                f'=IFERROR(INDEX(LET(\n'
                f'  target_date, TEXT(TODAY() + CHOOSE(WEEKDAY(TODAY()), 0, 6, 5, 4, 3, 2, 1), "yyyy-mm-dd"),\n'
                f'  headers, Attendance!$K$1:$DK$1,\n'
                f'  woe_cols, FILTER(Attendance!$K$2:$DK$151, ISNUMBER(SEARCH(target_date, headers)) * ISNUMBER(SEARCH("Siege", headers))),\n'
                f'  is_absent, BYROW(woe_cols, LAMBDA(r, COUNTIF(r, "Absent") + COUNTIF(r, "Excused") + COUNTIF(r, "Incomplete") > 0)),\n'
                f'  FILTER(Attendance!$A$2:$A$151, is_absent)\n'
                f'), {slot_idx}), "")'
            )
            icon_f = (
                f'=IF(L{row_num}="", "", IFERROR(LET(ign, TRIM(SUBSTITUTE(SUBSTITUTE(SUBSTITUTE(L{row_num}, "👑", ""), "⭐", ""), "★", "")), '
                f'IF(AND(VLOOKUP(ign, DB!$A$2:$AC$151, 29, FALSE)=TRUE, '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE)<>""), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 2, FALSE))), ""))'
            )
            woe_absent_rows.append([name_f, icon_f])

        ws_woe.update(range_name="L2:M2", values=[["UNDECIDED", ""]], value_input_option="USER_ENTERED")
        ws_woe.update(range_name="L3:M9", values=woe_undecided_rows, value_input_option="USER_ENTERED")
        ws_woe.update(range_name="L11:M11", values=[["ABSENT", ""]], value_input_option="USER_ENTERED")
        ws_woe.update(range_name="L12:M26", values=woe_absent_rows, value_input_option="USER_ENTERED")

        woe_sheet_id = ws_woe.id
        requests = [
            {"mergeCells": {"range": {"sheetId": woe_sheet_id, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 11, "endColumnIndex": 13}, "mergeType": "MERGE_ALL"}},
            {"repeatCell": {"range": {"sheetId": woe_sheet_id, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 11, "endColumnIndex": 13}, "cell": {"userEnteredFormat": {"backgroundColor": {"red": 165/255, "green": 243/255, "blue": 252/255}, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE", "textFormat": {"bold": True, "fontSize": 10}}}, "fields": "userEnteredFormat(backgroundColor,horizontalAlignment,verticalAlignment,textFormat)"}},
            {"mergeCells": {"range": {"sheetId": woe_sheet_id, "startRowIndex": 10, "endRowIndex": 11, "startColumnIndex": 11, "endColumnIndex": 13}, "mergeType": "MERGE_ALL"}},
            {"repeatCell": {"range": {"sheetId": woe_sheet_id, "startRowIndex": 10, "endRowIndex": 11, "startColumnIndex": 11, "endColumnIndex": 13}, "cell": {"userEnteredFormat": {"backgroundColor": {"red": 252/255, "green": 165/255, "blue": 165/255}, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE", "textFormat": {"bold": True, "fontSize": 10}}}, "fields": "userEnteredFormat(backgroundColor,horizontalAlignment,verticalAlignment,textFormat)"}},
            {"updateBorders": {"range": {"sheetId": woe_sheet_id, "startRowIndex": 1, "endRowIndex": 9, "startColumnIndex": 11, "endColumnIndex": 13}, "top": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "bottom": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "left": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "right": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "innerHorizontal": {"style": "SOLID", "color": {"red": 0.8, "green": 0.8, "blue": 0.8}}, "innerVertical": {"style": "SOLID", "color": {"red": 0.8, "green": 0.8, "blue": 0.8}}}},
            {"updateBorders": {"range": {"sheetId": woe_sheet_id, "startRowIndex": 10, "endRowIndex": 26, "startColumnIndex": 11, "endColumnIndex": 13}, "top": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "bottom": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "left": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "right": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "innerHorizontal": {"style": "SOLID", "color": {"red": 0.8, "green": 0.8, "blue": 0.8}}, "innerVertical": {"style": "SOLID", "color": {"red": 0.8, "green": 0.8, "blue": 0.8}}}}
        ]
        sh.batch_update({"requests": requests})
        logger.info("Successfully refreshed dynamic formulas on WOE!L2:M9 (UNDECIDED) and WOE!L11:M26 (ABSENT).")
        return True
    except Exception as e:
        logger.error(f"Failed ensuring WOE formulas: {e}", exc_info=True)
        return False

def ensure_pz_roster_formulas() -> bool:
    """
    Ensures PZ!X2:Y9 (UNDECIDED) and PZ!X11:Y26 (ABSENT) contain live dynamic formulas
    filtering the Attendance tab for the upcoming Sunday's Polarity Zone event.
    """
    try:
        gc = get_gspread_client()
        sh = gc.open_by_key(SPREADSHEET_ID)
        ws_pz = sh.worksheet("PZ")
        if ws_pz.col_count < 26:
            ws_pz.add_cols(26 - ws_pz.col_count)

        pz_undecided_rows = []
        for slot_idx in range(1, 8):
            row_num = 2 + slot_idx
            name_f = (
                f'=IFERROR(INDEX(LET(\n'
                f'  target_date, TEXT(TODAY() + CHOOSE(WEEKDAY(TODAY()), 0, 6, 5, 4, 3, 2, 1), "yyyy-mm-dd"),\n'
                f'  headers, Attendance!$K$1:$DK$1,\n'
                f'  pz_cols, FILTER(Attendance!$K$2:$DK$151, ISNUMBER(SEARCH(target_date, headers)) * ISNUMBER(SEARCH("Polarity Zone", headers))),\n'
                f'  is_undecided, BYROW(pz_cols, LAMBDA(r, COUNTIF(r, "Undecided") > 0)),\n'
                f'  FILTER(Attendance!$A$2:$A$151, is_undecided)\n'
                f'), {slot_idx}), "")'
            )
            icon_f = (
                f'=IF(X{row_num}="", "", IFERROR(LET(ign, TRIM(SUBSTITUTE(SUBSTITUTE(SUBSTITUTE(X{row_num}, "👑", ""), "⭐", ""), "★", "")), '
                f'IF(AND(VLOOKUP(ign, DB!$A$2:$AC$151, 29, FALSE)=TRUE, '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE)<>""), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 2, FALSE))), ""))'
            )
            pz_undecided_rows.append([name_f, icon_f])

        pz_absent_rows = []
        for slot_idx in range(1, 16):
            row_num = 11 + slot_idx
            name_f = (
                f'=IFERROR(INDEX(LET(\n'
                f'  target_date, TEXT(TODAY() + CHOOSE(WEEKDAY(TODAY()), 0, 6, 5, 4, 3, 2, 1), "yyyy-mm-dd"),\n'
                f'  headers, Attendance!$K$1:$DK$1,\n'
                f'  pz_cols, FILTER(Attendance!$K$2:$DK$151, ISNUMBER(SEARCH(target_date, headers)) * ISNUMBER(SEARCH("Polarity Zone", headers))),\n'
                f'  is_absent, BYROW(pz_cols, LAMBDA(r, COUNTIF(r, "Absent") + COUNTIF(r, "Excused") + COUNTIF(r, "Incomplete") > 0)),\n'
                f'  FILTER(Attendance!$A$2:$A$151, is_absent)\n'
                f'), {slot_idx}), "")'
            )
            icon_f = (
                f'=IF(X{row_num}="", "", IFERROR(LET(ign, TRIM(SUBSTITUTE(SUBSTITUTE(SUBSTITUTE(X{row_num}, "👑", ""), "⭐", ""), "★", "")), '
                f'IF(AND(VLOOKUP(ign, DB!$A$2:$AC$151, 29, FALSE)=TRUE, '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE)<>""), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 3, FALSE), '
                f'VLOOKUP(VLOOKUP(ign, DB!$A$2:$B$151, 2, FALSE), DB!$H$155:$K$169, 2, FALSE))), ""))'
            )
            pz_absent_rows.append([name_f, icon_f])

        ws_pz.update(range_name="X2:Y2", values=[["UNDECIDED", ""]], value_input_option="USER_ENTERED")
        ws_pz.update(range_name="X3:Y9", values=pz_undecided_rows, value_input_option="USER_ENTERED")
        ws_pz.update(range_name="X11:Y11", values=[["ABSENT", ""]], value_input_option="USER_ENTERED")
        ws_pz.update(range_name="X12:Y26", values=pz_absent_rows, value_input_option="USER_ENTERED")

        pz_sheet_id = ws_pz.id
        pz_requests = [
            {"mergeCells": {"range": {"sheetId": pz_sheet_id, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 23, "endColumnIndex": 25}, "mergeType": "MERGE_ALL"}},
            {"repeatCell": {"range": {"sheetId": pz_sheet_id, "startRowIndex": 1, "endRowIndex": 2, "startColumnIndex": 23, "endColumnIndex": 25}, "cell": {"userEnteredFormat": {"backgroundColor": {"red": 165/255, "green": 243/255, "blue": 252/255}, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE", "textFormat": {"bold": True, "fontSize": 10}}}, "fields": "userEnteredFormat(backgroundColor,horizontalAlignment,verticalAlignment,textFormat)"}},
            {"mergeCells": {"range": {"sheetId": pz_sheet_id, "startRowIndex": 10, "endRowIndex": 11, "startColumnIndex": 23, "endColumnIndex": 25}, "mergeType": "MERGE_ALL"}},
            {"repeatCell": {"range": {"sheetId": pz_sheet_id, "startRowIndex": 10, "endRowIndex": 11, "startColumnIndex": 23, "endColumnIndex": 25}, "cell": {"userEnteredFormat": {"backgroundColor": {"red": 252/255, "green": 165/255, "blue": 165/255}, "horizontalAlignment": "CENTER", "verticalAlignment": "MIDDLE", "textFormat": {"bold": True, "fontSize": 10}}}, "fields": "userEnteredFormat(backgroundColor,horizontalAlignment,verticalAlignment,textFormat)"}},
            {"updateBorders": {"range": {"sheetId": pz_sheet_id, "startRowIndex": 1, "endRowIndex": 9, "startColumnIndex": 23, "endColumnIndex": 25}, "top": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "bottom": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "left": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "right": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "innerHorizontal": {"style": "SOLID", "color": {"red": 0.8, "green": 0.8, "blue": 0.8}}, "innerVertical": {"style": "SOLID", "color": {"red": 0.8, "green": 0.8, "blue": 0.8}}}},
            {"updateBorders": {"range": {"sheetId": pz_sheet_id, "startRowIndex": 10, "endRowIndex": 26, "startColumnIndex": 23, "endColumnIndex": 25}, "top": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "bottom": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "left": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "right": {"style": "SOLID", "color": {"red": 0.3, "green": 0.3, "blue": 0.3}}, "innerHorizontal": {"style": "SOLID", "color": {"red": 0.8, "green": 0.8, "blue": 0.8}}, "innerVertical": {"style": "SOLID", "color": {"red": 0.8, "green": 0.8, "blue": 0.8}}}}
        ]
        sh.batch_update({"requests": pz_requests})
        logger.info("Successfully refreshed dynamic formulas on PZ!X2:Y9 (UNDECIDED) and PZ!X11:Y26 (ABSENT).")
        return True
    except Exception as e:
        logger.error(f"Failed ensuring PZ formulas: {e}", exc_info=True)
        return False

def ensure_all_roster_formulas() -> bool:
    """Refreshes live dynamic formulas across active lineup sheets (GL for Guild League, WOE for Siege)."""
    gl_ok = ensure_gl_roster_formulas()
    woe_ok = ensure_woe_roster_formulas()
    return gl_ok and woe_ok

def ensure_gl_absent_formulas():
    """Alias for backwards compatibility."""
    return ensure_all_roster_formulas()

def record_loa_to_attendance_sheet(
    ign: str,
    target_date_utc7: Union[str, List[str], Dict[str, List[str]]],
    status: str,
    events: Optional[List[str]] = None,
    notes: str = ""
) -> Dict[str, Any]:
    """
    Directly marks or clears a member's LOA status on the Attendance tab.
    Attaches their reason as a cell note.
    Updating the Attendance tab immediately cascades to the GL tab's live formula.
    """
    try:
        gc = get_gspread_client()
        sh = gc.open_by_key(SPREADSHEET_ID)
        ws_att = sh.worksheet(ATTENDANCE_TAB_NAME)
        
        headers = ws_att.row_values(1)
        igns = ws_att.col_values(1)
        
        # Normalize IGN search
        ign_lower = ign.lower().strip()
        row_idx = None
        for idx, val in enumerate(igns, start=1):
            if val.lower().strip() == ign_lower:
                row_idx = idx
                break
                
        if not row_idx:
            logger.warning(f"Member IGN '{ign}' not found in Attendance tab Column A.")
            return {"success": False, "reason": f"IGN '{ign}' not found"}
            
        # Normalize target_date_utc7 and events into a unified {date_str: [event_keys]} mapping (B05-F09)
        effective_events = [str(e).strip().upper() for e in (events if events else ["ALL"]) if str(e).strip()]
        if not effective_events:
            effective_events = ["ALL"]

        date_to_events: Dict[str, List[str]] = {}
        if isinstance(target_date_utc7, dict):
            for d_raw, ev_list in target_date_utc7.items():
                d_key = str(d_raw).strip()
                if not d_key:
                    continue
                norm_evs = [str(e).strip().upper() for e in (ev_list or effective_events) if str(e).strip()]
                date_to_events[d_key] = norm_evs or effective_events
        elif isinstance(target_date_utc7, list):
            for item in target_date_utc7:
                item_str = str(item).strip()
                if not item_str:
                    continue
                if ":" in item_str:
                    d_str, ev_key = item_str.split(":", 1)
                    date_to_events.setdefault(d_str.strip(), []).append(ev_key.strip().upper())
                else:
                    date_to_events.setdefault(item_str, []).extend(effective_events)
        elif target_date_utc7:
            item_str = str(target_date_utc7).strip()
            if ":" in item_str:
                d_str, ev_key = item_str.split(":", 1)
                date_to_events.setdefault(d_str.strip(), []).append(ev_key.strip().upper())
            else:
                date_to_events[item_str] = list(effective_events)

        date_list = list(date_to_events.keys())

        def _header_matches_any_event(h_upper: str, active_evs: List[str]) -> bool:
            if "ALL" in active_evs:
                return True
            if "GUILD_LEAGUE" in active_evs and "GUILD LEAGUE" in h_upper:
                return True
            if "GUILD_LEAGUE_MATCH_1" in active_evs and "MATCH 1" in h_upper:
                return True
            if "GUILD_LEAGUE_MATCH_2" in active_evs and "MATCH 2" in h_upper:
                return True
            if "MIRROR_WORLD" in active_evs and "MIRROR" in h_upper:
                return True
            if "HAZY_FOREST" in active_evs and "HAZY" in h_upper:
                return True
            if "POLARITY_ZONE" in active_evs and "POLARITY" in h_upper:
                return True
            if "SIEGE" in active_evs and "SIEGE" in h_upper:
                return True
            return False

        target_cols = []
        for c_idx, h in enumerate(headers, start=1):
            h_upper = h.upper()
            for d, ev_list in date_to_events.items():
                if not h.startswith(d):
                    continue
                active_evs = ev_list if ev_list else effective_events
                if _header_matches_any_event(h_upper, active_evs):
                    target_cols.append(c_idx)
                    break

        if not target_cols:
            logger.warning(f"No event columns matched {target_date_utc7} for events {events}.")
            return {"success": False, "reason": "No matching event columns"}

        status_upper = status.upper()
        if status_upper == "CANCEL":
            new_val = "Present"
            note_val = ""
        elif status_upper == "INCOMPLETE":
            new_val = "Incomplete"
            note_val = f"Reason: {notes}\n(Via Discord LOA)" if notes else "Via Discord LOA"
        elif status_upper == "LATE":
            new_val = "Late"
            note_val = f"Reason: {notes}\n(Via Discord LOA)" if notes else "Via Discord LOA"
        elif status_upper == "UNDECIDED":
            new_val = "Undecided"
            note_val = f"🤔 Status: 50/50 Undecided\nReason: {notes}\n(Via Discord LOA)" if notes else "🤔 Status: 50/50 Undecided (Via Discord LOA)"
        elif status_upper == "EXCUSED":
            new_val = "Excused"
            note_val = f"Reason: {notes}\n(Via Discord LOA)" if notes else "Via Discord LOA"
        else:
            new_val = "Absent"
            note_val = f"Reason: {notes}\n(Via Discord LOA)" if notes else "Via Discord LOA"

        ws_sheet_id = getattr(ws_att, "id", None)
        effective_gid = ws_sheet_id if isinstance(ws_sheet_id, int) else ATTENDANCE_GID

        cell_updates = []
        note_requests = []
        for col_idx in target_cols:
            cell_a1 = gspread.utils.rowcol_to_a1(row_idx, col_idx)
            cell_updates.append({"range": cell_a1, "values": [[new_val]]})
            note_requests.append({
                "updateCells": {
                    "range": {
                        "sheetId": effective_gid,
                        "startRowIndex": row_idx - 1,
                        "endRowIndex": row_idx,
                        "startColumnIndex": col_idx - 1,
                        "endColumnIndex": col_idx
                    },
                    "rows": [{
                        "values": [{
                            "note": note_val
                        }]
                    }],
                    "fields": "note"
                }
            })

        if cell_updates:
            if hasattr(ws_att, "batch_update"):
                ws_att.batch_update(cell_updates, value_input_option="USER_ENTERED")
            else:
                for col_idx in target_cols:
                    ws_att.update_cell(row_idx, col_idx, new_val)
        if note_requests:
            sh.batch_update({"requests": note_requests})

        logger.info(f"Recorded LOA for '{ign}' on row {row_idx}, cols {target_cols} -> '{new_val}'.")

        # Immediately sync both UNDECIDED (GL!Q26:Q32) and ABSENT (GL!Q34:Q48) tables on GL
        try:
            sync_gl_roster_tables(date_list[0] if date_list else None)
        except Exception as e_sync:
            logger.warning(f"Error syncing GL roster tables after LOA write: {e_sync}")

        return {
            "success": True,
            "ign": ign,
            "row_idx": row_idx,
            "cols_updated": target_cols,
            "value": new_val
        }
    except Exception as e:
        logger.error(f"Failed recording LOA to Attendance sheet for '{ign}': {e}", exc_info=True)
        return {"success": False, "error": str(e)}


def _classify_gl_column_event_key(header_text: str) -> str:
    h_up = (header_text or "").upper()
    if "MATCH 1" in h_up:
        return "GUILD_LEAGUE_MATCH_1"
    if "MATCH 2" in h_up:
        return "GUILD_LEAGUE_MATCH_2"
    return "GUILD_LEAGUE"


def plan_sheet_attendance_to_db(target_date_utc7: Optional[str] = None, sh: Any = None) -> Dict[str, Any]:
    """
    Read-only planning pass (B07-F04 preview isolation):
    Inspects the Google Sheets Attendance tab and existing active SQLite LOAs for target_date_utc7,
    computing both:
      - `pending_actions`: atomic SQLite mutations to commit ONLY when confirmed
      - `preview_loas_by_ign`: in-memory effective LOA rows keyed by lowercase IGN so OCR preview
        accurately reflects manual sheet edits without writing to SQLite during preview.
    """
    try:
        active_date = target_date_utc7 or resolve_active_gl_date_utc7()
        if sh is None:
            gc = get_gspread_client()
            sh = gc.open_by_key(SPREADSHEET_ID)
        ws_att = sh.worksheet(ATTENDANCE_TAB_NAME)

        headers = ws_att.row_values(1)
        if not isinstance(headers, (list, tuple)):
            headers = []
        event_col_specs = [
            (c_idx + 1, _classify_gl_column_event_key(str(h)))
            for c_idx, h in enumerate(headers)
            if isinstance(h, str) and active_date in h and "GUILD LEAGUE" in h.upper()
        ]
        if not event_col_specs:
            logger.info(f"No Guild League event columns found for {active_date} in Attendance sheet.")
            return {
                "success": True,
                "active_date": active_date,
                "synced_count": 0,
                "has_sheet_plan": False,
                "pending_actions": [],
                "preview_loas_by_ign": None,
                "updated": [],
                "cleared": [],
            }

        gl_event_keys = ["GUILD_LEAGUE", "GUILD_LEAGUE_MATCH_1", "GUILD_LEAGUE_MATCH_2"]
        target_ev_set = set(gl_event_keys)
        all_data = ws_att.get_all_values()
        if not isinstance(all_data, list):
            all_data = []

        active_rows = database.get_active_loas_for_date(active_date) or []
        sorted_rows = sorted(
            [dict(r) for r in active_rows],
            key=lambda item: int(item.get("id") or 0),
            reverse=True,
        )
        preview_loas_by_ign: Dict[str, List[Dict[str, Any]]] = {}
        for r in sorted_rows:
            k = str(r.get("ign") or "").strip().lower()
            if not k:
                continue
            row_copy = dict(r)
            evs = row_copy.get("affected_events")
            row_copy["affected_events"] = list(evs) if isinstance(evs, list) else ([str(evs)] if evs else ["ALL"])
            preview_loas_by_ign.setdefault(k, []).append(row_copy)

        existing_loas = {loa["ign"].lower().strip(): dict(loa) for loa in active_rows if loa.get("ign")}

        added_or_updated: List[str] = []
        cleared: List[str] = []
        pending_actions: List[Dict[str, Any]] = []

        def _upsert_preview_row(ign_key: str, row_payload: Dict[str, Any]) -> None:
            cur_list = [
                dict(item)
                for item in preview_loas_by_ign.get(ign_key, [])
                if str(item.get("message_id") or "") != str(row_payload.get("message_id") or "")
            ]
            cur_list.insert(0, dict(row_payload))
            preview_loas_by_ign[ign_key] = cur_list

        for row in all_data[1:151]:  # 150 members
            if not row or not str(row[0]).strip():
                continue
            ign = str(row[0]).strip()
            ign_lower = ign.lower()

            # Check explicit statuses across the active Guild League event columns for this date
            statuses = []
            non_present_events = []
            for col_num, ev_key in event_col_specs:
                c_idx = col_num - 1
                if c_idx < len(row):
                    v = str(row[c_idx]).strip()
                    if v:
                        v_title = v.title()
                        statuses.append(v_title)
                        if v_title != "Present":
                            non_present_events.append((ev_key, v_title))

            # Blank/unrecorded cells must NEVER cancel active SQLite LOAs (B05-F10)
            if not statuses:
                continue

            if non_present_events:
                dominant = non_present_events[0][1]  # e.g. 'Excused', 'Undecided', 'Late', 'Incomplete', 'Absent'
                status_mapped = "EXCUSED"
                if dominant == "Undecided":
                    status_mapped = "UNDECIDED"
                elif dominant == "Late":
                    status_mapped = "LATE"
                elif dominant == "Incomplete":
                    status_mapped = "INCOMPLETE"
                elif dominant == "Absent":
                    status_mapped = "ABSENT"

                matched_ev_keys = []
                for ev_key, _ in non_present_events:
                    if ev_key not in matched_ev_keys:
                        matched_ev_keys.append(ev_key)
                if (
                    len(matched_ev_keys) == len(event_col_specs)
                    and len(event_col_specs) > 1
                    and set(matched_ev_keys) == {"GUILD_LEAGUE_MATCH_1", "GUILD_LEAGUE_MATCH_2"}
                ):
                    matched_ev_keys = ["GUILD_LEAGUE"]

                cur_loa = existing_loas.get(ign_lower)
                sheet_msg_id = f"sheet_{ign_lower}_{active_date}"
                cur_msg_id = str(cur_loa.get("message_id", "")) if cur_loa else ""
                is_discord_loa = bool(cur_loa and cur_msg_id and not cur_msg_id.startswith("sheet_"))

                cur_evs = [str(e).strip().upper() for e in (cur_loa.get("affected_events") or [])] if cur_loa else []
                # Preserve Discord-originated LOA message_id and non-GL event scope (B05-F10)
                if is_discord_loa:
                    cur_covers_gl = (
                        "ALL" in cur_evs
                        or "GUILD_LEAGUE" in cur_evs
                        or all(k in cur_evs for k in matched_ev_keys)
                    )
                    if cur_loa.get("status") == status_mapped and cur_covers_gl:
                        continue
                    non_gl_evs = [e for e in cur_evs if e not in gl_event_keys and e != "ALL"]
                    merged_evs = non_gl_evs + [k for k in matched_ev_keys if k not in non_gl_evs]
                    action = {
                        "op": "record_loa",
                        "message_id": sheet_msg_id,
                        "user_id": cur_loa.get("user_id", "manual_sheet"),
                        "ign": ign,
                        "status": status_mapped,
                        "affected_events": merged_evs,
                        "target_date_utc7": active_date,
                        "raw_text": f"Marked as {dominant} on Attendance sheet",
                        "notes": f"Marked as {dominant} on Attendance sheet",
                    }
                    pending_actions.append(action)
                    _upsert_preview_row(ign_lower, action)
                    added_or_updated.append(f"{ign} ({status_mapped})")
                elif not cur_loa or cur_loa.get("status") != status_mapped or set(cur_evs) != set(matched_ev_keys):
                    action = {
                        "op": "record_loa",
                        "message_id": sheet_msg_id,
                        "user_id": cur_loa.get("user_id", "manual_sheet") if cur_loa else "manual_sheet",
                        "ign": ign,
                        "status": status_mapped,
                        "affected_events": matched_ev_keys,
                        "target_date_utc7": active_date,
                        "raw_text": f"Marked as {dominant} on Attendance sheet",
                        "notes": f"Marked as {dominant} on Attendance sheet",
                    }
                    pending_actions.append(action)
                    _upsert_preview_row(ign_lower, action)
                    added_or_updated.append(f"{ign} ({status_mapped})")
            elif all(s == "Present" for s in statuses):
                # Member is explicitly marked Present in recorded GL column(s) for this date
                if ign_lower in preview_loas_by_ign:
                    new_preview_rows: List[Dict[str, Any]] = []
                    simulated_affected = 0
                    for r in preview_loas_by_ign.get(ign_lower, []):
                        evs = r.get("affected_events") or ["ALL"]
                        ev_upper = [str(e).strip().upper() for e in evs if e]
                        remaining = [e for e in ev_upper if e not in target_ev_set and e != "ALL"]
                        if not remaining and any(e in target_ev_set or e == "ALL" for e in ev_upper):
                            simulated_affected += 1
                            continue
                        elif len(remaining) < len(ev_upper):
                            narrowed = dict(r)
                            narrowed["affected_events"] = remaining
                            new_preview_rows.append(narrowed)
                            simulated_affected += 1
                        else:
                            new_preview_rows.append(r)
                    if simulated_affected > 0:
                        preview_loas_by_ign[ign_lower] = new_preview_rows
                        pending_actions.append(
                            {
                                "op": "cancel_loa_by_ign",
                                "ign": ign,
                                "target_date_utc7": active_date,
                                "event_keys": list(gl_event_keys),
                            }
                        )
                        cleared.append(ign)

        return {
            "success": True,
            "active_date": active_date,
            "has_sheet_plan": True,
            "pending_actions": pending_actions,
            "preview_loas_by_ign": preview_loas_by_ign,
            "updated": added_or_updated,
            "cleared": cleared,
        }
    except Exception as e:
        logger.error(f"Error in plan_sheet_attendance_to_db: {e}", exc_info=True)
        return {"success": False, "error": str(e), "has_sheet_plan": False, "pending_actions": []}


def apply_pending_loa_db_actions(
    pending_actions: Optional[List[Dict[str, Any]]],
    raise_on_error: bool = False,
) -> Dict[str, Any]:
    """
    Atomically applies planned sheet-to-DB LOA mutations inside a single SQLite transaction (B07-F04).
    Any error rolls back all mutations so partial database writes cannot occur.
    """
    actions = list(pending_actions or [])
    if not actions:
        return {"success": True, "applied_count": 0}

    try:
        database.init_attendance_tables()
        applied_count = 0
        with database.transaction() as cur:
            for act in actions:
                op = act.get("op")
                if op == "record_loa":
                    aff = act.get("affected_events", ["ALL"])
                    events_str = json.dumps(aff) if isinstance(aff, list) else str(aff)
                    cur.execute(
                        """
                        INSERT INTO attendance_loas (
                            message_id, user_id, ign, status, affected_events, target_date_utc7, raw_text, notes, is_active
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
                        ON CONFLICT(message_id) DO UPDATE SET
                            user_id = excluded.user_id,
                            ign = excluded.ign,
                            status = excluded.status,
                            affected_events = excluded.affected_events,
                            target_date_utc7 = excluded.target_date_utc7,
                            raw_text = excluded.raw_text,
                            notes = excluded.notes,
                            is_active = 1;
                        """,
                        (
                            str(act["message_id"]),
                            str(act.get("user_id") or "manual_sheet"),
                            str(act["ign"]),
                            str(act["status"]).upper(),
                            events_str,
                            str(act["target_date_utc7"]),
                            str(act.get("raw_text") or ""),
                            str(act.get("notes") or ""),
                        ),
                    )
                    applied_count += 1
                elif op == "cancel_loa_by_ign":
                    ign_clean = str(act.get("ign") or "").strip()
                    t_date = act.get("target_date_utc7")
                    event_keys = act.get("event_keys") or []
                    if not event_keys:
                        if t_date:
                            cur.execute(
                                "UPDATE attendance_loas SET is_active = 0 WHERE LOWER(ign) = LOWER(?) AND target_date_utc7 = ? AND is_active = 1;",
                                (ign_clean, str(t_date)),
                            )
                        else:
                            cur.execute(
                                "UPDATE attendance_loas SET is_active = 0 WHERE LOWER(ign) = LOWER(?) AND is_active = 1;",
                                (ign_clean,),
                            )
                        applied_count += int(cur.rowcount or 0)
                    else:
                        target_ev_set = {str(e).strip().upper() for e in event_keys if e}
                        if t_date:
                            cur.execute(
                                "SELECT id, affected_events FROM attendance_loas WHERE LOWER(ign) = LOWER(?) AND target_date_utc7 = ? AND is_active = 1;",
                                (ign_clean, str(t_date)),
                            )
                        else:
                            cur.execute(
                                "SELECT id, affected_events FROM attendance_loas WHERE LOWER(ign) = LOWER(?) AND is_active = 1;",
                                (ign_clean,),
                            )
                        rows = cur.fetchall() or []
                        for r in rows:
                            r_dict = dict(r)
                            try:
                                evs = json.loads(r_dict["affected_events"]) if r_dict.get("affected_events") else ["ALL"]
                            except Exception:
                                evs = ["ALL"]
                            ev_upper = [str(e).strip().upper() for e in evs if e]
                            remaining = [e for e in ev_upper if e not in target_ev_set and e != "ALL"]
                            if not remaining and any(e in target_ev_set or e == "ALL" for e in ev_upper):
                                cur.execute("UPDATE attendance_loas SET is_active = 0 WHERE id = ?;", (r_dict["id"],))
                                applied_count += 1
                            elif len(remaining) < len(ev_upper):
                                cur.execute(
                                    "UPDATE attendance_loas SET affected_events = ? WHERE id = ?;",
                                    (json.dumps(remaining), r_dict["id"]),
                                )
                                applied_count += 1
                else:
                    raise ValueError(f"Unsupported pending LOA DB action op: {op!r}")
        return {"success": True, "applied_count": applied_count}
    except Exception as e:
        logger.error(f"Error applying pending LOA DB actions (rolled back): {e}", exc_info=True)
        if raise_on_error:
            raise
        return {"success": False, "error": str(e)}


def sync_sheet_attendance_to_db(
    target_date_utc7: Optional[str] = None,
    dry_run: bool = False,
    sh: Any = None,
) -> Dict[str, Any]:
    """
    Two-way synchronization: Reads the Google Sheets Attendance tab and updates the
    SQLite database so that any manual sheet edits (Excused, Undecided, Late, Incomplete, Absent)
    are immediately reflected in SQLite. Also deactivates Guild League LOAs for members explicitly
    marked back to Present without wiping blank/unrecorded cells or non-GL LOAs (B05-F10).
    When dry_run=True, performs read-only planning with zero SQLite writes (B07-F04).
    """
    plan = plan_sheet_attendance_to_db(target_date_utc7, sh=sh)
    if not plan.get("success"):
        return {"success": False, "error": plan.get("error", "Unknown planning error")}
    if not plan.get("has_sheet_plan"):
        return {"success": True, "active_date": plan.get("active_date"), "synced_count": 0}
    if dry_run:
        return plan

    apply_res = apply_pending_loa_db_actions(plan.get("pending_actions", []), raise_on_error=False)
    if not apply_res.get("success"):
        return {"success": False, "error": apply_res.get("error", "Failed applying planned LOA updates")}

    active_date = plan.get("active_date")
    added_or_updated = plan.get("updated", [])
    cleared = plan.get("cleared", [])
    logger.info(f"Sheet-to-DB sync for {active_date}: {len(added_or_updated)} updated, {len(cleared)} cleared.")
    return {
        "success": True,
        "active_date": active_date,
        "updated": added_or_updated,
        "cleared": cleared,
    }

def sync_gl_roster_tables(target_date_utc7: Optional[str] = None) -> Dict[str, Any]:
    """
    Synchronizes the GL tab's live dynamic formulas and reconciles any manual
    Attendance sheet edits directly into the SQLite database.
    """
    try:
        active_date = target_date_utc7 or resolve_active_gl_date_utc7()
        
        # 1. Ensure live dynamic formulas are active on all lineup tabs (GL, WOE, PZ)
        ensure_all_roster_formulas()

        # 2. Synchronize any manual sheet edits from Attendance tab into SQLite database
        db_sync_res = sync_sheet_attendance_to_db(active_date)

        logger.info(f"GL Roster synchronized for {active_date}. Formulas refreshed and DB updated.")
        return {
            "success": True,
            "active_date": active_date,
            "db_sync": db_sync_res
        }
    except Exception as e:
        logger.error(f"Error in sync_gl_roster_tables: {e}", exc_info=True)
        return {"success": False, "error": str(e)}

def sync_today_gl_absentees(target_date_utc7: Optional[str] = None) -> Dict[str, Any]:
    """
    Synchronizes both UNDECIDED and ABSENT tables on the GL tab.
    """
    return sync_gl_roster_tables(target_date_utc7)
