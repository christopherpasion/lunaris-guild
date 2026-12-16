import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RosterView } from "@/src/features/roster/RosterView";
import { RosterSlotCell } from "@/src/features/roster/RosterSlotCell";
import { createEmptyRosterTemplate } from "@/src/lib/roster";
import { formatShortBuildLabel, resolveMemberBuild } from "@/src/features/shared/class-styles";
import type { Member } from "@/src/types";

describe("Wide Google-Sheets-Style Roster View (Side-by-Side All + Bounded Zoom + GL/Siege)", () => {
  it("expands LunarisCommandCenter container to max-w-none only on the roster tab", () => {
    const commandCenterSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/components/LunarisCommandCenter.tsx"),
      "utf8"
    );
    expect(commandCenterSource).toContain('activeView === "roster" ? "max-w-none" : "max-w-[1800px]"');
  });

  it("renders Elite and Sub side-by-side in All view (4+6 bounded columns in GL) with Fit zoom, Builds toggle, and non-wrapping party status pills", () => {
    const template = createEmptyRosterTemplate();
    const sampleMember: Member = {
      id: "m-1",
      ign: "KoreanImport",
      discord: "koreanimport",
      discordId: "111",
      mainClass: "Paladin",
      buildType: "Sacrifice Defender",
      joinDate: "2026-01-01",
      rank: "Core",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "Support",
      stats: {} as any,
      attendanceScore: 100,
      allocationScore: 50,
      performanceScore: 95
    };
    template[0].parties[0].slots[0].member = sampleMember;

    const glHtml = renderToStaticMarkup(
      React.createElement(RosterView, {
        guildMembers: [sampleMember],
        classBenchmarks: [],
        guildEvents: [],
        rosters: template,
        setRosters: () => {},
        rosterLocked: false,
        setRosterLocked: () => {},
        warMode: "GL"
      })
    );

    expect(glHtml).toContain('data-testid="roster-team-filter"');
    expect(glHtml).toContain('data-testid="roster-zoom-controls"');
    expect(glHtml).toContain('data-testid="roster-builds-toggle"');
    expect(glHtml).toContain('data-testid="roster-zoom-board"');
    expect(glHtml).toContain("lg:w-max");
    expect(glHtml).toContain("lg:grid-cols-[max-content_max-content]");
    expect(glHtml).toContain("lg:grid-cols-[repeat(4,184px)]");
    expect(glHtml).toContain("lg:grid-cols-[repeat(6,184px)]");
    expect(glHtml).toContain("Fit");

    // Builds toggle defaults to OFF so full IGN shows and inline build tag is omitted
    expect(glHtml).toContain("KoreanImport");
    expect(glHtml).not.toContain('data-testid="roster-slot-build-tag"');
    expect(glHtml).toContain("KoreanImport — Paladin • Sacrifice Defender");

    // Party status pills ("4 Open" / "Empty") never wrap onto 2 lines
    expect(glHtml).toContain("shrink-0 whitespace-nowrap");
    expect(glHtml).toContain("4 Open");

    // Ensure button labels remain clean (no "Side-by-Side" or "(4x3)"/"(6x3)" text)
    expect(glHtml).not.toContain("Side-by-Side");
    expect(glHtml).not.toContain("(4x3)");
    expect(glHtml).not.toContain("(6x3)");
  });

  it("renders short 2-5 char build tags when showBuild is enabled on RosterSlotCell and strips stale old-class builds", () => {
    const sampleMember: Member = {
      id: "m-2",
      ign: "狼Gengar",
      discord: "gengar",
      discordId: "222",
      mainClass: "Professor",
      buildType: "Bolter/Diamond dust",
      joinDate: "2026-01-01",
      rank: "Core",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "DPS",
      stats: {} as any,
      attendanceScore: 100,
      allocationScore: 50,
      performanceScore: 95
    };

    const slotHtml = renderToStaticMarkup(
      React.createElement(RosterSlotCell, {
        slot: { id: "s1", role: "DPS", member: sampleMember },
        cardId: "slot-1",
        raidId: "elite",
        partyId: "p1",
        allMembers: [sampleMember],
        recommendationByMemberId: new Map(),
        focused: false,
        onFocus: () => {},
        onDragStart: () => {},
        onDragEnd: () => {},
        onDragEnter: () => {},
        onDrop: () => {},
        onToggleLock: () => {},
        onAssign: () => {},
        onClear: () => {},
        rosterLocked: false,
        compact: true,
        showBuild: true
      })
    );

    expect(slotHtml).toContain('data-testid="roster-slot-build-tag"');
    expect(slotHtml).toContain('title="Bolter/Diamond dust"');
    expect(slotHtml).toContain(">Bolt<");

    // Verify short tag mappings across guild builds
    expect(formatShortBuildLabel("Sacrifice Defender")).toBe("Devo");
    expect(formatShortBuildLabel("Soul Destroyer")).toBe("SD");
    expect(formatShortBuildLabel("FS / ME")).toBe("FS/ME");
    expect(formatShortBuildLabel("Full Support Healer")).toBe("FS");
    expect(formatShortBuildLabel("Acid Bomb")).toBe("AB");
    expect(formatShortBuildLabel("Arrow Vulcan DPS")).toBe("AV");

    // Verify stale old-class builds are sanitized out by resolveMemberBuild
    expect(resolveMemberBuild({ ign: "〆Eurasia", mainClass: "Assassin X", buildType: "Acid Bomb Creator", role: "DPS" })).toBe("DPS");
    expect(resolveMemberBuild({ ign: "MeowieWowie", mainClass: "Bard", buildType: "FS / DPS", role: "Support" })).toBe("Support");
    expect(resolveMemberBuild({ ign: "Baldasaur", mainClass: "Druid", buildType: "Throwing", role: "DPS" })).toBe("DPS");
  });

  it("renders Elite and Sub side-by-side in Siege / WOE mode (3+6 bounded columns across 4 rows)", () => {
    const template = createEmptyRosterTemplate();
    const woeHtml = renderToStaticMarkup(
      React.createElement(RosterView, {
        guildMembers: [],
        classBenchmarks: [],
        guildEvents: [],
        rosters: template,
        setRosters: () => {},
        rosterLocked: false,
        setRosterLocked: () => {},
        warMode: "WOE"
      })
    );

    expect(woeHtml).toContain("WOE RAID ELITE 1");
    expect(woeHtml).toContain("WOE RAID ELITE 2");
    expect(woeHtml).toContain("WOE SUB RAID 1");
    expect(woeHtml).toContain("WOE SUB RAID 2");
    expect(woeHtml).toContain("lg:grid-cols-[max-content_max-content]");
    expect(woeHtml).toContain("lg:grid-cols-[repeat(3,184px)]");
    expect(woeHtml).toContain("lg:grid-cols-[repeat(6,184px)]");
  });

  it("uses v2 zoom/fit keys and removes the max-h-[74vh] outer scroll trap from RosterView", () => {
    const rosterSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/features/roster/RosterView.tsx"),
      "utf8"
    );
    expect(rosterSource).not.toContain("max-h-[74vh]");
    expect(rosterSource).toContain("lunaris.roster.teamFilter.v2");
    expect(rosterSource).toContain("lunaris.roster.fitZoom.v2");
    expect(rosterSource).toContain("lunaris.roster.zoom.v2");
    expect(rosterSource).toContain('data-testid="roster-sync-sheet"');
  });

  it("exposes Sync Sheet button on RosterView and maps Google Sheet partyNamesMeta in MemberPortalView", () => {
    const commandCenterSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/components/LunarisCommandCenter.tsx"),
      "utf8"
    );
    const memberPortalSource = fs.readFileSync(
      path.resolve(process.cwd(), "src/components/MemberPortalView.tsx"),
      "utf8"
    );
    const rosterCurrentRouteSource = fs.readFileSync(
      path.resolve(process.cwd(), "app/api/roster/current/route.ts"),
      "utf8"
    );

    expect(commandCenterSource).toContain("partyNamesMeta={partyNamesMeta}");
    expect(memberPortalSource).toContain("getRosterPartyLabel(raid, party, partyNamesMeta, warMode || \"GL\")");
    expect(rosterCurrentRouteSource).toContain('"Cache-Control": "private, no-store, no-cache, must-revalidate"');
    expect(rosterCurrentRouteSource).not.toContain("s-maxage=60");
  });
});
