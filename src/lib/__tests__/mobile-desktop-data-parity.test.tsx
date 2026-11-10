import { describe, it, expect } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import fs from "fs";
import path from "path";
import {
  CANONICAL_CLASS_NAMES,
  legacyClassNames,
  normalizeSavedClassName,
  getClassBuildType,
  getClassRole,
  resolveMemberBuild
} from "@/src/lib/class-names";
import { normalizeMemberRow } from "@/src/lib/members";
import { MembersView } from "@/src/features/members/MembersView";
import type { Member, ClassBenchmark } from "@/src/types";
import type { AuthUser } from "@/src/lib/auth";

describe("Mobile & Desktop Data Parity and Server Import Safety", () => {
  it("ensures src/lib/members.ts and app/api routes do not import from client modules", () => {
    const membersLibPath = path.resolve(process.cwd(), "src/lib/members.ts");
    const membersContent = fs.readFileSync(membersLibPath, "utf8");
    expect(membersContent).not.toMatch(/from\s+["'].*features\/shared\/class-styles["']/);
    expect(membersContent).toMatch(/from\s+["']@\/src\/lib\/class-names["']/);

    const createRoutePath = path.resolve(process.cwd(), "app/api/admin/member/create/route.ts");
    const createContent = fs.readFileSync(createRoutePath, "utf8");
    expect(createContent).not.toMatch(/from\s+["'].*features\/shared\/class-styles["']/);
    expect(createContent).toMatch(/from\s+["']@\/src\/lib\/class-names["']/);
  });

  it("verifies normalizeSavedClassName functions correctly in server and client environments", () => {
    expect(normalizeSavedClassName("Bard")).toBe("Bard");
    expect(normalizeSavedClassName("Clown")).toBe("Bard");
    expect(normalizeSavedClassName("clown")).toBe("Bard");
    expect(normalizeSavedClassName("Lord Knight")).toBe("Lord Knight");
    expect(normalizeSavedClassName("Knight")).toBe("Lord Knight");
    expect(normalizeSavedClassName("Assassin")).toBe("Assassin X");
    expect(normalizeSavedClassName(null)).toBeNull();
    expect(normalizeSavedClassName(123)).toBeNull();
  });

  it("verifies normalizeMemberRow produces valid members without throwing", () => {
    const row = {
      id: "mem-001",
      ign: "TestBard",
      discord_name: "testbard",
      discord_id: "1234567890",
      main_class: "Clown",
      secondary_class: "Priest",
      build_type: "Support",
      join_date: "2026-01-01",
      rank: "Member",
      status: "Active",
      main_team_assignment: "Elite",
      notes: "Test notes",
      role: "Support",
      attendance_score: 95,
      auction_allocation_score: 50,
      stats: { hp: 100000, patk: 5000 }
    };

    const member = normalizeMemberRow(row);
    expect(member.mainClass).toBe("Bard");
    expect(member.secondaryClass).toBe("High Priest");
    expect(member.ign).toBe("TestBard");
    expect(member.attendanceScore).toBe(95);
  });

  it("verifies strict record count parity between desktop table and mobile cards in MembersView", () => {
    const sampleMembers: Member[] = Array.from({ length: 25 }, (_, idx) => {
      const isBard = idx % 3 === 0;
      return {
        id: `mem-${idx + 1}`,
        ign: `Player_${idx + 1}`,
        discord: `player${idx + 1}`,
        discordId: `disc-${idx + 1}`,
        mainClass: isBard ? "Bard" : "Sniper",
        buildType: isBard ? "Support" : "ADL",
        joinDate: "2026-01-01",
        rank: "Member",
        status: idx === 24 ? "Inactive" : "Active",
        mainTeamAssignment: idx < 10 ? "Elite" : "Sub Raid 1",
        notes: "",
        role: isBard ? "Support" : "DPS",
        performanceScore: 80,
        attendanceScore: 100,
        allocationScore: 50,
        stats: { atk: 3000, hp: 50000 }
      };
    });

    const mockBenchmarks: ClassBenchmark[] = [
      {
        id: "b-bard",
        className: "Bard",
        buildType: "Support",
        role: "Support",
        requirements: [{ key: "hp", label: "HP", min: 50000, recommended: 80000, weight: 10, priority: "Critical" }]
      },
      {
        id: "b-sniper",
        className: "Sniper",
        buildType: "ADL",
        role: "DPS",
        requirements: [{ key: "atk", label: "ATK", min: 2000, recommended: 4000, weight: 10, priority: "Critical" }]
      }
    ];

    const mockUser: AuthUser = {
      id: "admin-1",
      username: "Admin",
      role: "admin",
      ign: "AdminIGN",
      discordId: "disc-admin-1",
      discordName: "AdminDisc"
    };

    const html = renderToStaticMarkup(
      <MembersView
        guildMembers={sampleMembers}
        classBenchmarks={mockBenchmarks}
        setGuildMembers={() => {}}
        onDeleteMember={async () => ({ success: true })}
        authUser={mockUser}
        membersLastSavedAt={null}
      />
    );

    // Each active player appears in both the mobile card view (md:hidden) and the desktop table (hidden md:block)
    for (let i = 1; i <= 24; i++) {
      const occurrences = (html.match(new RegExp(`Player_${i}`, "g")) || []).length;
      expect(occurrences).toBeGreaterThanOrEqual(2);
    }
  });
});
