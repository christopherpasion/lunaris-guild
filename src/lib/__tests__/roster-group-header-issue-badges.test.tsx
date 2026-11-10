import { describe, it, expect, vi } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { RosterView } from "@/src/features/roster/RosterView";
import type { Member, RosterRaid, ClassName, RoleName } from "@/src/types";

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: vi.fn(() => ({
      select: vi.fn().mockReturnThis(),
      order: vi.fn().mockReturnThis(),
      limit: vi.fn().mockResolvedValue({ data: [], error: null })
    }))
  }
}));

describe("Roster Group Header Issue Badges Regression", () => {
  const makeMember = (id: string, ign: string, mainClass: ClassName = "Lord Knight", role: RoleName = "All-Rounder"): Member => ({
    id,
    ign,
    discord: ign.toLowerCase(),
    discordId: "123456789012345678",
    mainClass,
    role,
    buildType: "General",
    joinDate: "2025-01-01",
    rank: "Member",
    status: "Active",
    mainTeamAssignment: "Bench",
    notes: "Tactical anchor",
    stats: {},
    attendanceScore: 90,
    allocationScore: 85,
    performanceScore: 88,
    previousIgns: []
  });

  it("verifies roster group headers never render yellow warning badges or issue counts for filled parties in GL mode", () => {
    const mockRosters: RosterRaid[] = [
      {
        id: "raid-1",
        name: "Elite Team",
        parties: [
          {
            id: "party-1",
            number: 1,
            warnings: ["Missing healer", "Duplicate Sniper x2"],
            strength: 85,
            slots: [
              { id: "s1", role: "Healer", member: makeMember("m1", "Player1", "High Priest", "Healer") },
              { id: "s2", role: "Support", member: makeMember("m2", "Player2", "Paladin", "Support") },
              { id: "s3", role: "All-Rounder", member: makeMember("m3", "Player3", "Lord Knight", "All-Rounder") },
              { id: "s4", role: "DPS", member: makeMember("m4", "Player4", "Sniper", "DPS") },
              { id: "s5", role: "DPS", member: makeMember("m5", "Player5", "Sniper", "DPS") }
            ]
          },
          {
            id: "party-2",
            number: 2,
            warnings: ["Missing support"],
            strength: 70,
            slots: [
              { id: "s6", role: "Healer", member: makeMember("m6", "Player6", "High Priest", "Healer") },
              { id: "s7", role: "Support", member: makeMember("m7", "Player7", "Paladin", "Support") },
              { id: "s8", role: "All-Rounder", member: makeMember("m8", "Player8", "Lord Knight", "All-Rounder") },
              { id: "s9", role: "DPS", member: makeMember("m9", "Player9", "High Wizard", "DPS") },
              { id: "s10", role: "DPS", member: makeMember("m10", "Player10", "High Wizard", "DPS") }
            ]
          },
          {
            id: "party-3",
            number: 3,
            warnings: ["Missing healer"],
            strength: 60,
            slots: [
              { id: "s11", role: "Healer", member: makeMember("m11", "Player11", "High Priest", "Healer") },
              { id: "s12", role: "Support", member: makeMember("m12", "Player12", "Paladin", "Support") },
              { id: "s13", role: "All-Rounder", member: makeMember("m13", "Player13", "Lord Knight", "All-Rounder") },
              { id: "s14", role: "DPS", member: makeMember("m14", "Player14", "Assassin X", "DPS") },
              { id: "s15", role: "DPS", member: makeMember("m15", "Player15", "Assassin X", "DPS") }
            ]
          }
        ]
      }
    ];

    const partyNamesMeta = {
      "Elite Team": {
        "1": "TOP MVP – PORTAL DEF",
        "2": "TOP 2",
        "3": "TOP MVP – MVP PRIORITY"
      }
    };

    const html = renderToStaticMarkup(
      React.createElement(RosterView, {
        guildMembers: [],
        classBenchmarks: [],
        guildEvents: [],
        rosters: mockRosters,
        setRosters: () => {},
        rosterLocked: false,
        setRosterLocked: () => {},
        warMode: "GL",
        partyNamesMeta
      })
    );

    // Group header names must be preserved
    expect(html).toContain("TOP MVP – PORTAL DEF");
    expect(html).toContain("TOP 2");
    expect(html).toContain("TOP MVP – MVP PRIORITY");

    // Must show Full badge for 5/5 squads
    expect(html).toContain("Full");

    // REGRESSION GUARD: Must NEVER render issue count badges or warning text in group headers
    expect(html).not.toContain("Issue");
    expect(html).not.toContain("Issues");
    expect(html).not.toContain("2 Issues");
    expect(html).not.toContain("1 Issue");
    expect(html).not.toContain("Party warnings");
    expect(html).not.toMatch(/\b\d+\s+Issues?\b/);
  });

  it("custom-named parties in WOE mode never display issue badges even with multiple composition warnings", () => {
    const dynamicParty: RosterRaid[] = [
      {
        id: "raid-1",
        name: "Elite Team",
        parties: [
          {
            id: "dyn-p4",
            number: 4,
            warnings: ["Server-origin anomaly warning", "Duplicate class warning", "Missing paladin"],
            strength: 90,
            slots: [
              { id: "ds1", role: "Healer", member: makeMember("dm1", "DynPlayer1", "High Priest", "Healer") },
              { id: "ds2", role: "Support", member: makeMember("dm2", "DynPlayer2", "Paladin", "Support") },
              { id: "ds3", role: "All-Rounder", member: makeMember("dm3", "DynPlayer3", "Lord Knight", "All-Rounder") },
              { id: "ds4", role: "DPS", member: makeMember("dm4", "DynPlayer4", "Sniper", "DPS") },
              { id: "ds5", role: "DPS", member: makeMember("dm5", "DynPlayer5", "Sniper", "DPS") }
            ]
          }
        ]
      }
    ];

    const html = renderToStaticMarkup(
      React.createElement(RosterView, {
        guildMembers: [],
        classBenchmarks: [],
        guildEvents: [],
        rosters: dynamicParty,
        setRosters: () => {},
        rosterLocked: false,
        setRosterLocked: () => {},
        warMode: "WOE",
        partyNamesMeta: {
          "Elite Team": {
            "4": "CASTLE DEFENSE SQUAD"
          }
        }
      })
    );

    expect(html).toContain("CASTLE DEFENSE SQUAD");
    expect(html).toContain("Full");
    expect(html).not.toContain("Issue");
    expect(html).not.toContain("Issues");
    expect(html).not.toContain("3 Issues");
    expect(html).not.toContain("Party warnings");
    expect(html).not.toMatch(/\b\d+\s+Issues?\b/);
  });
});
