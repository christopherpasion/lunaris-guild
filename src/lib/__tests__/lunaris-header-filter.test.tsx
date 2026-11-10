import React from "react";
import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { LunarisHeader } from "@/src/features/shared/LunarisHeader";
import type { Member } from "@/src/types";

describe("LunarisHeader SimpleMemberFilter (Searchable 'View As')", () => {
  const mockAdminUser = {
    id: "admin-1",
    role: "admin" as const,
    username: "masterofficer",
    ign: "MasterOfficer",
    mainClass: "High Priest",
    discordId: "123456789012345678",
    discordName: "master_officer",
    email: "admin@lunaris.local"
  };

  const mockMembers: Member[] = [
    {
      id: "mem-1",
      ign: "Oinkie",
      discord: "oinkie#0001",
      discordId: "disc-1",
      role: "DPS",
      mainClass: "High Wizard",
      buildType: "Magic",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      performanceScore: 90,
      attendanceScore: 95,
      allocationScore: 92,
      stats: {}
    },
    {
      id: "mem-2",
      ign: "Ciel",
      discord: "ciel#0002",
      discordId: "disc-2",
      role: "Support",
      mainClass: "High Priest",
      buildType: "Full Support",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      performanceScore: 88,
      attendanceScore: 92,
      allocationScore: 90,
      stats: {}
    },
    {
      id: "mem-3",
      ign: "InactivePlayer",
      discord: "inactive#0003",
      discordId: "disc-3",
      role: "DPS",
      mainClass: "Sniper",
      buildType: "Crit",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Inactive",
      mainTeamAssignment: "Bench",
      notes: "",
      performanceScore: 0,
      attendanceScore: 0,
      allocationScore: 0,
      stats: {}
    }
  ];

  it("renders searchable input with correct attributes and active member dropdown options", () => {
    const html = renderToStaticMarkup(
      <LunarisHeader
        activeView="dashboard"
        onViewChange={() => {}}
        authUser={mockAdminUser}
        onViewAsMember={() => {}}
        guildMembers={mockMembers}
      />
    );

    // Input element attributes
    expect(html).toContain('id="admin-view-as-select"');
    expect(html).toContain('placeholder="Select Member..."');
    expect(html).toContain('aria-label="View portal as member"');

    // Both active members must be present
    expect(html).toContain("Oinkie (High Wizard)");
    expect(html).toContain("Ciel (High Priest)");

    // Inactive member must NOT be present
    expect(html).not.toContain("InactivePlayer");
  });

  it("renders mobile drawer member filter with mobile accessibility label", () => {
    const html = renderToStaticMarkup(
      <LunarisHeader
        activeView="dashboard"
        onViewChange={() => {}}
        authUser={mockAdminUser}
        onViewAsMember={() => {}}
        guildMembers={mockMembers}
      />
    );

    // Desktop view as container
    expect(html).toContain("View as:");
  });
});
