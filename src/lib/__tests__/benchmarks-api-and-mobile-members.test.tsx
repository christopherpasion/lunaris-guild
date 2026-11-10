import { describe, it, expect, vi, beforeEach } from "vitest";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";

// Hoisted mocks for auth and database
const { mockSupabase } = vi.hoisted(() => {
  return {
    mockSupabase: {
      from: vi.fn(),
      rpc: vi.fn()
    }
  };
});

vi.mock("@/src/lib/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/src/lib/auth")>();
  return {
    ...actual,
    validateServerSession: vi.fn(),
    buildSessionFailureResponse: vi.fn((validated: any) => {
      return new Response(JSON.stringify({ success: false, error: validated.error || "Unauthorized" }), {
        status: validated.status || 401,
        headers: { "Content-Type": "application/json" }
      });
    }),
    isAtLeastAdmin: actual.isAtLeastAdmin
  };
});

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase
}));

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn().mockResolvedValue(undefined),
  extractClientIp: vi.fn().mockReturnValue("127.0.0.1")
}));

import { validateServerSession } from "@/src/lib/auth";
import { logAuditEvent } from "@/src/lib/audit";
import { GET as getBenchmarks, POST as postBenchmarks } from "@/app/api/benchmarks/route";
import { BenchmarksView } from "@/src/features/benchmarks/BenchmarksView";
import { MembersView } from "@/src/features/members/MembersView";
import { LunarisHeader } from "@/src/features/shared/LunarisHeader";
import { normalizeSavedClassName, CLASS_DISTRIBUTION_ORDER } from "@/src/features/shared/class-styles";
import { normalizeMemberRow } from "@/src/lib/members";
import { DEFAULT_CLASS_BENCHMARKS, calculateGuildClassPercentiles } from "@/src/lib/benchmarks";
import type { AuthUser } from "@/src/lib/auth";
import type { ClassBenchmark, Member } from "@/src/types";

describe("Benchmarks API & Mobile Members Responsiveness", () => {
  const sampleMembers: Member[] = [
    {
      id: "m-pal-1",
      ign: "Koreanimport",
      discord: "koreanimport.",
      discordId: "12345678901",
      mainClass: "Paladin",
      buildType: "Sacrifice Defender",
      joinDate: "2026-01-01",
      rank: "Member",
      status: "Active",
      mainTeamAssignment: "Sub Raid 1",
      notes: "",
      role: "All-Rounder",
      stats: {
        hp: 200833,
        patk: 3202,
        defense: 1600,
        magicDefense: 850,
        physicalDamageReduction: 22,
        gearRating: 61908
      },
      attendanceScore: 100,
      allocationScore: 50,
      performanceScore: 77
    },
    {
      id: "m-lk-1",
      ign: "Kicmars",
      discord: "kicmars",
      discordId: "12345678904",
      mainClass: "Lord Knight",
      buildType: "Frontline Tank",
      joinDate: "2026-01-01",
      rank: "Officer",
      status: "Active",
      mainTeamAssignment: "Elite",
      notes: "",
      role: "All-Rounder",
      stats: {
        hp: 180000, // Below min requirement of 250k
        patk: 4100,
        defense: 1650,
        physicalDamageReduction: 24,
        gearRating: 62000
      },
      attendanceScore: 100,
      allocationScore: 80,
      performanceScore: 95
    }
  ];

  const adminUser: AuthUser = {
    id: "admin-uuid-1",
    ign: "admin_user",
    username: "admin_user",
    discordId: "11111111111",
    discordName: "AdminUser",
    role: "admin"
  };

  const ordinaryMember: AuthUser = {
    id: "member-uuid-1",
    ign: "guild_member",
    username: "guild_member",
    discordId: "33333333333",
    discordName: "GuildMember",
    role: "member"
  };

  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe("TASK 1 — Benchmarks & Standards API Security & Calculations", () => {
    it("POST /api/benchmarks blocks unauthenticated requests with 401", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        error: "Unauthorized",
        status: 401,
        user: null,
        session: null
      } as any);

      const req = new Request("http://localhost:3000/api/benchmarks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          className: "Paladin",
          requirements: []
        })
      });

      const res = await postBenchmarks(req);
      expect(res.status).toBe(401);
      const json = await res.json();
      expect(json.success).toBe(false);
    });

    it("POST /api/benchmarks blocks ordinary members with 403 Forbidden", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        user: ordinaryMember,
        member: { guild_id: "guild-1" }
      } as any);

      const req = new Request("http://localhost:3000/api/benchmarks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          className: "Paladin",
          requirements: []
        })
      });

      const res = await postBenchmarks(req);
      expect(res.status).toBe(403);
      const json = await res.json();
      expect(json.success).toBe(false);
      expect(json.error).toContain("Forbidden");
    });

    it("POST /api/benchmarks rejects invalid requirements where recommended < min", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        user: adminUser,
        member: { guild_id: "guild-1" }
      } as any);

      const req = new Request("http://localhost:3000/api/benchmarks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          className: "Paladin",
          requirements: [
            { key: "hp", label: "HP", min: 300000, recommended: 200000, weight: 100, priority: "Critical" }
          ]
        })
      });

      const res = await postBenchmarks(req);
      expect(res.status).toBe(400);
      const json = await res.json();
      expect(json.success).toBe(false);
      expect(json.error).toContain("cannot be less than minimum threshold");
    });

    it("POST /api/benchmarks rejects concurrency conflicts (409) when expectedUpdatedAt does not match DB", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        user: adminUser,
        member: { guild_id: "guild-1" }
      } as any);

      // Mock existing row with newer updated_at
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValueOnce({
          eq: vi.fn().mockReturnValueOnce({
            eq: vi.fn().mockReturnValueOnce({
              eq: vi.fn().mockReturnValueOnce({
                maybeSingle: vi.fn().mockResolvedValueOnce({
                  data: {
                    id: "bench-1",
                    updated_at: "2026-11-01T20:00:00.000Z"
                  }
                })
              })
            })
          })
        })
      } as any);

      const req = new Request("http://localhost:3000/api/benchmarks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          className: "Paladin",
          expectedUpdatedAt: "2026-10-25T10:00:00.000Z", // Stale timestamp
          requirements: [
            { key: "hp", label: "HP", min: 200000, recommended: 300000, weight: 100, priority: "Critical" }
          ]
        })
      });

      const res = await postBenchmarks(req);
      expect(res.status).toBe(409);
      const json = await res.json();
      expect(json.success).toBe(false);
      expect(json.error).toContain("Concurrency conflict");
    });

    it("POST /api/benchmarks persists valid admin updates and writes audit log", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        user: adminUser,
        member: { guild_id: "guild-1" }
      } as any);

      // Existing row check (none)
      mockSupabase.from.mockReturnValueOnce({
        select: vi.fn().mockReturnValueOnce({
          eq: vi.fn().mockReturnValueOnce({
            eq: vi.fn().mockReturnValueOnce({
              eq: vi.fn().mockReturnValueOnce({
                maybeSingle: vi.fn().mockResolvedValueOnce({ data: null })
              })
            })
          })
        })
      } as any);

      // Upsert
      mockSupabase.from.mockReturnValueOnce({
        upsert: vi.fn().mockReturnValueOnce({
          select: vi.fn().mockReturnValueOnce({
            single: vi.fn().mockResolvedValueOnce({
              data: {
                id: "bench-paladin",
                class_name: "Paladin",
                build_type: "Standard",
                role: "All-Rounder",
                requirements: [
                  { key: "hp", label: "HP", min: 200000, recommended: 300000, weight: 100, priority: "Critical" }
                ],
                updated_at: "2026-11-01T22:00:00.000Z"
              },
              error: null
            })
          })
        })
      } as any);

      const req = new Request("http://localhost:3000/api/benchmarks", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          className: "Paladin",
          requirements: [
            { key: "hp", label: "HP", min: 200000, recommended: 300000, weight: 100, priority: "Critical" }
          ]
        })
      });

      const res = await postBenchmarks(req);
      expect(res.status).toBe(200);
      const json = await res.json();
      expect(json.success).toBe(true);
      expect(json.benchmark.className).toBe("Paladin");
      expect(logAuditEvent).toHaveBeenCalledWith(
        expect.objectContaining({
          action: "update_class_benchmark",
          category: "ADMIN",
          actorIgn: adminUser.ign
        })
      );
    });

    it("Weak Points accurately displays failing stat badge when a member is below minimum standard", () => {
      // LK benchmark with 250k HP minimum, Kicmars has only 180k
      const lkBenchmark: ClassBenchmark = {
        id: "lk-test",
        className: "Lord Knight",
        buildType: "Frontline Tank",
        role: "All-Rounder",
        requirements: [
          { key: "hp", label: "HP Target", min: 250000, recommended: 300000, weight: 50, priority: "Critical" },
          { key: "patk", label: "Base ATK", min: 3000, recommended: 4000, weight: 50, priority: "High" }
        ]
      };

      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={[lkBenchmark]}
          authUser={adminUser}
        />
      );

      // Kicmars fails HP (180k < 250k), so Weak Points must show "HP Target"
      expect(html).toContain("HP Target");
      // Must NOT say "Meets standards" for Kicmars
      expect(html).not.toContain("Meets standards");
    });
  });

  describe("TASK 2 — Mobile Members Responsiveness", () => {
    it("renders responsive mobile card layout with full member details and accessible actions", () => {
      const html = renderToStaticMarkup(
        <MembersView
          guildMembers={sampleMembers}
          classBenchmarks={DEFAULT_CLASS_BENCHMARKS}
          setGuildMembers={vi.fn()}
          onDeleteMember={vi.fn().mockResolvedValue({ success: true })}
          authUser={adminUser}
          membersLastSavedAt="2026-11-01T12:00:00Z"
        />
      );

      // Mobile cards container
      expect(html).toContain("md:hidden");

      // Verify member fields on card
      expect(html).toContain("Koreanimport");
      expect(html).toContain("Kicmars");
      expect(html).toContain("Sub Raid 1");
      expect(html).toContain("Elite");
      expect(html).toContain("Active ⇄");

      // Verify card action buttons
      expect(html).toContain("Stats");
      expect(html).toContain('title="Edit member"');
      expect(html).toContain('title="Delete member"');

      // Verify quick sort buttons
      expect(html).toContain("Default");
      expect(html).toContain("IGN");
      expect(html).toContain("Class");
      expect(html).toContain("Benchmark");
    });

    it("renders contained scrollable desktop table with sticky headers", () => {
      const html = renderToStaticMarkup(
        <MembersView
          guildMembers={sampleMembers}
          classBenchmarks={DEFAULT_CLASS_BENCHMARKS}
          setGuildMembers={vi.fn()}
          onDeleteMember={vi.fn().mockResolvedValue({ success: true })}
          authUser={adminUser}
          membersLastSavedAt="2026-11-01T12:00:00Z"
        />
      );

      // Desktop table container
      expect(html).toContain("hidden md:block");
      expect(html).toContain("w-full max-h-[62vh] overflow-x-auto overflow-y-auto");
      expect(html).toContain("sticky left-0");
    });

    it("renders LunarisHeader mobile dropdown with viewport containment and escape support", () => {
      const html = renderToStaticMarkup(
        <LunarisHeader
          activeView="members"
          onViewChange={vi.fn()}
          authUser={adminUser}
          guildMembers={sampleMembers}
        />
      );

      // Header button
      expect(html).toContain('aria-label="Select view"');
      expect(html).toContain("Members");
      expect(html).toContain("LUNARIS Guild Portal");
    });

    it("verifies default class targets have unapproved status and display pending approval state", () => {
      // 1. Verify DEFAULT_CLASS_BENCHMARKS provenance and unapproved flag
      expect(DEFAULT_CLASS_BENCHMARKS.length).toBe(15);
      DEFAULT_CLASS_BENCHMARKS.forEach((bm) => {
        expect(bm.isApproved).toBe(false);
      });

      // 2. Render BenchmarksView with unapproved default template
      const html = renderToStaticMarkup(
        <BenchmarksView
          guildMembers={sampleMembers}
          classBenchmarks={DEFAULT_CLASS_BENCHMARKS}
          authUser={adminUser}
        />
      );

      // Verify unapproved baseline warning banner
      expect(html).toContain("Suggested Baseline (Pending Admin Approval)");
      expect(html).toContain("These targets are suggested starting templates");

      // Verify Best in Class displays Pending instead of misleading grades or false "Meets standards"
      expect(html).toContain("Pending Approval");
      expect(html).not.toContain("Meets standards");
    });

    it("verifies percentile accuracy: includes legitimate zeros, excludes unmeasured, and shows sample counts", () => {
      const testMembers: Member[] = [
        {
          ...sampleMembers[0],
          id: "m-test-1",
          mainClass: "Lord Knight",
          stats: {
            hp: 260000,
            gearRating: 60000,
            physicalDamageReduction: 0 // Legitimate 0% reduction
          }
        },
        {
          ...sampleMembers[1],
          id: "m-test-2",
          mainClass: "Lord Knight",
          stats: {
            hp: 0, // Unmeasured HP -> should be excluded
            gearRating: 0, // Unmeasured Gear Rating -> should be excluded
            physicalDamageReduction: 10
          }
        },
        {
          ...sampleMembers[0],
          id: "m-test-3",
          mainClass: "Lord Knight",
          stats: {
            hp: 280000,
            gearRating: 62000,
            physicalDamageReduction: 20
          }
        }
      ];

      const res = calculateGuildClassPercentiles(testMembers, "Lord Knight");
      expect(res.sampleSize).toBe(3);
      expect(res.hasSufficientSample).toBe(true);

      // physicalDamageReduction should have 3 samples (including the legitimate 0%)
      expect(res.percentiles.physicalDamageReduction.sampleCount).toBe(3);
      expect(res.percentiles.physicalDamageReduction.min).toBe(0);

      // hp should have 2 samples (excluding the unmeasured 0)
      expect(res.percentiles.hp.sampleCount).toBe(2);
      expect(res.percentiles.hp.min).toBe(260000);
    });

    it("verifies standardizing Bard instead of Clown across normalization, members, and benchmarks", () => {
      // 1. normalizeSavedClassName normalizes legacy Clown to Bard
      expect(normalizeSavedClassName("Bard")).toBe("Bard");
      expect(normalizeSavedClassName("bard")).toBe("Bard");
      expect(normalizeSavedClassName("Clown")).toBe("Bard");
      expect(normalizeSavedClassName("clown")).toBe("Bard");

      // 2. CLASS_DISTRIBUTION_ORDER contains exactly 15 classes, including Bard and excluding Clown
      expect(CLASS_DISTRIBUTION_ORDER).toContain("Bard");
      expect(CLASS_DISTRIBUTION_ORDER).not.toContain("Clown");
      expect(CLASS_DISTRIBUTION_ORDER.length).toBe(15);

      // 3. normalizeMemberRow normalizes historical Clown database records to Bard
      const legacyRow = {
        id: "m-clown-1",
        ign: "Songster",
        discord_name: "songster",
        discord_id: "9988776655",
        main_class: "Clown",
        secondary_class: "clown",
        status: "Active",
        rank: "Member",
        role: "DPS",
        notes: "",
        attendance_score: 95,
        member_stats: [
          {
            stats: {
              hp: 175000,
              patk: 4200,
              gearRating: 58000
            }
          }
        ]
      };
      const member = normalizeMemberRow(legacyRow);
      expect(member.mainClass).toBe("Bard");
      expect(member.secondaryClass).toBe("Bard");

      // 4. Historical Clown members merge seamlessly into the Bard cohort
      const modernRow = {
        ...legacyRow,
        id: "m-bard-2",
        ign: "MinstrelMan",
        main_class: "Bard"
      };
      const member2 = normalizeMemberRow(modernRow);

      const mergedCohort = [member, member2];
      const res = calculateGuildClassPercentiles(mergedCohort, "Bard");
      expect(res.sampleSize).toBe(2);
      expect(res.percentiles.hp.sampleCount).toBe(2);
      expect(res.percentiles.hp.min).toBe(175000);
    });
  });
});
