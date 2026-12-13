/**
 * src/data/auction-catalog.ts
 * Single Source of Truth (SSOT) for Canonical Guild Auction Items.
 * Exactly mirrors the Discord Bot's authoritative item normalization
 * engine in services/auction_parser.py and Google Sheets 'Guild Auction'.
 */

export const CANONICAL_CARDS: readonly string[] = [
  "Mirage: Dracula Card",
  "Mirage: Mistress Card",
  "Mirage: Orc Hero Card",
  "Mirage: Phreeoni Card",
  "Mirage: Goblin Leader Card",
  "Mirage: Angeling Card",
  "Mirage: Orc Lord Card",
  "Mirage: Osiris Card"
] as const;

export const CANONICAL_GEARS: readonly string[] = [
  "Lvl 90 Royal Cold Heart",
  "Lvl 90 Royal Kind Heart",
  "Lvl 90 Royal Bradium Brooch",
  "Lvl 90 Royal Clamorous Ring",
  "Lvl 90 Royal Nile Rose",
  "Lvl 90 Royal Orleans Gloves",
  "Lvl 90 Royal Orleans Necklace",
  "Lvl 90 Royal Rogue Treasure",
  "Lvl 90 Royal Morriganes Belt",
  "Lvl 90 Royal Morriganes Pendant",
  "Lvl 90 Royal Eye of Dullahan",
  "Lvl 90 Royal Safety Ring",
  "Lvl 90 Royal Flower Ring",
  "Lvl 90 Royal Golden Bell"
] as const;

export const CANONICAL_RELIC_BASES: readonly string[] = [
  "Blade of Decay",
  "Blade of Oblivion",
  "Blade of Ruin",
  "Blessed Laurel",
  "Eternal Strings",
  "Harmony Crystal",
  "Intimidating Horn",
  "Judex Scepter",
  "Luminous Aegis",
  "Ymir's Crown",
  "Ymir's Wings",
  "Ymir's Emblem",
  "Ymir's Pendant"
] as const;

export const CANONICAL_RELIC_TIERS: readonly string[] = [
  "Sage",
  "Divine",
  "Destiny",
  "Aurora",
  "Celestial",
  "Omniverse"
] as const;

// Ymir relic bases are a closed set that can ONLY pair with the PHY / Magic tiers.
export const YMIR_RELIC_TIERS: readonly string[] = ["PHY", "Magic"] as const;

const YMIR_RELIC_BASE_SET: ReadonlySet<string> = new Set([
  "Ymir's Crown",
  "Ymir's Wings",
  "Ymir's Emblem",
  "Ymir's Pendant"
]);

/** Returns the valid tiers for a given relic base (Ymir bases -> PHY/Magic; others -> standard tiers). */
export function getRelicTiersForBase(base: string): readonly string[] {
  return YMIR_RELIC_BASE_SET.has(base) ? YMIR_RELIC_TIERS : CANONICAL_RELIC_TIERS;
}

// Most common pre-composed guild relics for 1-click selection
export const CANONICAL_RELICS: readonly string[] = [
  "Blade of Decay: Aurora",
  "Blade of Decay: Destiny",
  "Blade of Decay: Sage",
  "Blade of Oblivion: Omniverse",
  "Blade of Oblivion: Sage",
  "Blade of Ruin: Divine",
  "Blessed Laurel: Destiny",
  "Blessed Laurel: Sage",
  "Eternal Strings: Aurora",
  "Eternal Strings: Destiny",
  "Eternal Strings: Divine",
  "Eternal Strings: Sage",
  "Harmony Crystal: Destiny",
  "Harmony Crystal: Sage",
  "Intimidating Horn: Aurora",
  "Intimidating Horn: Destiny",
  "Judex Scepter: Destiny",
  "Luminous Aegis: Divine",
  "Luminous Aegis: Omniverse",
  "Luminous Aegis: Sage",
  "Ymir's Crown: PHY",
  "Ymir's Crown: Magic",
  "Ymir's Wings: PHY",
  "Ymir's Wings: Magic",
  "Ymir's Emblem: PHY",
  "Ymir's Emblem: Magic",
  "Ymir's Pendant: PHY",
  "Ymir's Pendant: Magic"
] as const;

export const CANONICAL_CHESTS: readonly string[] = [
  "Ymir's Radiant Orange Chest",
  "Ymir's Amethyst Chest"
] as const;

export const CANONICAL_MATERIALS: readonly string[] = [
  "Ymir Crystal"
] as const;

export const CANONICAL_AUCTION_CATALOG: Record<"Card" | "Gear" | "Relic" | "Chest" | "Material", readonly string[]> = {
  Card: CANONICAL_CARDS,
  Gear: CANONICAL_GEARS,
  Relic: CANONICAL_RELICS,
  Chest: CANONICAL_CHESTS,
  Material: CANONICAL_MATERIALS
};

const YMIR_BASE_PATTERNS: ReadonlyArray<readonly [RegExp, string]> = [
  [/ymir'?s?\s+crown/i, "Ymir's Crown"],
  [/ymir'?s?\s+wings?/i, "Ymir's Wings"],
  [/ymir'?s?\s+emblem/i, "Ymir's Emblem"],
  [/ymir'?s?\s+pendant/i, "Ymir's Pendant"]
];

const FLAT_TRAILING_TIER_RE =
  /(?:[:\-\s]+)\b(sage|divine|devine|aurora|celestial|omniverse|destiny|phy|magic)\b\s*$/i;

function normalizeFlatItemKey(itemName: string): string {
  let clean = (itemName || "")
    .replace(/[\u2018\u2019`]/g, "'")
    .replace(/[()[\]]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  clean = clean.replace(FLAT_TRAILING_TIER_RE, "").trim();
  clean = clean.replace(/[:\-_~|]+$/, "").trim();
  return clean.toLowerCase();
}

const CHEST_ALIAS_MAP: Record<string, string> = {
  "ymir's radiant orange chest": "Ymir's Radiant Orange Chest",
  "ymirs radiant orange chest": "Ymir's Radiant Orange Chest",
  "ymir radiant orange chest": "Ymir's Radiant Orange Chest",
  "radiant orange chest": "Ymir's Radiant Orange Chest",
  "ymir's orange chest": "Ymir's Radiant Orange Chest",
  "ymir's radiant chest": "Ymir's Radiant Orange Chest",
  "ymir's amethyst chest": "Ymir's Amethyst Chest",
  "ymirs amethyst chest": "Ymir's Amethyst Chest",
  "ymir amethyst chest": "Ymir's Amethyst Chest",
  "amethyst chest": "Ymir's Amethyst Chest"
};

const MATERIAL_ALIAS_MAP: Record<string, string> = {
  "ymir crystal": "Ymir Crystal",
  "ymir's crystal": "Ymir Crystal",
  "ymirs crystal": "Ymir Crystal"
};

/** Resolves free-text to a canonical Chest item name, or null if unrecognized/ambiguous. */
export function resolveChestItem(itemName: string): string | null {
  const clean = normalizeFlatItemKey(itemName);
  if (!clean) return null;
  if (CHEST_ALIAS_MAP[clean]) return CHEST_ALIAS_MAP[clean];
  if (clean.includes("chest") && clean.includes("ymir")) {
    if (clean.includes("radiant") && clean.includes("orange")) {
      return "Ymir's Radiant Orange Chest";
    }
    if (clean.includes("amethyst")) {
      return "Ymir's Amethyst Chest";
    }
  }
  return null;
}

/** Resolves free-text to a canonical Material item name, or null if unrecognized. */
export function resolveMaterialItem(itemName: string): string | null {
  const clean = normalizeFlatItemKey(itemName);
  if (!clean) return null;
  if (MATERIAL_ALIAS_MAP[clean]) return MATERIAL_ALIAS_MAP[clean];
  if (clean.includes("ymir") && clean.includes("crystal")) {
    return "Ymir Crystal";
  }
  return null;
}

/** Resolves free-text to a recognized Ymir relic base name, or null when it is not one. */
export function resolveYmirBase(itemName: string): string | null {
  const normalized = (itemName || "").replace(/[\u2018\u2019`]/g, "'");
  for (const [pattern, base] of YMIR_BASE_PATTERNS) {
    if (pattern.test(normalized)) {
      return base;
    }
  }
  return null;
}

export type AuctionItemValidation =
  | { ok: true; canonicalItem?: string }
  | { ok: false; error: string };

/**
 * Cross-validates a free-text item against the selected category so the web portal cannot
 * file an item under the wrong category (e.g. a Chest or Material as a Relic) or attach an illegal tier.
 * Mirrors the Discord bot rules in services/auction_parser.py.
 */
export function validateAuctionItemForCategory(category: string, itemName: string): AuctionItemValidation {
  const raw = (itemName || "").trim();
  const lower = raw.replace(/[\u2018\u2019`]/g, "'").toLowerCase();
  const cat = (category || "").trim().toLowerCase();

  // Chests are a flat, tier-less closed category and must not be filed elsewhere.
  const resolvedChest = resolveChestItem(raw);
  if (resolvedChest) {
    if (cat !== "chest") {
      return { ok: false, error: `'${raw}' is a Chest item. Please select the Chest category.` };
    }
    return { ok: true, canonicalItem: resolvedChest };
  }
  if (cat === "chest" || (lower.includes("chest") && lower.includes("ymir"))) {
    return {
      ok: false,
      error: `Invalid Chest item '${raw}'. Allowed Chest items: ${CANONICAL_CHESTS.join(", ")}.`
    };
  }

  // Materials are a flat, tier-less closed category and must not be filed elsewhere.
  const resolvedMaterial = resolveMaterialItem(raw);
  if (resolvedMaterial) {
    if (cat !== "material") {
      return { ok: false, error: `'${raw}' is a Material item. Please select the Material category.` };
    }
    return { ok: true, canonicalItem: resolvedMaterial };
  }
  if (cat === "material") {
    return {
      ok: false,
      error: `Invalid Material item '${raw}'. Allowed Material items: ${CANONICAL_MATERIALS.join(", ")}.`
    };
  }

  // Ymir relics take exactly one tier, and only PHY or Magic.
  const ymirBase = resolveYmirBase(raw);
  if (ymirBase) {
    if (cat !== "relic") {
      return { ok: false, error: `'${raw}' is a Relic item. Please select the Relic category.` };
    }
    const tierMatch = raw.match(/(?:[:\-\s]+)([A-Za-z]+)\s*$/);
    const tier = (tierMatch?.[1] || "").toLowerCase();
    if (tier !== "phy" && tier !== "magic") {
      return {
        ok: false,
        error: `Ymir relic '${raw}' must use exactly one PHY or Magic tier (e.g. "${ymirBase}: PHY").`
      };
    }
    return { ok: true, canonicalItem: `${ymirBase}: ${tier === "phy" ? "PHY" : "Magic"}` };
  }

  return { ok: true };
}
