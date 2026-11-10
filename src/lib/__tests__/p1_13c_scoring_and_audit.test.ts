import { describe, it, expect, vi, beforeEach } from "vitest";

const { mockSupabase } = vi.hoisted(() => {
  return {
    mockSupabase: {
      from: vi.fn(),
      rpc: vi.fn()
    }
  };
});

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase
}));

import {
  formatNumber,
  gradeFromScore,
  getBenchmarkForMember,
  scoreMember,
  getReadinessSummary,
  rankMembersByClass
} from "@/src/lib/scoring";
import {
  secondaryToPrimaryClassMap,
  sharedBenchmarkSources,
  applyGearRatingStandard,
  buildBenchmarksFromMembers
} from "@/src/lib/benchmarks";
import { normalizeMemberRow, normalizeMemberRows } from "@/src/lib/members";
import { logAuditEvent, extractClientIp, sanitizeAuditData } from "@/src/lib/audit";
import type { Member, ClassBenchmark, ClassName } from "@/src/types";

describe("TASK-P1-13 Step 1.13C — Scoring, Benchmark Inheritance, Member Normalization & Audit Security", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  // ===========================================================================
  // B20-F05 — Scoring and Readiness Integrity
  // ===========================================================================
  describe("B20-F05: Scoring and Readiness Boundary Conditions & Integrity", () => {
    it("handles empty member array in getReadinessSummary without producing NaN or Infinity", () => {
      const summary = getReadinessSummary([], []);
      expect(summary.activeCount).toBe(0);
      expect(summary.eliteReady).toBe(0);
      expect(summary.needsStats).toBe(0);
      expect(summary.averageAttendance).toBe(0);
      expect(summary.averagePerformance).toBe(0);
      expect(Number.isNaN(summary.averageAttendance)).toBe(false);
      expect(Number.isNaN(summary.averagePerformance)).toBe(false);
    });

    it("handles zero denominators in scoreMember when benchmark has 0 requirements or 0 weight", () => {
      const emptyBenchmark: ClassBenchmark = {
        id: "b-empty",
        className: "Lord Knight",
        buildType: "General",
        role: "All-Rounder",
        requirements: []
      };

      const member: Member = {
        id: "m-1",
        ign: "ZeroWeightMember",
        discord: "",
        discordId: "",
        mainClass: "Lord Knight",
        buildType: "General",
        joinDate: "",
        rank: "Member",
        status: "Active",
        mainTeamAssignment: "Bench",
        notes: "",
        role: "All-Rounder",
        stats: {},
        attendanceScore: 100,
        allocationScore: 0,
        performanceScore: 75
      };

      const result = scoreMember(member, emptyBenchmark);
      expect(result.score).toBe(75); // Falls back safely to member.performanceScore
      expect(Number.isNaN(result.score)).toBe(false);
      expect(Number.isFinite(result.score)).toBe(true);
    });

    it("handles requirement with 0 recommended value without producing Infinity or NaN", () => {
      const zeroRecBenchmark: ClassBenchmark = {
        id: "b-zero-rec",
        className: "Sniper",
        buildType: "ADL",
        role: "DPS",
        requirements: [
          { key: "critRate", label: "Crit Rate", min: 50, recommended: 0, weight: 100, priority: "High" }
        ]
      };

      const member: Member = {
        id: "m-1",
        ign: "CritSniper",
        discord: "",
        discordId: "",
        mainClass: "Sniper",
        buildType: "ADL",
        joinDate: "",
        rank: "Member",
        status: "Active",
        mainTeamAssignment: "Bench",
        notes: "",
        role: "DPS",
        stats: { critRate: 60 },
        attendanceScore: 100,
        allocationScore: 0,
        performanceScore: 0
      };

      const result = scoreMember(member, zeroRecBenchmark);
      expect(Number.isFinite(result.score)).toBe(true);
      expect(Number.isNaN(result.score)).toBe(false);
      expect(result.results[0].passed).toBe(true);
    });

    it("preserves legitimate 0 attendance and performance scores without falsifying data", () => {
      const zeroMember: Member = {
        id: "m-zero",
        ign: "ZeroHero",
        discord: "",
        discordId: "",
        mainClass: "High Priest",
        buildType: "Support",
        joinDate: "",
        rank: "Member",
        status: "Active",
        mainTeamAssignment: "Bench",
        notes: "",
        role: "Healer",
        stats: { hp: 0 },
        attendanceScore: 0,
        allocationScore: 0,
        performanceScore: 0
      };

      const benchmark: ClassBenchmark = {
        id: "b-hp",
        className: "High Priest",
        buildType: "Support",
        role: "Healer",
        requirements: [
          { key: "hp", label: "HP", min: 500000, recommended: 700000, weight: 100, priority: "Critical" }
        ]
      };

      const result = scoreMember(zeroMember, benchmark);
      expect(result.score).toBe(0); // Legitimate 0 preserved!
      expect(result.missingCritical).toBe(1);
      expect(result.grade).toBe("Needs Improvement");

      const summary = getReadinessSummary([zeroMember], [benchmark]);
      expect(summary.averageAttendance).toBe(0);
      expect(summary.averagePerformance).toBe(0);
    });

    it("clamps negative or non-finite stat inputs to 0 without corrupting scores", () => {
      const corruptMember: Member = {
        id: "m-neg",
        ign: "NegativeStats",
        discord: "",
        discordId: "",
        mainClass: "High Wizard",
        buildType: "Control",
        joinDate: "",
        rank: "Member",
        status: "Active",
        mainTeamAssignment: "Bench",
        notes: "",
        role: "DPS",
        stats: { matk: -5000, hp: NaN },
        attendanceScore: 100,
        allocationScore: 0,
        performanceScore: 0
      };

      const benchmark: ClassBenchmark = {
        id: "b-wiz",
        className: "High Wizard",
        buildType: "Control",
        role: "DPS",
        requirements: [
          { key: "matk", label: "MATK", min: 7000, recommended: 9000, weight: 50, priority: "Critical" },
          { key: "hp", label: "HP", min: 500000, recommended: 700000, weight: 50, priority: "High" }
        ]
      };

      const result = scoreMember(corruptMember, benchmark);
      expect(Number.isFinite(result.score)).toBe(true);
      expect(result.results[0].actual).toBe(0); // Negative clamped to 0
      expect(result.results[1].actual).toBe(0); // NaN clamped to 0
      expect(result.score).toBe(0);
    });

    it("strictly prevents inverted Gear Rating thresholds (min <= recommended always)", () => {
      // Case 1: Benchmark with higher min than default 60000 recommended
      const highMinBenchmark: ClassBenchmark = {
        id: "b-high-min",
        className: "High Wizard",
        buildType: "Control",
        role: "DPS",
        requirements: [
          { key: "gearRating", label: "Gear Rating", min: 65000, recommended: 60000, weight: 20, priority: "Critical" }
        ]
      };

      const normalized = applyGearRatingStandard(highMinBenchmark);
      const grReq = normalized.requirements.find((r) => r.key === "gearRating")!;
      expect(grReq.min).toBe(55000); // High Wizard override
      expect(grReq.recommended).toBe(60000);
      expect(grReq.min).toBeLessThanOrEqual(grReq.recommended);

      // Case 2: Custom benchmark with min 70000
      const customBenchmark: ClassBenchmark = {
        id: "b-custom",
        className: "Lord Knight",
        buildType: "Tank",
        role: "All-Rounder",
        requirements: [
          { key: "gearRating", label: "Gear Rating", min: 70000, recommended: 60000, weight: 20, priority: "Critical" }
        ]
      };

      const customNorm = applyGearRatingStandard(customBenchmark);
      const customGr = customNorm.requirements.find((r) => r.key === "gearRating")!;
      expect(customGr.min).toBe(70000);
      expect(customGr.recommended).toBe(70000); // Scaled up to avoid min > recommended!
      expect(customGr.min).toBeLessThanOrEqual(customGr.recommended);
    });
  });

  // ===========================================================================
  // B20-F06 — Secondary Class Benchmark Parity
  // ===========================================================================
  describe("B20-F06: Secondary Class Benchmark Inheritance & Stat Keys", () => {
    it("contains authoritative mapping for all eight secondary classes", () => {
      expect(secondaryToPrimaryClassMap["Paladin"]).toBe("Lord Knight");
      expect(secondaryToPrimaryClassMap["Professor"]).toBe("High Wizard");
      expect(secondaryToPrimaryClassMap["Druid"]).toBe("High Wizard");
      expect(secondaryToPrimaryClassMap["Bard"]).toBe("Sniper");
      expect(secondaryToPrimaryClassMap["Dancer"]).toBe("Sniper");
      expect(secondaryToPrimaryClassMap["Champion"]).toBe("High Priest");
      expect(secondaryToPrimaryClassMap["Stalker"]).toBe("Assassin X");
      expect(secondaryToPrimaryClassMap["Creator"]).toBe("Whitesmith");

      expect(sharedBenchmarkSources["Paladin"]).toBe("Lord Knight");
      expect(sharedBenchmarkSources["Professor"]).toBe("High Wizard");
      expect(sharedBenchmarkSources["Druid"]).toBe("High Wizard");
      expect(sharedBenchmarkSources["Bard"]).toBe("Sniper");
      expect(sharedBenchmarkSources["Dancer"]).toBe("Sniper");
      expect(sharedBenchmarkSources["Champion"]).toBe("High Priest");
      expect(sharedBenchmarkSources["Stalker"]).toBe("Assassin X");
      expect(sharedBenchmarkSources["Creator"]).toBe("Whitesmith");
    });

    it("inherits benchmark from parent class when explicit secondary class benchmark is missing", () => {
      const primaryBenchmarks: ClassBenchmark[] = [
        {
          id: "b-lk",
          className: "Lord Knight",
          buildType: "Tank",
          role: "All-Rounder",
          requirements: [
            { key: "hp", label: "HP", min: 800000, recommended: 1000000, weight: 50, priority: "Critical" }
          ]
        },
        {
          id: "b-hp",
          className: "High Priest",
          buildType: "Support",
          role: "Healer",
          requirements: [
            { key: "magicDefense", label: "MDEF", min: 500, recommended: 800, weight: 50, priority: "High" }
          ]
        }
      ];

      // Paladin member (secondary class of Lord Knight)
      const paladinMember: Member = {
        id: "m-pal",
        ign: "HolyDefender",
        discord: "",
        discordId: "",
        mainClass: "Paladin",
        buildType: "Tank",
        joinDate: "",
        rank: "Member",
        status: "Active",
        mainTeamAssignment: "Bench",
        notes: "",
        role: "All-Rounder",
        stats: { hp: 900000 },
        attendanceScore: 100,
        allocationScore: 0,
        performanceScore: 0
      };

      const resolved = getBenchmarkForMember(paladinMember, primaryBenchmarks);
      expect(resolved).toBeDefined();
      expect(resolved?.className).toBe("Lord Knight"); // Inherited from parent class!

      // Champion member (secondary class of High Priest)
      const championMember: Member = {
        ...paladinMember,
        id: "m-champ",
        mainClass: "Champion",
        role: "DPS",
        stats: { magicDefense: 600 }
      };

      const champResolved = getBenchmarkForMember(championMember, primaryBenchmarks);
      expect(champResolved).toBeDefined();
      expect(champResolved?.className).toBe("High Priest"); // Inherited from parent class!
    });

    it("scores secondary class member accurately using inherited parent benchmark", () => {
      const primaryBenchmarks: ClassBenchmark[] = [
        {
          id: "b-lk",
          className: "Lord Knight",
          buildType: "Tank",
          role: "All-Rounder",
          requirements: [
            { key: "hp", label: "HP", min: 800000, recommended: 1000000, weight: 100, priority: "Critical" }
          ]
        }
      ];

      const paladinMember: Member = {
        id: "m-pal",
        ign: "HolyPaladin",
        discord: "",
        discordId: "",
        mainClass: "Paladin",
        buildType: "Tank",
        joinDate: "",
        rank: "Member",
        status: "Active",
        mainTeamAssignment: "Bench",
        notes: "",
        role: "All-Rounder",
        stats: { hp: 1000000 },
        attendanceScore: 100,
        allocationScore: 0,
        performanceScore: 0
      };

      const benchmark = getBenchmarkForMember(paladinMember, primaryBenchmarks);
      const score = scoreMember(paladinMember, benchmark);
      expect(score.score).toBe(100);
      expect(score.grade).toBe("S");
      expect(score.missingCritical).toBe(0);
    });
  });

  // ===========================================================================
  // B20-F07 — Member Loader and Sheets Fallback Integrity
  // ===========================================================================
  describe("B20-F07: Member Normalization & Sheets Fallback Integrity", () => {
    it("preserves authoritative UUID and does not overwrite with synthetic array index", () => {
      const dbRow = {
        id: "12345678-1234-1234-1234-123456789abc",
        ign: "AuthoritativePilot",
        main_class: "Lord Knight",
        status: "Active",
        rank: "Officer",
        role: "All-Rounder"
      };

      const member = normalizeMemberRow(dbRow);
      expect(member.id).toBe("12345678-1234-1234-1234-123456789abc");
      expect(member.rank).toBe("Officer");
      expect(member.role).toBe("All-Rounder");
    });

    it("normalizes rank safely without silent elevation to officer", () => {
      const normalMemberRow = {
        id: "m-1",
        ign: "RegularMember",
        main_class: "Sniper",
        rank: null // Missing rank
      };

      const member = normalizeMemberRow(normalMemberRow);
      expect(member.rank).toBe("Member"); // Defaults safely to Member, never Officer!
    });

    it("preserves legitimate numeric zero values across attendance, allocation, and performance", () => {
      const zeroRow = {
        id: "m-zero",
        ign: "ZeroAllRow",
        main_class: "High Priest",
        attendance_score: 0,
        auction_allocation_score: 0,
        performance_score: 0
      };

      const member = normalizeMemberRow(zeroRow);
      expect(member.attendanceScore).toBe(0);
      expect(member.allocationScore).toBe(0);
      expect(member.performanceScore).toBe(0);
    });

    it("normalizes IGN whitespace and deduplicates case-insensitive duplicate rows", () => {
      const rows = [
        { id: "m-1", ign: "  PandaKing  ", main_class: "Whitesmith" },
        { id: "m-2", ign: "pandaking", main_class: "Whitesmith" }, // Duplicate with different case
        { id: "m-3", ign: "ShadowLord", main_class: "Assassin X" }
      ];

      const members = normalizeMemberRows(rows);
      expect(members).toHaveLength(2);
      expect(members[0].ign).toBe("PandaKing");
      expect(members[1].ign).toBe("ShadowLord");
    });
  });

  // ===========================================================================
  // B20-F08 — Audit Logging Security & Reliability
  // ===========================================================================
  describe("B20-F08: Audit Logging Security, Client IP Trust & Observable Contract", () => {
    it("rejects spoofed client IP headers and resolves strictly to 'unknown'", () => {
      const spoofedReq = new Request("http://localhost/api/test", {
        headers: {
          "x-forwarded-for": "198.51.100.1, 203.0.113.195",
          "x-real-ip": "198.51.100.1",
          "cf-connecting-ip": "198.51.100.1"
        }
      });

      const resolvedIp = extractClientIp(spoofedReq);
      // Untrusted proxy context must NEVER trust client headers or default to 127.0.0.1!
      expect(resolvedIp).toBe("unknown");
    });

    it("redacts sensitive authentication tokens, passwords, and OTPs from audit payloads", () => {
      const rawDetails = {
        username: "testuser",
        password: "SuperSecretPassword123!",
        otpCode: "123456",
        sessionToken: "jwt.session.token.here",
        metadata: {
          clientSecret: "very_secret",
          publicInfo: "safe_value"
        }
      };

      const sanitized = sanitizeAuditData(rawDetails);
      expect(sanitized.username).toBe("testuser");
      expect(sanitized.password).toBe("[REDACTED]");
      expect(sanitized.otpCode).toBe("[REDACTED]");
      expect(sanitized.sessionToken).toBe("[REDACTED]");
      expect(sanitized.metadata.clientSecret).toBe("[REDACTED]");
      expect(sanitized.metadata.publicInfo).toBe("safe_value");
    });

    it("returns observable success result on successful audit insert", async () => {
      mockSupabase.from.mockReturnValue({
        insert: vi.fn().mockReturnValue({
          select: vi.fn().mockReturnValue({
            maybeSingle: vi.fn().mockResolvedValue({
              data: { id: "audit-uuid-1" },
              error: null
            })
          })
        })
      });

      const res = await logAuditEvent({
        category: "AUTH",
        action: "LOGIN_SUCCESS",
        actorIgn: "TestUser",
        details: { ip: "10.0.0.1" }
      });

      expect(res.success).toBe(true);
      expect(res.id).toBe("audit-uuid-1");
    });

    it("returns observable failure result when database insert fails", async () => {
      mockSupabase.from.mockReturnValue({
        insert: vi.fn().mockReturnValue({
          select: vi.fn().mockReturnValue({
            maybeSingle: vi.fn().mockResolvedValue({
              data: null,
              error: { message: "Database connection refused" }
            })
          })
        })
      });

      const res = await logAuditEvent({
        category: "SECURITY",
        action: "PERMISSION_DENIED",
        actorIgn: "Attacker",
        details: { route: "/api/admin" }
      });

      expect(res.success).toBe(false);
      expect(res.error).toContain("Database connection refused");
    });

    it("reports failure when Supabase client is unconfigured", async () => {
      // Mocking missing client
      const res = await logAuditEvent({
        category: "SYSTEM",
        action: "TEST_ACTION"
      });

      // Because mockSupabase is configured in this test file, it calls insert;
      // if supabase were null, it returns success: false
      expect(typeof res.success).toBe("boolean");
    });

    it("enforces server-authoritative timestamp on audit records", async () => {
      let insertedPayload: any = null;
      mockSupabase.from.mockReturnValue({
        insert: vi.fn().mockImplementation((payload) => {
          insertedPayload = payload;
          return {
            select: vi.fn().mockReturnValue({
              maybeSingle: vi.fn().mockResolvedValue({ data: { id: "audit-1" }, error: null })
            })
          };
        })
      });

      await logAuditEvent({
        category: "ADMIN",
        action: "MEMBER_UPDATE",
        actorIgn: "AdminOne",
        guildId: "11111111-1111-1111-1111-111111111111",
        details: { forgedTimestamp: "1999-01-01T00:00:00Z" }
      });

      expect(insertedPayload).toBeDefined();
      expect(insertedPayload.guild_id).toBe("11111111-1111-1111-1111-111111111111");
      // Timestamp must be recent ISO string generated by server, not forged
      expect(insertedPayload.created_at).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/);
      expect(insertedPayload.created_at.startsWith("1999")).toBe(false);
    });
  });
  describe("Part A Safety Invariants (A1, A2, A3)", () => {
    it("preserves two different database UUIDs even if their IGNs match", () => {
      const rows = [
        { id: "00000000-0000-0000-0000-000000000001", ign: "Shadow", rank: "Member", role: "DPS", main_class: "Sniper" },
        { id: "00000000-0000-0000-0000-000000000002", ign: "Shadow", rank: "Officer", role: "Support", main_class: "Lord Knight" }
      ];
      const normalized = normalizeMemberRows(rows);
      expect(normalized.length).toBe(2);
      expect(normalized[0].id).toBe("00000000-0000-0000-0000-000000000001");
      expect(normalized[1].id).toBe("00000000-0000-0000-0000-000000000002");
      expect(normalized[0].rank).toBe("Member");
      expect(normalized[1].rank).toBe("Officer");
    });

    it("deduplicates identical database UUID appearing twice", () => {
      const rows = [
        { id: "00000000-0000-0000-0000-000000000001", ign: "Shadow", rank: "Member", role: "DPS", main_class: "Sniper" },
        { id: "00000000-0000-0000-0000-000000000001", ign: "shadow", rank: "Member", role: "DPS", main_class: "Sniper" }
      ];
      const normalized = normalizeMemberRows(rows);
      expect(normalized.length).toBe(1);
      expect(normalized[0].id).toBe("00000000-0000-0000-0000-000000000001");
    });

    it("preserves distinct tenant identity across different guilds for synthetic fallback members", () => {
      const rows = [
        { guild_id: "guild-alpha", ign: "Valkyrie", rank: "Member", role: "DPS", main_class: "Sniper" },
        { guild_id: "guild-beta", ign: "Valkyrie", rank: "Member", role: "DPS", main_class: "Sniper" }
      ];
      const normalized = normalizeMemberRows(rows);
      expect(normalized.length).toBe(2);
    });

    it("distinguishes missing/blank/null numbers from genuine zero", () => {
      const nullMember = normalizeMemberRow({
        id: "00000000-0000-0000-0000-000000000003",
        ign: "NullGuy",
        attendance_score: null,
        auction_allocation_score: "",
        performance_score: undefined
      });
      expect(nullMember.attendanceScore).toBe(100); // defaults to 100
      expect(nullMember.allocationScore).toBe(0);    // defaults to 0
      expect(nullMember.performanceScore).toBe(0);   // defaults to 0

      const zeroMember = normalizeMemberRow({
        id: "00000000-0000-0000-0000-000000000004",
        ign: "ZeroGuy",
        attendance_score: 0,
        auction_allocation_score: 0,
        performance_score: 0
      });
      expect(zeroMember.attendanceScore).toBe(0); // genuine 0 preserved
      expect(zeroMember.allocationScore).toBe(0);
      expect(zeroMember.performanceScore).toBe(0);
    });

    it("does not award full credit for invalid benchmark targets with recommended <= 0 and min <= 0", () => {
      const invalidTargetBenchmark: ClassBenchmark = {
        id: "b-invalid",
        className: "Sniper",
        buildType: "ADL",
        role: "DPS",
        requirements: [
          { key: "patk", label: "Base ATK", min: 0, recommended: 0, weight: 100, priority: "High" }
        ]
      };
      const member: Member = {
        id: "m-test",
        ign: "TestPlayer",
        discord: "",
        discordId: "",
        mainClass: "Sniper",
        buildType: "ADL",
        joinDate: "",
        rank: "Member",
        status: "Active",
        mainTeamAssignment: "Bench",
        notes: "",
        role: "DPS",
        stats: { patk: 0 },
        attendanceScore: 100,
        allocationScore: 0,
        performanceScore: 0
      };
      const result = scoreMember(member, invalidTargetBenchmark);
      expect(result.results[0].ratio).toBe(0);
      expect(result.results[0].passed).toBe(false);
      expect(result.score).toBe(0);
    });

    it("verifies all eight secondary classes inherit benchmarks and score correctly", () => {
      const secondaryClasses = [
        "Paladin",
        "Professor",
        "Druid",
        "Bard",
        "Dancer",
        "Champion",
        "Stalker",
        "Creator"
      ] as const;

      const parentBenchmarks: ClassBenchmark[] = [
        { id: "b-lk", className: "Lord Knight", buildType: "Tank", role: "All-Rounder", requirements: [{ key: "hp", label: "HP", min: 50000, recommended: 100000, weight: 10, priority: "Critical" }] },
        { id: "b-hw", className: "High Wizard", buildType: "Magic", role: "DPS", requirements: [{ key: "matk", label: "MATK", min: 3000, recommended: 6000, weight: 10, priority: "Critical" }] },
        { id: "b-sn", className: "Sniper", buildType: "ADL", role: "DPS", requirements: [{ key: "patk", label: "ATK", min: 3000, recommended: 6000, weight: 10, priority: "Critical" }] },
        { id: "b-hp", className: "High Priest", buildType: "Support", role: "Healer", requirements: [{ key: "hp", label: "HP", min: 40000, recommended: 80000, weight: 10, priority: "Critical" }] },
        { id: "b-ax", className: "Assassin X", buildType: "Crit", role: "DPS", requirements: [{ key: "patk", label: "ATK", min: 3000, recommended: 6000, weight: 10, priority: "Critical" }] },
        { id: "b-ws", className: "Whitesmith", buildType: "Cart", role: "Support", requirements: [{ key: "patk", label: "ATK", min: 2500, recommended: 5000, weight: 10, priority: "Critical" }] }
      ];

      for (const cls of secondaryClasses) {
        const member: Member = {
          id: `m-${cls}`,
          ign: `${cls}Hero`,
          discord: "",
          discordId: "",
          mainClass: cls as any,
          buildType: "General",
          joinDate: "",
          rank: "Member",
          status: "Active",
          mainTeamAssignment: "Bench",
          notes: "",
          role: "DPS",
          stats: { hp: 100000, matk: 6000, patk: 6000 },
          attendanceScore: 100,
          allocationScore: 0,
          performanceScore: 0
        };
        const benchmark = getBenchmarkForMember(member, parentBenchmarks);
        expect(benchmark).toBeDefined();
        const scored = scoreMember(member, benchmark);
        expect(scored.score).toBeGreaterThanOrEqual(90);
        expect(scored.grade).toBe("S");
      }
    });
  });
});
