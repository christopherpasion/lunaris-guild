import re
import difflib
from dataclasses import dataclass
from typing import List, Optional, Dict, Any, Tuple

ALLOWED_CATEGORIES = {
    "gear": "Gear",
    "gears": "Gear",
    "card": "Card",
    "cards": "Card",
    "relic": "Relic",
    "relics": "Relic",
    "chest": "Chest",
    "chests": "Chest",
    "material": "Material",
    "materials": "Material",
}

IGNORED_KEYS = {
    "ign",
    "name",
    "player",
    "character",
    "team",
    "class",
    "discord",
    "user",
}

MAX_ITEM_LEN = 60
MIN_QTY = 1
MAX_QTY = 10

# Regex for stripping Discord mentions and markdown decorators on keys
RE_DISCORD_MENTIONS = re.compile(r"<@[!&]?\d+>|<#\d+>|@everyone|@here")
RE_KEY_CLEAN = re.compile(r"^[\*\_~`\s]+|[\*\_~`\s]+$")

MULTI_WORD_RELIC_TIERS = [
    "ice coffin",
    "sword tomb",
    "shadow shackle",
]

SINGLE_WORD_RELIC_TIERS = [
    "sage",
    "divine",
    "devine",
    "aurora",
    "celestial",
    "omniverse",
    "destiny",
    "reflection",
    "edgefall",
    "anchor",
    "plague",
    "evernight",
    "shadow",
    "eclipse",
    "purity",
    "ignis",
    "lithos",
    "injunction",
    "awakened",
    "lucidity",
    "eternal",
    "gloom",
    "judex",
    "dictum",
    "chrono",
    "axis",
    "sanctum",
    "runewheel",
    "mythic",
    "legendary",
    "ancient",
    "phy",
    "magic",
]

# Tiers sorted by descending character length to ensure multi-word terms match first
ALL_RELIC_TIERS = sorted(
    MULTI_WORD_RELIC_TIERS + SINGLE_WORD_RELIC_TIERS,
    key=lambda s: len(s),
    reverse=True
)

RE_RELIC_TIER_PATTERN = re.compile(
    r"(?i)(?:[:\-\s]+)\b(" + "|".join(re.escape(t) for t in ALL_RELIC_TIERS) + r")\b\s*$"
)

# Matches a PHY / Magic token glued to the end of a base name (e.g. the "PHY" in
# "Ymir's Crown PHY"), used to detect double-tier inputs such as "Ymir's Crown PHY: Sage".
RE_YIMIR_TIER_SUFFIX = re.compile(r"(?i)(?:[:\-\s]+)(phy|magic)\s*$")

# Ymir relic bases are a closed set that can ONLY pair with the PHY / Magic tiers.
YMIR_RELIC_TIERS = ("PHY", "Magic")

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

# Chests are a flat (tier-less) category. Only these official items are legal.
VALID_CHEST_CANONICAL_NAMES = {
    "Ymir's Radiant Orange Chest",
    "Ymir's Amethyst Chest",
}

CHEST_ALIAS_MAP = {
    "ymir's radiant orange chest": "Ymir's Radiant Orange Chest",
    "ymirs radiant orange chest": "Ymir's Radiant Orange Chest",
    "ymir radiant orange chest": "Ymir's Radiant Orange Chest",
    "radiant orange chest": "Ymir's Radiant Orange Chest",
    "ymir's orange chest": "Ymir's Radiant Orange Chest",
    "ymir's radiant chest": "Ymir's Radiant Orange Chest",
    "ymir's amethyst chest": "Ymir's Amethyst Chest",
    "ymirs amethyst chest": "Ymir's Amethyst Chest",
    "ymir amethyst chest": "Ymir's Amethyst Chest",
    "amethyst chest": "Ymir's Amethyst Chest",
}

# Materials are a flat (tier-less) category. Only these official items are legal.
VALID_MATERIAL_CANONICAL_NAMES = {
    "Ymir Crystal",
}

MATERIAL_ALIAS_MAP = {
    "ymir crystal": "Ymir Crystal",
    "ymir's crystal": "Ymir Crystal",
    "ymirs crystal": "Ymir Crystal",
}


def normalize_relic_tier(raw_tier: str) -> str:
    """Canonicalizes a raw relic tier token (e.g. 'phy' -> 'PHY', 'devine' -> 'Divine')."""
    rt = (raw_tier or "").lower().strip()
    if rt in ("divine", "devine"):
        return "Divine"
    if rt == "phy":
        return "PHY"
    if rt in ("ice coffin", "sword tomb", "shadow shackle"):
        return " ".join(w.capitalize() for w in rt.split())
    return rt.capitalize()


def normalize_ymir_base(base_name: str) -> Optional[str]:
    """Returns the canonical Ymir base name if the input is a recognized Ymir base, else None."""
    if not base_name:
        return None
    b = base_name.replace("’", "'").replace("`", "'")
    b = re.sub(r"[:\-_~|]+$", "", b)
    key = re.sub(r"\s+", " ", b).strip().lower()
    return YMIR_BASE_ALIAS_MAP.get(key)

# 14 Official Guild Auction Gear Items (Canonical Base Names)
VALID_GEAR_CANONICAL_BASES = {
    "Eye of Dullahan",
    "Safety Ring",
    "Flower Ring",
    "Kind Heart",
    "Nile Rose",
    "Bradium Brooch",
    "Golden Bell",
    "Clamorous Ring",
    "Morriganes Belt",
    "Morriganes Pendant",
    "Cold Heart",
    "Rogue Treasure",
    "Orleans Necklace",
    "Orleans Gloves",
}

GEAR_ALIAS_MAP = {
    "eye of dullahan": "Eye of Dullahan",
    "dullahan": "Eye of Dullahan",
    "dullahan ring": "Eye of Dullahan",
    "dullhan": "Eye of Dullahan",
    "dullahand": "Eye of Dullahan",
    "safety ring": "Safety Ring",
    "safty ring": "Safety Ring",
    "safetyring": "Safety Ring",
    "flower ring": "Flower Ring",
    "flowering": "Flower Ring",
    "kind heart": "Kind Heart",
    "kindheart": "Kind Heart",
    "nile rose": "Nile Rose",
    "nilerose": "Nile Rose",
    "bradium brooch": "Bradium Brooch",
    "bradium": "Bradium Brooch",
    "braidum": "Bradium Brooch",
    "golden bell": "Golden Bell",
    "gold bell": "Golden Bell",
    "goldenbell": "Golden Bell",
    "clamorous ring": "Clamorous Ring",
    "clamorous": "Clamorous Ring",
    "clamorus": "Clamorous Ring",
    "clamourous": "Clamorous Ring",
    "morriganes belt": "Morriganes Belt",
    "morrigane belt": "Morriganes Belt",
    "morigain belt": "Morriganes Belt",
    "morrigene belt": "Morriganes Belt",
    "morrigan belt": "Morriganes Belt",
    "morriganes pendant": "Morriganes Pendant",
    "morrigane pendant": "Morriganes Pendant",
    "morigain pendant": "Morriganes Pendant",
    "morrigene pendant": "Morriganes Pendant",
    "morrigan pendant": "Morriganes Pendant",
    "cold heart": "Cold Heart",
    "coldheart": "Cold Heart",
    "rogue treasure": "Rogue Treasure",
    "rogues treasure": "Rogue Treasure",
    "roguetreasure": "Rogue Treasure",
    "orleans necklace": "Orleans Necklace",
    "orleasn necklace": "Orleans Necklace",
    "orlean necklace": "Orleans Necklace",
    "orleans gloves": "Orleans Gloves",
    "orleans glove": "Orleans Gloves",
    "orleasn gloves": "Orleans Gloves",
    "orlean gloves": "Orleans Gloves",
}

# 8 Official Guild Auction Mirage Cards
VALID_CARD_CANONICAL_NAMES = {
    "Mirage: Orc Hero Card",
    "Mirage: Orc Lord Card",
    "Mirage: Dracula Card",
    "Mirage: Goblin Leader Card",
    "Mirage: Osiris Card",
    "Mirage: Phreeoni Card",
    "Mirage: Mistress Card",
    "Mirage: Angeling Card",
}

CARD_ALIAS_MAP = {
    "orc hero": "Orc Hero",
    "orc hero card": "Orc Hero",
    "orcs hero": "Orc Hero",
    "orc lord": "Orc Lord",
    "orc lord card": "Orc Lord",
    "orcs lord": "Orc Lord",
    "dracula": "Dracula",
    "dracula card": "Dracula",
    "draculla": "Dracula",
    "draculla card": "Dracula",
    "drac": "Dracula",
    "goblin leader": "Goblin Leader",
    "goblin leader card": "Goblin Leader",
    "gl": "Goblin Leader",
    "gl card": "Goblin Leader",
    "osiris": "Osiris",
    "osiris card": "Osiris",
    "ossiris": "Osiris",
    "osiriss": "Osiris",
    "phreeoni": "Phreeoni",
    "phreeoni card": "Phreeoni",
    "phreoni": "Phreeoni",
    "phreoni card": "Phreeoni",
    "phreooni": "Phreeoni",
    "phreooni card": "Phreeoni",
    "phrooni": "Phreeoni",
    "phreeonii": "Phreeoni",
    "mistress": "Mistress",
    "mistress card": "Mistress",
    "misstress": "Mistress",
    "mistres": "Mistress",
    "angeling": "Angeling",
    "angeling card": "Angeling",
    "angling": "Angeling",
    "anglin": "Angeling",
}

GEAR_KEYWORDS = (
    "royal", "orleans", "morrigane", "morigain", "rogue",
    "cold heart", "kind heart", "clamorous", "bradium",
    "nile rose", "golden bell", "gold bell", "flower ring",
    "safety ring", "dullahan",
)

CARD_KEYWORDS = (
    "card", "mirage", "orc hero", "orc lord", "dracula",
    "goblin leader", "osiris", "phreeoni", "phreoni",
    "mistress", "angeling",
)

CHEST_KEYWORDS = (
    "chest",
)

# Specific Ymir-qualified tokens only — never bare "crystal" (would collide with Relic "Harmony Crystal").
MATERIAL_KEYWORDS = (
    "ymir crystal",
    "ymir's crystal",
    "ymirs crystal",
)


def extract_gear_tier_level(text: str) -> int:
    """
    Extracts the level tier for Gear:
    - I / 70 -> 70
    - II / 80 -> 80
    - III / 90 -> 90
    - IV / 100 -> 100
    - Defaults to 90 ONLY when no level or Roman numeral tier is specified.
    - Returns the explicit unsupported level (or 0 for unsupported Roman numerals)
      when an invalid tier is explicitly written so validation rejects it (B06-F14).
    """
    # 1. Explicit prefixed level number (e.g. "Lvl 120", "Level 60", "Lv. 90")
    m_pref = re.search(r"(?i)\b(?:lvl|level|lv\.?)\s*(\d+)\b", text or "")
    if m_pref:
        return int(m_pref.group(1))

    # 2. Standalone 2-or-3 digit level token (e.g. "Safety Ring 100", "Safety Ring 120")
    m_num = re.search(r"(?i)\b(\d{2,3})\b", text or "")
    if m_num:
        return int(m_num.group(1))

    # 3. Unsupported Roman numerals (V through X)
    if re.search(r"(?i)\b(?:V|VI|VII|VIII|IX|X)\b", text or ""):
        return 0

    # 4. Supported Roman numerals (IV before I, III before II before I)
    if re.search(r"(?i)\bIV\b", text or ""):
        return 100
    if re.search(r"(?i)\bIII\b", text or ""):
        return 90
    if re.search(r"(?i)\bII\b", text or ""):
        return 80
    if re.search(r"(?i)\bI\b", text or ""):
        return 70

    return 90


def is_valid_gear_canonical(canonical_item: str) -> bool:
    """Checks if a canonical item name represents a valid 14-item Gear at tiers 70/80/90/100."""
    m = re.match(r"^Lvl\s+(?:70|80|90|100)\s+Royal\s+(.+)$", canonical_item or "")
    if not m:
        return False
    return m.group(1).strip() in VALID_GEAR_CANONICAL_BASES


def is_valid_card_canonical(canonical_item: str) -> bool:
    """Checks if a canonical item name is one of the 8 official Mirage Cards."""
    return canonical_item in VALID_CARD_CANONICAL_NAMES


def is_valid_chest_canonical(canonical_item: str) -> bool:
    """Checks if a canonical item name is one of the official flat Chest items."""
    return canonical_item in VALID_CHEST_CANONICAL_NAMES


def is_valid_material_canonical(canonical_item: str) -> bool:
    """Checks if a canonical item name is one of the official flat Material items."""
    return canonical_item in VALID_MATERIAL_CANONICAL_NAMES


def guarded_fuzzy_match_card(clean: str) -> Optional[str]:
    """
    Performs guarded fuzzy matching for Cards.
    Enforces collision protection:
    - Rejects ambiguous 'orc' without 'hero' or 'lord'.
    - Requires similarity >= 0.72 and safety gap >= 0.12.
    """
    if not clean:
        return None

    # Ambiguity protection for Orc Hero vs Orc Lord
    if "orc" in clean and not ("hero" in clean or "lord" in clean):
        return None

    scores: List[Tuple[float, str]] = []
    for cand, target in CARD_ALIAS_MAP.items():
        if len(cand) < 5:
            continue
        score = difflib.SequenceMatcher(None, clean, cand).ratio()
        scores.append((score, target))
    scores.sort(key=lambda x: x[0], reverse=True)
    if not scores:
        return None

    best_score, best_target = scores[0]
    if best_score >= 0.72:
        runner_up = next((s for s, t in scores[1:] if t != best_target), 0.0)
        if (best_score - runner_up) >= 0.12:
            return best_target
    return None


def guarded_fuzzy_match_gear(clean: str) -> Optional[str]:
    """
    Performs guarded fuzzy matching for Gear.
    Enforces collision protection:
    - Protects Cold Heart vs Kind Heart collision.
    - Requires Orleans to specify glove or neck.
    - Requires Morrigane to specify belt or pendant.
    - Requires similarity >= 0.72 and safety gap >= 0.10.
    """
    if not clean:
        return None

    # Disambiguation protections
    if "orleans" in clean and not any(k in clean for k in ("glove", "neck")):
        return None
    if any(k in clean for k in ("morrigane", "morigain", "morrigan")) and not any(k in clean for k in ("belt", "pendant", "set")):
        return None

    scores: List[Tuple[float, str]] = []
    for cand, target in GEAR_ALIAS_MAP.items():
        score = difflib.SequenceMatcher(None, clean, cand).ratio()
        scores.append((score, target))
    scores.sort(key=lambda x: x[0], reverse=True)
    if not scores:
        return None

    best_score, best_target = scores[0]
    if best_score >= 0.72:
        runner_up = next((s for s, t in scores[1:] if t != best_target), 0.0)
        # Cold Heart vs Kind Heart protection
        if {best_target, next((t for s, t in scores[1:] if t != best_target), "")} == {"Cold Heart", "Kind Heart"}:
            first_c = next((ch for ch in clean if ch.isalpha()), "")
            if first_c not in ("c", "k"):
                return None
        if (best_score - runner_up) >= 0.10:
            return best_target
    return None


def suggest_card(raw_name: str) -> Optional[str]:
    """Suggests the closest valid card if input was invalid but recognizable."""
    clean = re.sub(r"(?i)\bmirage\s*:\s*|\bmirage\b|\bcards?\b|[()\[\]:]", " ", raw_name).strip().lower()
    if not clean:
        return None
    if "orc" in clean and not ("hero" in clean or "lord" in clean):
        return "Mirage: Orc Hero Card or Mirage: Orc Lord Card"
    scores: List[Tuple[float, str]] = []
    for cand, target in CARD_ALIAS_MAP.items():
        if len(cand) < 5:
            continue
        score = difflib.SequenceMatcher(None, clean, cand).ratio()
        scores.append((score, target))
    scores.sort(key=lambda x: x[0], reverse=True)
    if scores and scores[0][0] >= 0.45:
        return f"Mirage: {scores[0][1]} Card"
    return None


def suggest_gear(raw_name: str) -> Optional[str]:
    """Suggests the closest valid gear if input was invalid but recognizable."""
    clean = re.sub(r"(?i)\broyal\b|\b(?:lvl|level|lv\.?)\s*\d*\b|\b\d{2,3}\b|[()\[\]:]", " ", raw_name).strip().lower()
    if not clean:
        return None
    lvl = extract_gear_tier_level(raw_name)
    if lvl not in (70, 80, 90, 100):
        lvl = 90
    if "orleans" in clean and not any(k in clean for k in ("glove", "neck")):
        return f"Lvl {lvl} Royal Orleans Gloves or Lvl {lvl} Royal Orleans Necklace"
    if any(k in clean for k in ("morrigane", "morigain", "morrigan")) and not any(k in clean for k in ("belt", "pendant", "set")):
        return f"Lvl {lvl} Royal Morriganes Belt or Lvl {lvl} Royal Morriganes Pendant"
    scores: List[Tuple[float, str]] = []
    for cand, target in GEAR_ALIAS_MAP.items():
        if len(cand) < 5:
            continue
        score = difflib.SequenceMatcher(None, clean, cand).ratio()
        scores.append((score, target))
    scores.sort(key=lambda x: x[0], reverse=True)
    if scores and scores[0][0] >= 0.45:
        return f"Lvl {lvl} Royal {scores[0][1]}"
    return None


@dataclass
class AuctionItemRequest:
    category: str           # "Gear" | "Card" | "Relic"
    item: str               # Cleaned and sanitized item name (as typed)
    qty: int                # 1..10
    canonical_item: str = "" # Normalized name e.g. "Lvl 90 Royal Orleans Necklace"


@dataclass
class ParseResult:
    is_valid: bool
    items: List[AuctionItemRequest]
    error_message: Optional[str] = None


def normalize_item_category(category_input: Optional[str], item_name: str) -> str:
    """
    Enforces guild domain rules:
    - Any item containing card keywords -> Card
    - Any item containing gear keywords -> Gear
    - Any item containing chest keywords -> Chest
    - Any item containing material keywords -> Material
    - Otherwise -> verified Gear/Card/Relic/Chest/Material from input (or Relic fallback)
    """
    item_lower = (item_name or "").replace("’", "'").replace("`", "'").lower()
    if any(k in item_lower for k in CARD_KEYWORDS):
        return "Card"
    if any(k in item_lower for k in GEAR_KEYWORDS):
        return "Gear"
    if any(k in item_lower for k in CHEST_KEYWORDS):
        return "Chest"
    if any(k in item_lower for k in MATERIAL_KEYWORDS):
        return "Material"

    cat_clean = (category_input or "").strip().lower()
    if cat_clean in ("gear", "gears"):
        return "Gear"
    if cat_clean in ("card", "cards"):
        return "Card"
    if cat_clean in ("relic", "relics"):
        return "Relic"
    if cat_clean in ("chest", "chests"):
        return "Chest"
    if cat_clean in ("material", "materials"):
        return "Material"
    return "Relic"


def canonicalize_item_name(raw_name: str, category: str) -> str:
    """
    Standardizes item names for bidding queue aggregation:
    - Gear: Canonicalized to 'Lvl <lvl> Royal <Base Item Name>'.
      Supports tiers 70, 80, 90 (default), 100. Strips (VOID), normalizes Orleans/Gloves/Morriganes/Rogue.
    - Card: Canonicalizes to 'Mirage: <Name> Card' (8 official MVP cards).
    - Relic: Formats in standard '<Base Relic>: <Tier>' format.
    """
    if not raw_name:
        return ""

    name = raw_name.strip()
    name = name.replace("’", "'").replace("`", "'")
    cat = normalize_item_category(category, name)

    if cat == "Card":
        name = re.sub(r"(?i)\b(?:lvl|level|lv\.?)\s*\d+\b", "", name)
        name = re.sub(r"(?i)\bmirage\s*:\s*", " ", name)
        name = re.sub(r"(?i)\bmirage\b", " ", name)
        name = re.sub(r"(?i)\bcards?\b", " ", name)
        name = re.sub(r"[()\[\]:]", " ", name)
        clean = re.sub(r"\s+", " ", name).strip().lower()

        if clean in CARD_ALIAS_MAP:
            return f"Mirage: {CARD_ALIAS_MAP[clean]} Card"

        matched_card_bases: List[str] = []
        for alias, base in sorted(CARD_ALIAS_MAP.items(), key=lambda x: len(x[0]), reverse=True):
            if re.search(rf"\b{re.escape(alias)}\b", clean):
                if base not in matched_card_bases:
                    matched_card_bases.append(base)
        if len(matched_card_bases) == 1:
            return f"Mirage: {matched_card_bases[0]} Card"
        elif len(matched_card_bases) > 1:
            return f"Mirage: {clean.title()} Card"

        # Tier 2: Guarded Fuzzy Match
        fuzzy_card = guarded_fuzzy_match_card(clean)
        if fuzzy_card:
            return f"Mirage: {fuzzy_card} Card"

        parts = [w.capitalize() for w in clean.split()]
        base_name = " ".join(parts)
        if base_name:
            return f"Mirage: {base_name} Card"
        return "Mirage Card"

    if cat == "Gear":
        # Strip VOID or stray tags
        name = re.sub(r"(?i)\bvoid\b", " ", name)
        name = re.sub(r"[()\[\]:]", " ", name)

        lvl = extract_gear_tier_level(name)

        # Clean string to find base accessory name
        clean = re.sub(r"(?i)\b(?:lvl|level|lv\.?)\s*\d*\b", " ", name)
        clean = re.sub(r"(?i)\b\d{2,3}\b", " ", clean)
        clean = re.sub(r"(?i)\broyal\b", " ", clean)
        clean = re.sub(r"(?i)\b(?:IV|III|II|I|V|VI|VII|VIII|IX|X)\b", " ", clean)
        clean = re.sub(r"(?i)\borleans?'?s?\b", "orleans", clean)
        clean = re.sub(r"(?i)\bgloves?\b", "gloves", clean)
        clean = re.sub(r"(?i)\bmorrigane?'?s?\b", "morriganes", clean)
        clean = re.sub(r"(?i)\bmorigain'?s?\b", "morriganes", clean)
        clean = re.sub(r"(?i)\brogue?'?s?\b", "rogue", clean)
        clean = re.sub(r"\s+", " ", clean).strip().lower()

        if clean in GEAR_ALIAS_MAP:
            base = GEAR_ALIAS_MAP[clean]
            return f"Lvl {lvl} Royal {base}"

        matched_gear_bases: List[str] = []
        for alias, base in sorted(GEAR_ALIAS_MAP.items(), key=lambda x: len(x[0]), reverse=True):
            if re.search(rf"\b{re.escape(alias)}\b", clean):
                if base not in matched_gear_bases:
                    matched_gear_bases.append(base)
        if len(matched_gear_bases) == 1:
            return f"Lvl {lvl} Royal {matched_gear_bases[0]}"
        elif len(matched_gear_bases) > 1:
            return f"Lvl {lvl} Royal {clean.title()}"

        # Tier 2: Guarded Fuzzy Match
        fuzzy_gear = guarded_fuzzy_match_gear(clean)
        if fuzzy_gear:
            return f"Lvl {lvl} Royal {fuzzy_gear}"

        parts = [w.capitalize() for w in clean.split()]
        base_name = " ".join(parts)
        if base_name:
            return f"Lvl {lvl} Royal {base_name}"
        return f"Lvl {lvl} Royal Gear"

    if cat == "Relic":
        # Remove brackets/parentheses and normalize whitespace
        name = re.sub(r"[()\[\]]", " ", name)
        name = re.sub(r"\s+", " ", name).strip()

        # Extract tier at the end if present using RE_RELIC_TIER_PATTERN
        tier_match = RE_RELIC_TIER_PATTERN.search(name)
        tier = None
        base_name = name

        if tier_match:
            raw_tier = tier_match.group(1).lower().strip()
            tier = normalize_relic_tier(raw_tier)
            base_name = name[:tier_match.start()].strip()

        # Clean trailing separators from base_name
        base_name = re.sub(r"[:\-_~|]+$", "", base_name).strip()

        # Fix known typos and standardize base names
        base_name = re.sub(r"(?i)\bdecat\b", "Decay", base_name)
        base_name = re.sub(r"(?i)\bintimidation\s+horn\b", "Intimidating Horn", base_name)
        bn_clean = base_name.strip()
        if re.search(r"(?i)^(?:harmonic|harmonic\s+crystal|harmony\s+crystal|harmony)$", bn_clean):
            base_name = "Harmony Crystal"
        elif re.search(r"(?i)^(?:scepter\s+of\s+judgment|judex\s+scepter|judex)$", bn_clean):
            base_name = "Judex Scepter"
        elif re.search(r"(?i)^(?:blessed\s+of\s+laurel|blessed\s+laurel)$", bn_clean):
            base_name = "Blessed Laurel"

        # Title Case words, keeping minor prepositions lowercase unless first word
        words = base_name.split()
        title_words = []
        for i, w in enumerate(words):
            wl = w.lower()
            if i > 0 and wl in ("of", "the", "in", "and"):
                title_words.append(wl)
            else:
                title_words.append(w.capitalize())
        base_name = " ".join(title_words)

        # Normalize Ymir bases (e.g. "Ymir's Wing" -> "Ymir's Wings")
        ymir_base = normalize_ymir_base(base_name)
        if ymir_base:
            base_name = ymir_base

        if not base_name or not re.search(r"[A-Za-z]{2,}", base_name):
            return ""

        if tier:
            return f"{base_name}: {tier}"
        return base_name

    if cat == "Chest":
        # Chests are flat (tier-less); strip any trailing tier and canonicalize.
        name = re.sub(r"[()\[\]]", " ", name)
        name = re.sub(r"\s+", " ", name).strip()
        tier_match = RE_RELIC_TIER_PATTERN.search(name)
        if tier_match:
            name = name[:tier_match.start()].strip()
        name = re.sub(r"[:\-_~|]+$", "", name).strip()
        clean = name.lower()
        if clean in CHEST_ALIAS_MAP:
            return CHEST_ALIAS_MAP[clean]
        if "chest" in clean and "ymir" in clean and "radiant" in clean and "orange" in clean:
            return "Ymir's Radiant Orange Chest"
        if "chest" in clean and "ymir" in clean and "amethyst" in clean:
            return "Ymir's Amethyst Chest"
        return name

    if cat == "Material":
        # Materials are flat (tier-less); strip any trailing tier and canonicalize.
        name = re.sub(r"[()\[\]]", " ", name)
        name = re.sub(r"\s+", " ", name).strip()
        tier_match = RE_RELIC_TIER_PATTERN.search(name)
        if tier_match:
            name = name[:tier_match.start()].strip()
        name = re.sub(r"[:\-_~|]+$", "", name).strip()
        clean = name.lower()
        if clean in MATERIAL_ALIAS_MAP:
            return MATERIAL_ALIAS_MAP[clean]
        if "ymir" in clean and "crystal" in clean:
            return "Ymir Crystal"
        return name

    # Other / Fallback
    name = re.sub(r"[()\[\]]", "", name)
    name = re.sub(r"\s+", " ", name).strip()
    parts = [w.capitalize() for w in name.split()]
    return " ".join(parts)


def sanitize_item_name(raw_name: str) -> str:
    """Strips Discord mentions, normalizes whitespace, and prevents formula injection."""
    # Strip Discord mentions
    cleaned = RE_DISCORD_MENTIONS.sub("", raw_name)
    # Collapse multiple whitespace
    cleaned = " ".join(cleaned.split())
    # Formula injection protection: prepend single quote if starting with =, +, -, @
    if cleaned and cleaned[0] in ("=", "+", "-", "@"):
        cleaned = "'" + cleaned
    return cleaned



def parse_auction_post(content: str) -> ParseResult:
    """
    Parses a Discord auction request message strictly.
    Supports single or multiple request blocks per message.
    Ignores stray IGN/Team lines.
    Requires Category (Gear/Card/Relic/Chest), Item, and Qty (1-10) for every block.
    Auto-classifies items containing 'royal' as Gear, 'card' as Card, and 'chest' as Chest.
    """
    if not content or not content.strip():
        return ParseResult(is_valid=False, items=[], error_message="Empty message.")

    lines = content.strip().splitlines()
    blocks: List[Dict[str, Any]] = []
    current_block: Dict[str, Any] = {}

    def commit_block(b: Dict[str, Any]) -> Optional[str]:
        if not b:
            return None
        missing = []
        if "item" not in b:
            missing.append("Item")
        if "qty" not in b:
            missing.append("Qty")
        if missing:
            return f"Incomplete request block. Missing: {', '.join(missing)}."

        # If Category line was omitted or misclassified, auto-classify based on item name
        item_str = b.get("item", "")
        item_lower = item_str.replace("’", "'").replace("`", "'").lower()
        if "category" not in b:
            if any(k in item_lower for k in GEAR_KEYWORDS):
                b["category"] = "Gear"
            elif any(k in item_lower for k in CARD_KEYWORDS):
                b["category"] = "Card"
            elif any(k in item_lower for k in CHEST_KEYWORDS):
                b["category"] = "Chest"
            elif any(k in item_lower for k in MATERIAL_KEYWORDS):
                b["category"] = "Material"
            else:
                return "Incomplete request block. Missing: Category."
        else:
            cat_val = b.get("category", "")
            if any(k in item_lower for k in GEAR_KEYWORDS):
                b["category"] = "Gear"
            elif any(k in item_lower for k in CARD_KEYWORDS):
                b["category"] = "Card"
            elif any(k in item_lower for k in CHEST_KEYWORDS):
                b["category"] = "Chest"
            elif any(k in item_lower for k in MATERIAL_KEYWORDS):
                b["category"] = "Material"
            else:
                cat_norm = str(cat_val).lower().strip()
                if cat_norm not in ALLOWED_CATEGORIES:
                    return f"Invalid category '{cat_val}'. Allowed categories: Gear, Card, Relic, Chest, Material."
                b["category"] = ALLOWED_CATEGORIES[cat_norm]

        # Tier & base validation for Relics (B06-F15)
        if b["category"] == "Relic":
            tier_match = RE_RELIC_TIER_PATTERN.search(item_str)
            if not tier_match:
                # Strip existing trailing colon or dash affixes to present a clean example
                clean_base = re.sub(r"[:\-].*$", "", item_str).strip() or item_str
                return f"Relic item '{item_str}' is missing a recognized tier. Please specify the tier (e.g. '{clean_base}: Divine', '{clean_base}: Sage', or '{clean_base}: Destiny')."
            raw_relic_base = re.sub(r"[:\-_~|()\[\]]+$", "", item_str[:tier_match.start()].strip()).strip()
            if not raw_relic_base or not re.search(r"[A-Za-z]{2,}", raw_relic_base) or raw_relic_base.lower() in ALL_RELIC_TIERS:
                return f"Relic item '{item_str}' is missing a valid base relic name before the tier."
            # Ymir bases are restricted to the PHY / Magic tiers (and vice versa).
            tier_norm = normalize_relic_tier(tier_match.group(1))
            # Reject double-tier inputs such as "Ymir's Crown PHY: Sage": the base itself
            # carries a PHY / Magic token, so the trailing tier is bogus and cannot be trusted.
            stray_ymir = RE_YIMIR_TIER_SUFFIX.search(raw_relic_base)
            if stray_ymir and normalize_ymir_base(raw_relic_base[:stray_ymir.start()].strip(" :-_~|")):
                return (
                    f"Relic item '{item_str}' specifies two tiers. A Ymir relic takes exactly one "
                    f"PHY or Magic tier (e.g. \"Ymir's Crown: PHY\")."
                )
            is_ymir_base = normalize_ymir_base(raw_relic_base) is not None
            if is_ymir_base and tier_norm not in YMIR_RELIC_TIERS:
                return (
                    f"Ymir relic '{item_str}' must use a PHY or Magic tier "
                    f"(e.g. \"Ymir's Crown: PHY\", \"Ymir's Pendant: Magic\")."
                )
            if (not is_ymir_base) and tier_norm in YMIR_RELIC_TIERS:
                return (
                    f"Tier '{tier_norm}' is reserved for Ymir relics (Ymir's Crown, Wings, Emblem, Pendant). "
                    f"Use a standard tier such as Divine, Sage, or Destiny for '{raw_relic_base}'."
                )

        blocks.append(b)
        return None

    for line_idx, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line:
            # Blank line can separate blocks if current_block has fields
            if "item" in current_block and "qty" in current_block:
                err = commit_block(current_block)
                if err:
                    return ParseResult(is_valid=False, items=[], error_message=err)
                current_block = {}
            continue

        if ":" not in line:
            return ParseResult(
                is_valid=False,
                items=[],
                error_message=f"Line {line_idx} ('{line[:30]}') is missing a colon (:). Each line must be 'Category: ...', 'Item: ...', or 'Qty: ...'."
            )

        raw_key, raw_val = line.split(":", 1)
        key = RE_KEY_CLEAN.sub("", raw_key).lower().replace(" ", "").replace("_", "")
        val = RE_KEY_CLEAN.sub("", raw_val).strip()

        # Check ignored fields (e.g. IGN, Team)
        if key in IGNORED_KEYS:
            continue

        if key in ("category", "cat"):
            if "category" in current_block and "item" in current_block:
                err = commit_block(current_block)
                if err:
                    return ParseResult(is_valid=False, items=[], error_message=err)
                current_block = {}

            cat_norm = val.lower()
            if cat_norm not in ALLOWED_CATEGORIES:
                # Store raw val, will be validated or auto-classified when item is evaluated
                current_block["category"] = val
            else:
                current_block["category"] = ALLOWED_CATEGORIES[cat_norm]

        elif key in ("item", "itemname"):
            if "item" in current_block:
                err = commit_block(current_block)
                if err:
                    return ParseResult(is_valid=False, items=[], error_message=err)
                current_block = {}

            cleaned_item = sanitize_item_name(val)
            if not cleaned_item:
                return ParseResult(
                    is_valid=False,
                    items=[],
                    error_message=f"Item name cannot be empty on line {line_idx}."
                )
            if len(cleaned_item) > MAX_ITEM_LEN:
                return ParseResult(
                    is_valid=False,
                    items=[],
                    error_message=f"Item name on line {line_idx} is too long ({len(cleaned_item)} chars, max {MAX_ITEM_LEN})."
                )
            current_block["item"] = cleaned_item

        elif key in ("qty", "quantity", "count"):
            if "qty" in current_block:
                err = commit_block(current_block)
                if err:
                    return ParseResult(is_valid=False, items=[], error_message=err)
                current_block = {}

            # Handle 2x, x2, 2 pcs, etc.
            qty_clean = val.lower().rstrip("xpcs ").lstrip("x ")
            try:
                qty_int = int(qty_clean)
            except ValueError:
                return ParseResult(
                    is_valid=False,
                    items=[],
                    error_message=f"Invalid quantity '{val}' on line {line_idx}. Qty must be a whole number between {MIN_QTY} and {MAX_QTY}."
                )

            if not (MIN_QTY <= qty_int <= MAX_QTY):
                return ParseResult(
                    is_valid=False,
                    items=[],
                    error_message=f"Quantity {qty_int} on line {line_idx} is out of range. Allowed: {MIN_QTY}–{MAX_QTY}."
                )
            current_block["qty"] = qty_int

        else:
            return ParseResult(
                is_valid=False,
                items=[],
                error_message=f"Unrecognized field '{raw_key.strip()}' on line {line_idx}. Use Category, Item, or Qty."
            )

    # Commit any remaining block
    if current_block:
        err = commit_block(current_block)
        if err:
            return ParseResult(is_valid=False, items=[], error_message=err)

    if not blocks:
        return ParseResult(
            is_valid=False,
            items=[],
            error_message="No valid auction requests found in message."
        )

    parsed_items = []
    for b in blocks:
        item_str = b["item"]
        cat_str = b["category"]
        qty_val = b["qty"]

        if cat_str == "Gear":
            # 1. Check if item is a "Morrigane Set"
            if re.search(r"(?i)\b(?:morrigane'?s?|morigain'?s?)\s+set\b", item_str):
                lvl = extract_gear_tier_level(item_str)
                if lvl not in (70, 80, 90, 100):
                    return ParseResult(
                        is_valid=False,
                        items=[],
                        error_message=f"❌ Invalid Gear tier in '{item_str}'. Supported tiers are Lvl 70 (I), 80 (II), 90 (III), and 100 (IV)."
                    )
                # Decompose into Belt and Pendant monotonically:
                # Qty 1 or 2 -> 1 each (1 two-piece set); Qty >= 3 -> qty_val each (B06-F15)
                each_qty = 1 if qty_val in (1, 2) else qty_val
                parsed_items.append(
                    AuctionItemRequest(
                        category="Gear",
                        item="Morriganes Belt",
                        qty=each_qty,
                        canonical_item=f"Lvl {lvl} Royal Morriganes Belt"
                    )
                )
                parsed_items.append(
                    AuctionItemRequest(
                        category="Gear",
                        item="Morriganes Pendant",
                        qty=each_qty,
                        canonical_item=f"Lvl {lvl} Royal Morriganes Pendant"
                    )
                )
                continue

            # 2. Check compound items (separated by "and", "&", or comma)
            compound_parts = [p.strip() for p in re.split(r"(?i)\s+(?:and|&)\s+|\s*,\s*", item_str) if p.strip()]
            if len(compound_parts) > 1:
                part_canonicals = [canonicalize_item_name(p, "Gear") for p in compound_parts]
                invalid_parts = [p for p, pc in zip(compound_parts, part_canonicals) if not is_valid_gear_canonical(pc)]
                if invalid_parts:
                    return ParseResult(
                        is_valid=False,
                        items=[],
                        error_message=(
                            f"❌ Invalid Gear item '{invalid_parts[0]}'. Guild Auction only allows official tier gear items "
                            f"(e.g. Orleans Gloves, Cold Heart, Golden Bell, etc.)."
                        )
                    )
                for p, pc in zip(compound_parts, part_canonicals):
                    parsed_items.append(
                        AuctionItemRequest(
                            category="Gear",
                            item=p,
                            qty=qty_val,
                            canonical_item=pc
                        )
                    )
                continue

            # 3. Single Gear Item
            canon = canonicalize_item_name(item_str, "Gear")
            if not is_valid_gear_canonical(canon):
                sugg = suggest_gear(item_str)
                sugg_msg = f" Did you mean '{sugg}'?" if sugg else ""
                return ParseResult(
                    is_valid=False,
                    items=[],
                    error_message=(
                        f"❌ Invalid Gear item '{item_str}'.{sugg_msg} Guild Auction only allows official tier gear items "
                        f"(e.g. Orleans Gloves, Cold Heart, Golden Bell, etc.)."
                    )
                )
            parsed_items.append(
                AuctionItemRequest(
                    category="Gear",
                    item=item_str,
                    qty=qty_val,
                    canonical_item=canon
                )
            )

        elif cat_str == "Card":
            # 1. Check compound cards (separated by "and", "&", or comma)
            compound_parts = [p.strip() for p in re.split(r"(?i)\s+(?:and|&)\s+|\s*,\s*", item_str) if p.strip()]
            if len(compound_parts) > 1:
                part_canonicals = [canonicalize_item_name(p, "Card") for p in compound_parts]
                invalid_parts = [p for p, pc in zip(compound_parts, part_canonicals) if not is_valid_card_canonical(pc)]
                if invalid_parts:
                    sugg = suggest_card(invalid_parts[0])
                    sugg_msg = f" Did you mean '{sugg}'?" if sugg else ""
                    return ParseResult(
                        is_valid=False,
                        items=[],
                        error_message=(
                            f"❌ Invalid Card '{invalid_parts[0]}'.{sugg_msg} Guild Auction only drops the 8 official Mirage "
                            f"cards: Orc Hero, Orc Lord, Dracula, Goblin Leader, Osiris, Phreeoni, Mistress, and Angeling."
                        )
                    )
                for p, pc in zip(compound_parts, part_canonicals):
                    parsed_items.append(
                        AuctionItemRequest(
                            category="Card",
                            item=p,
                            qty=qty_val,
                            canonical_item=pc
                        )
                    )
                continue

            # 2. Single Card
            canon = canonicalize_item_name(item_str, "Card")
            if not is_valid_card_canonical(canon):
                sugg = suggest_card(item_str)
                sugg_msg = f" Did you mean '{sugg}'?" if sugg else ""
                return ParseResult(
                    is_valid=False,
                    items=[],
                    error_message=(
                        f"❌ Invalid Card '{item_str}'.{sugg_msg} Guild Auction only drops the 8 official Mirage "
                        f"cards: Orc Hero, Orc Lord, Dracula, Goblin Leader, Osiris, Phreeoni, Mistress, and Angeling."
                    )
                )
            parsed_items.append(
                AuctionItemRequest(
                    category="Card",
                    item=item_str,
                    qty=qty_val,
                    canonical_item=canon
                )
            )

        elif cat_str == "Chest":
            canon = canonicalize_item_name(item_str, "Chest")
            if not is_valid_chest_canonical(canon):
                return ParseResult(
                    is_valid=False,
                    items=[],
                    error_message=(
                        f"❌ Invalid Chest item '{item_str}'. Guild Auction only allows the official "
                        f"flat chests: Ymir's Radiant Orange Chest, Ymir's Amethyst Chest."
                    )
                )
            parsed_items.append(
                AuctionItemRequest(
                    category="Chest",
                    item=canon,
                    qty=qty_val,
                    canonical_item=canon
                )
            )

        elif cat_str == "Material":
            canon = canonicalize_item_name(item_str, "Material")
            if not is_valid_material_canonical(canon):
                return ParseResult(
                    is_valid=False,
                    items=[],
                    error_message=(
                        f"❌ Invalid Material item '{item_str}'. Guild Auction only allows the official "
                        f"flat material: Ymir Crystal."
                    )
                )
            parsed_items.append(
                AuctionItemRequest(
                    category="Material",
                    item=canon,
                    qty=qty_val,
                    canonical_item=canon
                )
            )

        elif cat_str == "Relic":
            canon = canonicalize_item_name(item_str, "Relic")
            if not canon or ":" not in canon:
                return ParseResult(
                    is_valid=False,
                    items=[],
                    error_message=f"Relic item '{item_str}' is missing a valid base relic name or tier."
                )
            parsed_items.append(
                AuctionItemRequest(
                    category="Relic",
                    item=item_str,
                    qty=qty_val,
                    canonical_item=canon
                )
            )

        else:
            canon = canonicalize_item_name(item_str, cat_str)
            parsed_items.append(
                AuctionItemRequest(
                    category=cat_str,
                    item=item_str,
                    qty=qty_val,
                    canonical_item=canon
                )
            )

    return ParseResult(is_valid=True, items=parsed_items, error_message=None)
