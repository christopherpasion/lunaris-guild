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
  "Luminous Aegis"
] as const;

export const CANONICAL_RELIC_TIERS: readonly string[] = [
  "Sage",
  "Divine",
  "Destiny",
  "Aurora",
  "Celestial",
  "Omniverse"
] as const;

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
  "Luminous Aegis: Sage"
] as const;

export const CANONICAL_AUCTION_CATALOG: Record<"Card" | "Gear" | "Relic", readonly string[]> = {
  Card: CANONICAL_CARDS,
  Gear: CANONICAL_GEARS,
  Relic: CANONICAL_RELICS
};
