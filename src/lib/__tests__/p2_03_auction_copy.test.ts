import { describe, expect, it } from "vitest";
import { getBidEligibility } from "@/src/lib/auction";
import {
  CANONICAL_AUCTION_CATALOG,
  CANONICAL_CHESTS,
  CANONICAL_MATERIALS,
  CANONICAL_RELICS,
  CANONICAL_RELIC_BASES,
  CANONICAL_RELIC_TIERS,
  YMIR_RELIC_TIERS,
  getRelicTiersForBase
} from "@/src/data/auction-catalog";
import type { AuctionItem, Member } from "@/src/types";

describe("B10-F13: Auction Eligibility & Copy Truthfulness", () => {
  const sampleItem: AuctionItem = {
    id: "item-1",
    eventId: "ev-1",
    name: "Mirage: Angeling Card",
    category: "Cards",
    quantity: 1,
    minBid: 100,
    maxBid: 1000,
    priorityClasses: ["High Priest"],
    perMemberLimit: 1
  };

  const activeMember: Member = {
    id: "mem-1",
    ign: "HealerOne",
    discord: "HealerOne#1234",
    discordId: "123456789",
    mainClass: "High Priest",
    buildType: "Support",
    joinDate: "2026-01-01",
    rank: "Member",
    status: "Active",
    mainTeamAssignment: "Elite",
    notes: "",
    role: "Healer",
    stats: {
      hp: 100000,
      sp: 2000,
      atk: 1000,
      matk: 5000,
      def: 800,
      mdef: 900,
      hit: 300,
      flee: 250,
      crit: 50,
      aspd: 180,
      speed: 100,
      gearRating: 85000
    },
    attendanceScore: 90,
    performanceScore: 85,
    allocationScore: 40
  };

  it("labels inactive member as 'Member is inactive' rather than unconditionally 'Eligible'", () => {
    const inactiveMember: Member = {
      ...activeMember,
      id: "mem-inactive",
      status: "Inactive"
    };

    const result = getBidEligibility(inactiveMember, sampleItem, []);
    expect(result.eligible).toBe(false);
    expect(result.reason).toBe("Member is inactive");
    expect(result.reason).not.toContain("Eligible with balanced priority");
  });

  it("labels active eligible member with 'Eligible with balanced priority'", () => {
    const result = getBidEligibility(activeMember, sampleItem, []);
    expect(result.eligible).toBe(true);
    expect(result.reason).toBe("Eligible with balanced priority");
  });

  it("labels class mismatch accurately", () => {
    const knightMember: Member = {
      ...activeMember,
      id: "mem-knight",
      mainClass: "Lord Knight"
    };

    const result = getBidEligibility(knightMember, sampleItem, []);
    expect(result.eligible).toBe(false);
    expect(result.reason).toBe("Class is outside item priority");
  });
});

describe("Auction Catalog: Ymir Relic Tiers & Chest Category", () => {
  const YMIR_BASES = [
    "Ymir's Crown",
    "Ymir's Wings",
    "Ymir's Emblem",
    "Ymir's Pendant"
  ];

  it("exposes PHY/Magic as the Ymir-only tier set", () => {
    expect(YMIR_RELIC_TIERS).toEqual(["PHY", "Magic"]);
  });

  it("resolves Ymir bases to PHY/Magic and other bases to standard tiers", () => {
    for (const base of YMIR_BASES) {
      expect(getRelicTiersForBase(base)).toBe(YMIR_RELIC_TIERS);
      expect(getRelicTiersForBase(base)).toEqual(["PHY", "Magic"]);
    }
    expect(getRelicTiersForBase("Luminous Aegis")).toBe(CANONICAL_RELIC_TIERS);
    expect(getRelicTiersForBase("Blade of Ruin")).toBe(CANONICAL_RELIC_TIERS);
  });

  it("registers all four Ymir bases in the canonical relic base set", () => {
    for (const base of YMIR_BASES) {
      expect(CANONICAL_RELIC_BASES).toContain(base);
    }
  });

  it("includes exactly the 8 Ymir base x PHY/Magic presets and no standard-tier Ymir preset", () => {
    for (const base of YMIR_BASES) {
      expect(CANONICAL_RELICS).toContain(`${base}: PHY`);
      expect(CANONICAL_RELICS).toContain(`${base}: Magic`);
    }
    for (const preset of CANONICAL_RELICS) {
      const isYmir = YMIR_BASES.some((base) => preset.startsWith(`${base}: `));
      if (isYmir) {
        const tier = preset.split(": ").slice(1).join(": ");
        expect(["PHY", "Magic"]).toContain(tier);
      }
    }
  });

  it("exposes the flat Chest and Material categories with canonical items", () => {
    expect(CANONICAL_CHESTS).toContain("Ymir's Radiant Orange Chest");
    expect(CANONICAL_CHESTS).toContain("Ymir's Amethyst Chest");
    expect(CANONICAL_MATERIALS).toContain("Ymir Crystal");
    expect(CANONICAL_AUCTION_CATALOG.Chest).toBe(CANONICAL_CHESTS);
    expect(CANONICAL_AUCTION_CATALOG.Material).toBe(CANONICAL_MATERIALS);
    expect(Object.keys(CANONICAL_AUCTION_CATALOG)).toEqual(
      expect.arrayContaining(["Card", "Gear", "Relic", "Chest", "Material"])
    );
  });
});
