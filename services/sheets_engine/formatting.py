import re
from typing import Optional, Any, Dict, Set

EXCLUDED_HEADER_PATTERNS = re.compile(
    r"^(TOP|MID|BOT|FLEX)\s*(MVP|\d+|TOP|MID|BOT)?$|"
    r"^FLEX\s*(TOP|MID|BOT)$|"
    r"^(RAID|PARTY)\s*(COMMANDERS?|LEADERS?)$|"
    r"^(ELITE|SUB)\s*(SUMMARY|JOB\s*SUMMARY)$|"
    r"^TOTAL\s*PLAYERS$|"
    r"^(CLASS|LINEAGE|COUNT)$|"
    r"^(COLUMN)\s*(\d+|MVP)$|"
    r"^(ELITE|SUB|DNP|NO\s*NOTICE|NOTICE|ATTENDANCE|IGN\s*OF\s*THE\s*GAME|MEMBER|TABLE\d+|DECLINE|UNDECIDED|DID\s*NOT\s*SIGN|STATUS|LAST\s*UPDATED)$",
    re.IGNORECASE
)

EXCLUDED_EXACT_TERMS = {
    "TRUE", "FALSE", "YES", "NO", "MAYBE", "N/A", "NONE", "UNMAPPED", "PENDING", "APPROVED", "RESERVE", "ELITE", "SUB",
    "TOTAL PLAYERS", "ELITE SUMMARY", "SUB SUMMARY", "CLASS", "LINEAGE", "COUNT"
}

VALID_GAME_TITLES = [
    "Explorer I", "Explorer II", "Explorer III", "Explorer IV", "Explorer V",
    "Pathfinder I", "Pathfinder II", "Pathfinder III", "Pathfinder IV", "Pathfinder V",
    "Trailblazer I", "Trailblazer II", "Trailblazer III", "Trailblazer IV", "Trailblazer V",
    "Pioneer I", "Pioneer II", "Pioneer III", "Pioneer IV", "Pioneer V",
    "Dawnbringer I", "Dawnbringer II", "Dawnbringer III", "Dawnbringer IV", "Dawnbringer V"
]
VALID_TITLES_LOWER_MAP = {t.lower(): t for t in VALID_GAME_TITLES}


def clean_pilot_name(name: str) -> str:
    """Strips pilot tags and suffixes like '- Pilot', '-pilot', '(Pilot)', '[Pilot]', '_pilot', as well as leadership emojis (👑, ⭐)."""
    if not name:
        return ""
    s = str(name).strip()
    s = re.sub(r"^[👑⭐🌟🎖️\s]+", "", s)
    s = re.sub(r"[\s\-_]+pilot$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"[\(\[\{]pilot[\)\]\}]", "", s, flags=re.IGNORECASE)
    s = re.sub(r"^\[pilot\][\s\-_]*", "", s, flags=re.IGNORECASE)
    return s.strip()


def sanitize_title(title_raw: Any) -> Optional[str]:
    """
    Validates and normalizes title against official 25 titles in DB!D154:D178.
    Returns canonical title string if valid, or None if not an official rank title.
    """
    if not title_raw:
        return None
    clean = str(title_raw).strip()
    if clean.lower() in ("none", "n/a", "ragnarok member", "null", ""):
        return None
    if clean in VALID_GAME_TITLES:
        return clean
    return VALID_TITLES_LOWER_MAP.get(clean.lower())


def is_valid_member_ign(name: str) -> bool:
    """Validates whether a cell string is a genuine player IGN vs a group title, header, legend, or matrix artifact."""
    if not name:
        return False
    s = str(name).strip()
    s_clean = clean_pilot_name(s)
    if len(s_clean) < 2:
        return False

    s_upper = s_clean.upper()
    if s_upper in EXCLUDED_EXACT_TERMS:
        return False
    if EXCLUDED_HEADER_PATTERNS.match(s_upper):
        return False
    if any(t in s_upper for t in ("SUMMARY", "RAID COMMANDERS", "PARTY LEADERS", "TOTAL PLAYERS")):
        return False
    if not re.search(r"[a-zA-Z0-9_\-\.\(\)\[\]]", s_clean):
        return False
    return True


def normalize_ign_string(text: str) -> str:
    """Strips emojis, unicode symbols, brackets, spaces, dashes, and non-alphanumeric characters for fuzzy matching."""
    if not text:
        return ""
    s = clean_pilot_name(str(text))
    s = re.sub(r"[^\w]", "", s, flags=re.UNICODE)
    return s.strip().lower()


def safe_int_stat(val: Any) -> int:
    """Safely converts raw spreadsheet cell values to integer stats."""
    if not val:
        return 0
    try:
        s = str(val).replace(",", "").replace("+", "").strip()
        if s.endswith("%"):
            s = s.rstrip("%").strip()
            f = float(s)
            if f >= 100 and f % 100 == 0:
                f = f / 100.0
            return int(round(f))
        f = float(s)
        return int(round(f))
    except Exception:
        return 0


def safe_float_stat(val: Any, is_percentage: bool = False) -> float:
    """Safely converts raw spreadsheet cell values to float stats."""
    if val is None or isinstance(val, bool) or val == "":
        return 0.0
    try:
        raw_str = str(val).strip()
        if not raw_str:
            return 0.0
        has_pct_sign = "%" in raw_str
        s = raw_str.replace("%", "").replace(",", "").strip()
        f = float(s)
        if is_percentage and not has_pct_sign and 0.0 < abs(f) < 1.0:
            f = f * 100.0
        return round(f, 2)
    except Exception:
        return 0.0


def safe_enhancement_stat(val: Any) -> tuple:
    """
    Parses enhancement values like '60 / 55', '50 / 50 / 51', '60', '60.0', or 60.
    Returns (display_str, primary_int).
    """
    if val is None or isinstance(val, bool):
        return ("", 0)
    if isinstance(val, (int, float)):
        if val <= 0:
            return ("", 0)
        n = int(round(float(val)))
        return (str(n), n) if n > 0 else ("", 0)

    s = str(val).strip()
    if not s or s.lower() in ("none", "n/a", "0", "0.0"):
        return ("", 0)

    if s.endswith("%") and "/" not in s:
        f = safe_float_stat(s, is_percentage=False)
        if f <= 0:
            return ("", 0)
        if f >= 100 and f % 100 == 0:
            f = f / 100.0
        n = int(round(f))
        return (str(n), n) if n > 0 else ("", 0)

    parts = [p.strip() for p in re.split(r"[\/,]+", s) if p.strip()]
    cleaned_nums = []
    for p in parts:
        p_clean = p.lstrip("+").strip()
        if not p_clean or p_clean.startswith("-"):
            continue
        if re.fullmatch(r"\d+(?:\.\d+)?", p_clean):
            n = int(round(float(p_clean)))
            if n > 0:
                cleaned_nums.append(n)

    if not cleaned_nums:
        return ("", 0)

    display_str = " / ".join(str(n) for n in cleaned_nums)
    primary_int = min(cleaned_nums)
    return (display_str, primary_int)


def format_enhancement_for_sheet(val: Any) -> Optional[str]:
    """Cleans and standardizes multi-slot enhancement values for writing into Google Sheet."""
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("none", "n/a"):
        return None

    display_str, primary_int = safe_enhancement_stat(s)
    if not display_str and primary_int == 0:
        return None
    return display_str


def sanitize_sheet_cell_text(val: Any) -> Any:
    """
    Neutralizes spreadsheet formula injection in user-supplied string values
    destined for USER_ENTERED Google Sheets writes (B05-F17).
    """
    if not isinstance(val, str) or not val:
        return val
    stripped = val.lstrip(" \t\r\n")
    if stripped and stripped[0] in ("=", "+", "-", "@"):
        return "'" + val
    return val


def format_safe_hyperlink_formula(raw_url: Any, label: str = "View Picture ↗") -> str:
    """
    Safely constructs a Google Sheets =HYPERLINK("url", "label") formula only when
    raw_url is a strictly validated http(s) URL without quotes or control chars (B05-F17).
    """
    if not isinstance(raw_url, str):
        return "N/A"
    url_str = raw_url.strip()
    if not url_str:
        return "N/A"
    if url_str.startswith("/") and not url_str.startswith("//"):
        url_str = f"http://localhost:8000{url_str}"
    if not re.fullmatch(r"https?://[^\s\"'<>\\\x00-\x1f\x7f]+", url_str, re.IGNORECASE):
        return "N/A"
    safe_label = str(label or "View Picture ↗").replace('"', '""')
    return f'=HYPERLINK("{url_str}", "{safe_label}")'


def get_leadership_number_format_pattern(
    ign: Optional[str],
    raid_leaders: Optional[Set[str]] = None,
    party_leaders: Optional[Set[str]] = None,
    has_ult: bool = False,
) -> str:
    """
    Returns the Google Sheets custom number format pattern for a lineup slot:
    - Plain: '@' (or '@" ⚡"' if has_ult)
    - Leader: '"⭐ "@' (or '"⭐ "@" ⚡"' if has_ult)
    - Commander: '"👑 "@' (or '"👑 "@" ⚡"' if has_ult)
    """
    if not ign:
        return '@" ⚡"' if has_ult else "@"
    clean = clean_pilot_name(ign).strip().lower()
    if not clean:
        return '@" ⚡"' if has_ult else "@"

    is_raid = bool(raid_leaders and clean in raid_leaders)
    is_cmd = bool(party_leaders and clean in party_leaders)

    if is_raid:
        return '"👑 "@" ⚡"' if has_ult else '"👑 "@'
    if is_cmd:
        return '"⭐ "@" ⚡"' if has_ult else '"⭐ "@'
    return '@" ⚡"' if has_ult else "@"
