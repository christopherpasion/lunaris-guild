import { describe, expect, it } from "vitest";
import { getBidEligibility } from "@/src/lib/auction";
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
