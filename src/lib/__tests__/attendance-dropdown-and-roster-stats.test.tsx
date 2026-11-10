import { describe, it, expect, vi } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { AttendanceView } from "@/src/features/attendance/AttendanceView";
import { MemberDetailModal } from "@/src/features/shared/MemberDetailModal";
import type { AuthUser } from "@/src/lib/auth";
import type { Event, Member, ClassBenchmark } from "@/src/types";

describe("Attendance Dropdown Redesign & Roster Member Stats Editor", () => {
  const sampleEvent: Event = {
    id: "event-gl-1",
    name: "Guild League Championship 2026 Finals",
    type: "Guild League",
    startsAt: "2026-12-31T20:00:00Z",
    teamSize: 30,
    partyCount: 5,
    attendanceRequirement: 1
  };

  const sampleMemberWithStats: Member = {
    id: "mem-101",
    ign: "AresWarrior",
    discord: "ares_warrior",
    discordId: "987654321012345678",
    mainClass: "Lord Knight",
    buildType: "Pierce / Tank",
    joinDate: "2025-01-15",
    rank: "Core",
    status: "Active",
    mainTeamAssignment: "Elite",
    notes: "Frontline primary breaker",
    role: "All-Rounder",
    stats: {
      hp: 195400,
      gearRating: 88500,
      patk: 7600,
      matk: 0, // Legitimate 0 MATK for physical class
      defense: 920,
      magicDefense: 540,
      aggressive: 510,
      defensive: 630,
      physicalDamageBonus: 82.5,
      magicDamageBonus: 0, // Legitimate 0% MDMG bonus for physical class
      physicalAttackPercent: 92.0,
      magicAttackPercent: 0,
      demiHumanDamage: 36.0,
      mediumDamage: 26.0,
      physicalDamageReduction: 15.0,
      magicDamageReduction: 12.5,
      mediumReduction: 12.0,
      demiHumanReduction: 28.5,
      enhancement_weapon_main: 86,
      enhancement_weapon_offhand: 80
    },
    attendanceScore: 95,
    allocationScore: 90,
    performanceScore: 92,
    hasUltimate: true,
    hasHydra: true,
    hasSkelWorker: false,
    censusResponse: "Hydra card owned, ready for war",
    previousIgns: []
  };

  const sampleMemberWithPartialStats: Member = {
    id: "mem-103",
    ign: "PartialRecruit",
    discord: "partial_recruit",
    discordId: "987654321012345677",
    mainClass: "Sniper",
    buildType: "Falcon",
    joinDate: "2026-02-01",
    rank: "Member",
    status: "Active",
    mainTeamAssignment: "Sub Raid 1",
    notes: "Partial stats recorded",
    role: "DPS",
    stats: {
      hp: 120000,
      patk: 5000
      // magicDamageBonus and defensive omitted
    },
    attendanceScore: 80,
    allocationScore: 80,
    performanceScore: 80,
    previousIgns: []
  };

  const sampleMemberNoStats: Member = {
    id: "mem-102",
    ign: "NewRecruit",
    discord: "new_recruit",
    discordId: "987654321012345679",
    mainClass: "High Priest",
    buildType: "Support",
    joinDate: "2026-03-01",
    rank: "Trial",
    status: "Active",
    mainTeamAssignment: "Bench",
    notes: "Recently joined trial recruit",
    role: "Healer",
    stats: {},
    attendanceScore: 50,
    allocationScore: 50,
    performanceScore: 50,
    previousIgns: []
  };

  const sampleBenchmarks: ClassBenchmark[] = [
    {
      id: "bm-lk",
      className: "Lord Knight",
      buildType: "Pierce / Tank",
      role: "All-Rounder",
      requirements: [
        { key: "hp", label: "Max HP", min: 150000, recommended: 180000, weight: 1, priority: "Critical" }
      ]
    }
  ];

  const adminUser: AuthUser = {
    id: "admin-1",
    ign: "OfficerAdmin",
    username: "officer_admin",
    discordName: "OfficerAdmin#0001",
    role: "admin",
    discordId: "111"
  };

  const superAdminUser: AuthUser = {
    id: "super-1",
    ign: "GuildLeader",
    username: "guild_leader",
    discordName: "GuildLeader#0001",
    role: "superadmin",
    discordId: "222"
  };

  const godAdminUser: AuthUser = {
    id: "god-1",
    ign: "meowi",
    username: "meowi",
    discordName: "meowi#0001",
    role: "superadmin", // Displayed as superadmin, hidden godadmin
    discordId: "333"
  };

  const ordinaryMemberUser: AuthUser = {
    id: "member-1",
    ign: "RegularPlayer",
    username: "regular_player",
    discordName: "RegularPlayer#0001",
    role: "member",
    discordId: "444"
  };

  describe("Part 1: Attendance Dropdown Redesign", () => {
    it("renders modern dark navy dropdowns with rounded corners, appearance-none, and ChevronDown", () => {
      const html = renderToStaticMarkup(
        <AttendanceView
          guildEvents={[sampleEvent]}
          guildMembers={[sampleMemberWithStats]}
        />
      );

      // Phase dropdown
      expect(html).toContain('aria-label="Attendance Phase"');
      expect(html).toContain("appearance-none");
      expect(html).toContain("rounded-lg");
      expect(html).toContain("border-slate-700/80");
      expect(html).toContain("bg-slate-900/90");

      // Event dropdown
      expect(html).toContain('aria-label="Select Event"');
      expect(html).toContain("truncate");

      // Options
      expect(html).toContain("Before");
      expect(html).toContain("During");
      expect(html).toContain("Guild League Championship 2026 Finals");
    });
  });

  describe("Part 2: MemberDetailModal Edit Stats Button & Permissions", () => {
    it("renders 'Edit Stats' button when user is an Admin", () => {
      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberWithStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          authUser={adminUser}
        />
      );

      expect(html).toContain("Edit Stats");
    });

    it("renders 'Edit Stats' button when user is a SuperAdmin", () => {
      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberWithStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          authUser={superAdminUser}
        />
      );

      expect(html).toContain("Edit Stats");
    });

    it("renders 'Edit Stats' button when user is GodAdmin meowi", () => {
      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberWithStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          authUser={godAdminUser}
        />
      );

      expect(html).toContain("Edit Stats");
      // GodAdmin must never leak "godadmin" string in UI
      expect(html.toLowerCase()).not.toContain("godadmin");
    });

    it("does NOT render 'Edit Stats' button for ordinary guild members", () => {
      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberWithStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          authUser={ordinaryMemberUser}
        />
      );

      expect(html).not.toContain("Edit Stats");
      expect(html).not.toContain("Initialize Stats");
    });

    it("does NOT render 'Edit Stats' button when unauthenticated (null authUser)", () => {
      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberWithStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          authUser={null}
        />
      );

      expect(html).not.toContain("Edit Stats");
    });

    it("renders 'canEditStats' explicitly if passed directly", () => {
      const htmlAllowed = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberWithStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          canEditStats={true}
        />
      );
      expect(htmlAllowed).toContain("Edit Stats");

      const htmlDenied = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberWithStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          canEditStats={false}
        />
      );
      expect(htmlDenied).not.toContain("Edit Stats");
    });
  });

  describe("Part 3: Missing Stats Empty State & Legitimate Zero Values", () => {
    it("renders 'No data recorded' and 'Initialize Stats' button for admin when member has no snapshot ({})", () => {
      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberNoStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          authUser={adminUser}
        />
      );

      expect(html).toContain("No data recorded");
      expect(html).toContain("This member does not have combat statistics on file yet.");
      expect(html).toContain("Initialize Stats");
    });

    it("renders 'No data recorded' without 'Initialize Stats' for ordinary members", () => {
      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberNoStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          authUser={ordinaryMemberUser}
        />
      );

      expect(html).toContain("No data recorded");
      expect(html).not.toContain("Initialize Stats");
    });

    it("preserves legitimate recorded zero values (e.g. 0% magicDamageBonus, 0 MATK) as 0/0%", () => {
      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberWithStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          authUser={adminUser}
        />
      );

      expect(html).not.toContain("No data recorded");
      expect(html).toContain("Max HP");
      expect(html).toContain("195,400");
      // Legitimate 0 MATK
      expect(html).toContain('7,600 <span class="text-slate-500">/</span> 0</div>');
      // Legitimate 0% magicDamageBonus
      expect(html).toContain('82.5% <span class="text-slate-500">/</span> 0%</div>');
    });

    it("renders 'No data' for missing individual fields in partial snapshots", () => {
      const html = renderToStaticMarkup(
        <MemberDetailModal
          member={sampleMemberWithPartialStats}
          onClose={() => {}}
          classBenchmarks={sampleBenchmarks}
          authUser={adminUser}
        />
      );

      expect(html).not.toContain("No data recorded");
      expect(html).toContain("120,000"); // HP is recorded
      expect(html).toContain("No data"); // Omitted fields render No data
    });
  });
});
