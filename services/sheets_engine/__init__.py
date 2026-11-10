"""
Services Sheets Engine (`services.sheets_engine`)
Modular components for Google Sheets and XLSX export parsing.
"""

from services.sheets_engine.formatting import (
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
)

from services.sheets_engine.client import (
    get_gspread_client,
    fetch_and_parse_xlsx_export,
    clear_sheet_mapping_cache,
)

__all__ = [
    "clean_pilot_name",
    "sanitize_title",
    "is_valid_member_ign",
    "normalize_ign_string",
    "safe_int_stat",
    "safe_float_stat",
    "safe_enhancement_stat",
    "format_enhancement_for_sheet",
    "sanitize_sheet_cell_text",
    "format_safe_hyperlink_formula",
    "get_leadership_number_format_pattern",
    "VALID_GAME_TITLES",
    "VALID_TITLES_LOWER_MAP",
    "EXCLUDED_HEADER_PATTERNS",
    "EXCLUDED_EXACT_TERMS",
    "get_gspread_client",
    "fetch_and_parse_xlsx_export",
    "clear_sheet_mapping_cache",
]
