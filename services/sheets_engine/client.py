import os
import re
import io
import json
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
import logging
from typing import Optional, Dict
import config

logger = logging.getLogger("GoogleSheetsClient")

_SHEET_MAPPING_CACHE: Dict[str, dict] = {}
_SHEET_MAPPING_CACHE_TS: float = 0.0


def get_gspread_client():
    """Initializes and returns an authenticated gspread client using environment variable JSON or service account JSON file."""
    try:
        import gspread
        # 1. Check environment variables first (Cloud / Container 12-factor standard)
        creds_env = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON") or os.getenv("GCP_SERVICE_ACCOUNT_KEY")
        if creds_env and creds_env.strip():
            try:
                creds_dict = json.loads(creds_env)
                return gspread.service_account_from_dict(creds_dict)
            except Exception as env_err:
                logger.error(f"Failed to initialize gspread client from environment JSON: {env_err}")

        # 2. Fall back to file paths
        creds_path = os.path.join(os.path.dirname(__file__), "..", "..", config.GOOGLE_CREDS_FILE)
        if not os.path.exists(creds_path):
            creds_path = os.path.join(os.path.dirname(__file__), "..", config.GOOGLE_CREDS_FILE)
        if not os.path.exists(creds_path):
            creds_path = os.path.abspath(config.GOOGLE_CREDS_FILE)

        if not os.path.exists(creds_path):
            logger.warning(f"Google credentials file not found at: {creds_path}")
            return None

        client = gspread.service_account(filename=creds_path)
        return client
    except Exception as e:
        logger.error(f"Failed to initialize gspread client: {e}")
        return None


def fetch_and_parse_xlsx_export(sheet_id: str) -> dict:
    """
    Downloads .xlsx export directly from Google Drive for Office/uploaded spreadsheet files.
    Parses cell grids using built-in zipfile and XML elements with zero external dependencies.
    """
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=15) as resp:
            content = resp.read()

        with zipfile.ZipFile(io.BytesIO(content), "r") as z:
            strings = []
            if "xl/sharedStrings.xml" in z.namelist():
                sst_xml = z.read("xl/sharedStrings.xml")
                sst_root = ET.fromstring(sst_xml)
                ns_s = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                for si in sst_root.findall(".//main:si", ns_s):
                    t_elems = si.findall(".//main:t", ns_s)
                    val = "".join([t.text or "" for t in t_elems])
                    strings.append(val)

            wb_xml = z.read("xl/workbook.xml")
            wb_root = ET.fromstring(wb_xml)
            ns_wb = {
                "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
                "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
            }

            sheet_map = {}
            for s in wb_root.findall(".//main:sheet", ns_wb):
                name = s.attrib.get("name")
                r_id = s.attrib.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
                sheet_map[r_id] = name

            rels_xml = z.read("xl/_rels/workbook.xml.rels")
            rels_root = ET.fromstring(rels_xml)
            ns_rels = {"r": "http://schemas.openxmlformats.org/package/2006/relationships"}

            file_map = {}
            for rel in rels_root.findall(".//r:Relationship", ns_rels):
                r_id = rel.attrib.get("Id")
                target = rel.attrib.get("Target")
                if r_id in sheet_map:
                    path = "xl/" + target if not target.startswith("xl/") else target
                    file_map[sheet_map[r_id]] = path

            def cell_coord(cell_ref):
                m = re.match(r"([A-Z]+)(\d+)", cell_ref)
                if not m:
                    return 0, 0
                col_str, row_str = m.groups()
                col = 0
                for char in col_str:
                    col = col * 26 + (ord(char) - ord("A") + 1)
                return int(row_str), col

            all_sheet_grids = {}
            for s_name, xml_path in file_map.items():
                if xml_path in z.namelist():
                    ws_xml = z.read(xml_path)
                    ws_root = ET.fromstring(ws_xml)
                    ns_ws = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

                    grid = {}
                    for r in ws_root.findall(".//main:row", ns_ws):
                        for c in r.findall(".//main:c", ns_ws):
                            ref = c.attrib.get("r")
                            if not ref:
                                continue
                            r_idx, c_idx = cell_coord(ref)
                            c_type = c.attrib.get("t")
                            v = c.find("main:v", ns_ws)
                            val_text = v.text if v is not None else ""
                            if c_type == "s" and val_text.isdigit():
                                idx = int(val_text)
                                val_text = strings[idx] if idx < len(strings) else val_text
                            val_text = str(val_text).strip()
                            if val_text:
                                grid[(r_idx, c_idx)] = val_text
                    all_sheet_grids[s_name] = grid

            return {"success": True, "grids": all_sheet_grids}

    except Exception as e:
        logger.error(f"Error downloading/parsing XLSX export for sheet {sheet_id}: {e}", exc_info=True)
        return {"success": False, "error": str(e)}


def clear_sheet_mapping_cache():
    """Clears the in-memory Mapping tab cache."""
    global _SHEET_MAPPING_CACHE, _SHEET_MAPPING_CACHE_TS
    _SHEET_MAPPING_CACHE = {}
    _SHEET_MAPPING_CACHE_TS = 0.0
