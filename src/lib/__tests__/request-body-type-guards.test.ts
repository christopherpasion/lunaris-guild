import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

const cookieJar = new Map<string, { value: string; options?: Record<string, unknown> }>();

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    get: (name: string) => {
      const entry = cookieJar.get(name);
      return entry ? { name, value: entry.value } : undefined;
    },
    set: (name: string, value: string, options?: Record<string, unknown>) => {
      cookieJar.set(name, { value, options });
    },
    delete: (name: string) => {
      cookieJar.delete(name);
    }
  }))
}));

const mockRpc = vi.fn();
const mockFrom = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    rpc: (...args: unknown[]) => mockRpc(...args),
    from: (...args: unknown[]) => mockFrom(...args)
  }
}));

import {
  SESSION_COOKIE_NAME,
  createSessionToken,
  hashPassword,
  resetSessionRevocationStateForTests,
  verifyPassword
} from "@/src/lib/auth";
import { resetRateLimitFallbackStateForTests } from "@/src/lib/rate-limit";

describe("Request Body Type Guarding Across API Routes (TASK-P1-01 Step 1.1C — B01-F10)", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  const OFFICER_DISCORD_ID = "111222333444555666";
  const MEMBER_DISCORD_ID = "777888999000111222";

  function issueOfficerCookie() {
    const token = createSessionToken({
      id: "acc-officer-1",
      username: "high_officer",
      ign: "HighOfficer",
      discordId: OFFICER_DISCORD_ID,
      discordName: "officer_ro",
      role: "admin",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: token });
  }

  function issueMemberCookie() {
    const token = createSessionToken({
      id: "acc-member-1",
      username: "member_knight",
      ign: "MemberKnight",
      discordId: MEMBER_DISCORD_ID,
      discordName: "knight_ro",
      role: "member",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: token });
  }

  beforeEach(() => {
    vi.restoreAllMocks();
    cookieJar.clear();
    mockRpc.mockReset();
    mockFrom.mockReset();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);

    resetSessionRevocationStateForTests();
    resetRateLimitFallbackStateForTests();

    process.env = {
      ...ORIGINAL_ENV,
      NODE_ENV: "test",
      SESSION_SECRET_KEY: "f".repeat(64),
      DISCORD_BOT_TOKEN: "synthetic_bot_token",
      GUILD_ID: "1313387745241989181"
    };

    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes(`/members/${OFFICER_DISCORD_ID}`)) {
        return new Response(
          JSON.stringify({
            user: { id: OFFICER_DISCORD_ID, username: "officer_ro" },
            roles: ["1313389172643463209", "1526892371487227924"]
          }),
          { status: 200, headers: { "content-type": "application/json" } }
        );
      }
      if (url.includes(`/members/${MEMBER_DISCORD_ID}`)) {
        return new Response(
          JSON.stringify({
            user: { id: MEMBER_DISCORD_ID, username: "knight_ro" },
            roles: ["1526892371487227924"]
          }),
          { status: 200, headers: { "content-type": "application/json" } }
        );
      }
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    mockFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            eq: (_col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data:
                    val === "acc-officer-1" || val === OFFICER_DISCORD_ID
                      ? {
                          id: "acc-officer-1",
                          username: "high_officer",
                          ign: "HighOfficer",
                          discord_id: OFFICER_DISCORD_ID,
                          discord_name: "officer_ro",
                          role: "admin",
                          session_version: 1,
                          revoked_jtis: []
                        }
                      : {
                          id: "acc-member-1",
                          username: "member_knight",
                          ign: "MemberKnight",
                          discord_id: MEMBER_DISCORD_ID,
                          discord_name: "knight_ro",
                          role: "member",
                          session_version: 1,
                          revoked_jtis: []
                        },
                  error: null
                })
              })
            })
          })
        };
      }
      if (table === "members") {
        return {
          select: () => ({
            eq: (_col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data:
                    val === OFFICER_DISCORD_ID
                      ? {
                          id: "mem-officer-1",
                          ign: "HighOfficer",
                          discord_id: OFFICER_DISCORD_ID,
                          rank: "Leader",
                          status: "Active"
                        }
                      : {
                          id: "mem-member-1",
                          ign: "MemberKnight",
                          discord_id: MEMBER_DISCORD_ID,
                          rank: "Member",
                          status: "Active"
                        },
                  error: null
                })
              })
            })
          })
        };
      }
      return {
        select: () => ({
          order: () => ({
            limit: async () => ({ data: [{ generated_meta: { raid_leaders: { r1: "HighOfficer" } } }], error: null })
          })
        })
      };
    });
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
    vi.unstubAllGlobals();
  });

  it("1. guards hashPassword and verifyPassword in src/lib/auth.ts against non-string and oversized inputs", async () => {
    await expect(hashPassword("" as unknown as string)).rejects.toThrow(TypeError);
    await expect(hashPassword(12345678 as unknown as string)).rejects.toThrow(TypeError);
    await expect(hashPassword(["a", "b", "c", "d", "e", "f"] as unknown as string)).rejects.toThrow(TypeError);
    await expect(hashPassword("a".repeat(129))).rejects.toThrow(TypeError);

    const validHash = await hashPassword("ValidPass123!");
    expect(await verifyPassword("ValidPass123!", validHash)).toBe(true);
    expect(await verifyPassword(12345678 as unknown as string, validHash)).toBe(false);
    expect(await verifyPassword(["a", "b"] as unknown as string, validHash)).toBe(false);
    expect(await verifyPassword("a".repeat(129), validHash)).toBe(false);
  });

  it("2. rejects malformed JSON, empty bodies, JSON null, arrays, non-string fields, nondigit PINs, and oversized inputs on /api/auth/register, /api/auth/login, and /api/auth/otp with 400 before any RPC/DB call", async () => {
    const { POST: postRegister } = await import("@/app/api/auth/register/route");
    const { POST: postLogin } = await import("@/app/api/auth/login/route");
    const { POST: postOtp } = await import("@/app/api/auth/otp/route");

    const invalidRawPayloads = ["", "{bad json", "null", "[]", '"string"', "42"];

    for (const raw of invalidRawPayloads) {
      const regRes = await postRegister(
        new Request("https://portal.lunaris-guild.test/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: raw
        })
      );
      expect(regRes.status).toBe(400);

      const loginRes = await postLogin(
        new Request("https://portal.lunaris-guild.test/api/auth/login", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: raw
        })
      );
      expect(loginRes.status).toBe(400);

      const otpRes = await postOtp(
        new Request("https://portal.lunaris-guild.test/api/auth/otp", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: raw
        })
      );
      expect(otpRes.status).toBe(400);
    }

    // B01-F10 specific cases on /api/auth/register: array password, numeric password, nondigit 6-char PIN, oversized password/IGN
    const badRegisterBodies = [
      { ign: "Astraea", password: ["a", "b", "c", "d", "e", "f", "g", "h"], code: "123456" },
      { ign: "Astraea", password: 12345678, code: "123456" },
      { ign: "Astraea", password: "ValidPassword123!", code: "12ab56" },
      { ign: "Astraea", password: "ValidPassword123!", code: 123456 },
      { ign: ["Astraea"], password: "ValidPassword123!", code: "123456" },
      { ign: "   ", password: "ValidPassword123!", code: "123456" },
      { ign: "A".repeat(65), password: "ValidPassword123!", code: "123456" },
      { ign: "Astraea", password: "P".repeat(129), code: "123456" },
      { ign: "Astraea", password: "ValidPassword123!", confirmPassword: ["ValidPassword123!"], code: "123456" }
    ];

    for (const payload of badRegisterBodies) {
      const res = await postRegister(
        new Request("https://portal.lunaris-guild.test/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(payload)
        })
      );
      expect(res.status).toBe(400);
    }

    // B01-F10 cases on /api/auth/login and /api/auth/otp
    const badLoginBodies = [
      { identifier: 12345, password: "ValidPassword123!" },
      { identifier: "Astraea", password: ["ValidPassword123!"] },
      { identifier: "Astraea", password: "P".repeat(129) },
      { identifier: "I".repeat(129), password: "ValidPassword123!" }
    ];
    for (const payload of badLoginBodies) {
      const res = await postLogin(
        new Request("https://portal.lunaris-guild.test/api/auth/login", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(payload)
        })
      );
      expect(res.status).toBe(400);
    }

    const badOtpBodies = [
      { code: "12ab56" },
      { code: 123456 },
      { code: ["123456"] },
      { code: "123456", ign: 99999 },
      { code: "123456", ign: "I".repeat(65) }
    ];
    for (const payload of badOtpBodies) {
      const res = await postOtp(
        new Request("https://portal.lunaris-guild.test/api/auth/otp", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(payload)
        })
      );
      expect(res.status).toBe(400);
    }

    // None of the invalid requests should have invoked any database RPC
    expect(mockRpc).not.toHaveBeenCalled();
  });

  it("3. enforces 400 request-body type guards across member self-service routes (password, absence, auction/cancel, auction/request, job-change, name, stats, stats/scan, telemetry)", async () => {
    issueMemberCookie();

    const { POST: postPassword } = await import("@/app/api/member/password/route");
    const { POST: postAbsence } = await import("@/app/api/member/absence/route");
    const { POST: postAuctionCancel } = await import("@/app/api/member/auction/cancel/route");
    const { POST: postAuctionRequest } = await import("@/app/api/member/auction/request/route");
    const { POST: postJobChange } = await import("@/app/api/member/job-change/route");
    const { POST: postName } = await import("@/app/api/member/name/route");
    const { POST: postStats } = await import("@/app/api/member/stats/route");
    const { POST: postStatsScan } = await import("@/app/api/member/stats/scan/route");
    const { POST: postTelemetry } = await import("@/app/api/telemetry/activity/route");

    // 1. /api/member/password
    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ newPassword: ["a", "b", "c", "d", "e", "f"] }),
      JSON.stringify({ newPassword: "ValidPassword123!", currentPassword: 12345 }),
      JSON.stringify({ newPassword: "P".repeat(129) })
    ]) {
      const res = await postPassword(
        new Request("https://portal.lunaris-guild.test/api/member/password", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    // 2. /api/member/absence (non-string reason, invalid date string, non-string status)
    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ dates: ["2026-10-29"], status: "ABSENT", reason: 12345 }),
      JSON.stringify({ dates: ["not-a-valid-date"], status: "ABSENT", reason: "Family event" }),
      JSON.stringify({ dates: [12345], status: "ABSENT", reason: "Family event" }),
      JSON.stringify({ dates: ["2026-10-29"], status: ["ABSENT"], reason: "Family event" })
    ]) {
      const res = await postAbsence(
        new Request("https://portal.lunaris-guild.test/api/member/absence", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    // 3. /api/member/auction/cancel & /api/member/auction/request
    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ requestId: 12345 }),
      JSON.stringify({ requestId: ["req-1"] }),
      JSON.stringify({ requestId: "   " })
    ]) {
      const res = await postAuctionCancel(
        new Request("https://portal.lunaris-guild.test/api/member/auction/cancel", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ category: "Card", itemName: 12345 }),
      JSON.stringify({ category: ["Card"], itemName: "Hydra Card" }),
      JSON.stringify({ category: "Card", itemName: "Hydra Card", quantity: ["2"] })
    ]) {
      const res = await postAuctionRequest(
        new Request("https://portal.lunaris-guild.test/api/member/auction/request", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    // 4. /api/member/job-change & /api/member/name
    for (const bad of [
      "null",
      JSON.stringify({ requestedClass: ["High Priest"], reason: "Need healer" }),
      JSON.stringify({ requestedClass: "High Priest", reason: 12345 })
    ]) {
      const res = await postJobChange(
        new Request("https://portal.lunaris-guild.test/api/member/job-change", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    for (const bad of ["null", "{bad", JSON.stringify({ newIgn: 12345 }), JSON.stringify({ newIgn: ["NewName"] })]) {
      const res = await postName(
        new Request("https://portal.lunaris-guild.test/api/member/name", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    // 5. /api/member/stats & /api/member/stats/scan
    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ stats: [1, 2, 3] }),
      JSON.stringify({ stats: { patk: { nested: 100 } } }),
      JSON.stringify({ stats: { patk: 100 }, hasUltimate: "yes" })
    ]) {
      const res = await postStats(
        new Request("https://portal.lunaris-guild.test/api/member/stats", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ image: 12345 }),
      JSON.stringify({ image: "data:image/png;base64,AAAA", knownClass: ["Paladin"] })
    ]) {
      const res = await postStatsScan(
        new Request("https://portal.lunaris-guild.test/api/member/stats/scan", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    // 6. /api/telemetry/activity
    for (const bad of [
      "null",
      "[]",
      JSON.stringify({ events: "not-an-array" }),
      JSON.stringify({ events: [{ action: 12345 }] }),
      JSON.stringify({ events: [{ action: "CLICK", details: "not-an-object" }] })
    ]) {
      const res = await postTelemetry(
        new Request("https://portal.lunaris-guild.test/api/telemetry/activity", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }
  });

  it("4. enforces 400 request-body type guards across officer/admin and roster/auction/attendance routes", async () => {
    issueOfficerCookie();

    const { POST: postAdminJobChange } = await import("@/app/api/admin/job-change/route");
    const { POST: postAdminDelete } = await import("@/app/api/admin/member/delete/route");
    const { POST: postAdminUpdate } = await import("@/app/api/admin/member/update/route");
    const { POST: postAttendance } = await import("@/app/api/attendance/route");
    const { POST: postAuctionAward } = await import("@/app/api/auction/award/route");
    const { POST: postAuctionPriority } = await import("@/app/api/auction/priority/route");
    const { POST: postRosterActivity } = await import("@/app/api/roster/activity/route");
    const { POST: postRosterPresence } = await import("@/app/api/roster/presence/route");
    const { POST: postRosterSave } = await import("@/app/api/roster/save/route");

    // 1. /api/admin/job-change
    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ requestId: ["req-1"], action: "approve" }),
      JSON.stringify({ requestId: "req-1", action: "approve", notes: { bad: true } })
    ]) {
      const res = await postAdminJobChange(
        new Request("https://portal.lunaris-guild.test/api/admin/job-change", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    // 2. /api/admin/member/delete & /api/admin/member/update
    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ memberId: 12345 }),
      JSON.stringify({ ign: ["MemberKnight"] })
    ]) {
      const delRes = await postAdminDelete(
        new Request("https://portal.lunaris-guild.test/api/admin/member/delete", {
          method: "POST",
          body: bad
        })
      );
      expect(delRes.status).toBe(400);

      const updRes = await postAdminUpdate(
        new Request("https://portal.lunaris-guild.test/api/admin/member/update", {
          method: "POST",
          body: bad
        })
      );
      expect(updRes.status).toBe(400);
    }

    const badUpdateFieldRes = await postAdminUpdate(
      new Request("https://portal.lunaris-guild.test/api/admin/member/update", {
        method: "POST",
        body: JSON.stringify({ ign: "MemberKnight", status: ["Active"] })
      })
    );
    expect(badUpdateFieldRes.status).toBe(400);

    // 3. /api/attendance
    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ eventId: 12345, memberIgn: "MemberKnight" }),
      JSON.stringify({ eventId: "ev-1", memberIgn: "MemberKnight", penalty: "twenty" })
    ]) {
      const res = await postAttendance(
        new Request("https://portal.lunaris-guild.test/api/attendance", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    // 4. /api/auction/award & /api/auction/priority
    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ itemName: 12345, ign: "MemberKnight" }),
      JSON.stringify({ itemName: "Hydra Card", ign: ["MemberKnight"] })
    ]) {
      const res = await postAuctionAward(
        new Request("https://portal.lunaris-guild.test/api/auction/award", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ action: "add", category: "Card", ign: 12345 }),
      JSON.stringify({ action: "set", priorities: [1, 2, 3] }),
      JSON.stringify({ action: "reorder", category: "Card", newOrder: [12345] })
    ]) {
      const res = await postAuctionPriority(
        new Request("https://portal.lunaris-guild.test/api/auction/priority", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    // 5. /api/roster/activity, /api/roster/presence, /api/roster/save
    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ actor: 123, action: "MOVE", details: "Moved member" }),
      JSON.stringify({ actor: "HighOfficer", action: "MOVE", details: ["Moved member"] })
    ]) {
      const res = await postRosterActivity(
        new Request("https://portal.lunaris-guild.test/api/roster/activity", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    for (const bad of ["null", "{bad", JSON.stringify({ avatar: 12345 })]) {
      const res = await postRosterPresence(
        new Request("https://portal.lunaris-guild.test/api/roster/presence", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }

    for (const bad of [
      "null",
      "{bad",
      JSON.stringify({ raids: ["not-an-object"] }),
      JSON.stringify({ raids: [{ id: "r1", parties: "not-an-array" }] }),
      JSON.stringify({ raids: [], startsAt: "not-a-valid-date" })
    ]) {
      const res = await postRosterSave(
        new Request("https://portal.lunaris-guild.test/api/roster/save", {
          method: "POST",
          body: bad
        })
      );
      expect(res.status).toBe(400);
    }
  });

  it("5. preserves 401/403 authorization checks on unauthenticated/non-admin requests and allows valid payloads (including empty body on /api/roster/presence)", async () => {
    const { POST: postAdminDelete } = await import("@/app/api/admin/member/delete/route");
    const { POST: postRosterPresence } = await import("@/app/api/roster/presence/route");
    const { POST: postTelemetry } = await import("@/app/api/telemetry/activity/route");

    // 1. Unauthenticated request returns 401 before body inspection
    cookieJar.clear();
    const unauthRes = await postAdminDelete(
      new Request("https://portal.lunaris-guild.test/api/admin/member/delete", {
        method: "POST",
        body: "{bad"
      })
    );
    expect(unauthRes.status).toBe(401);

    // 2. Non-admin member calling admin route returns 403 before body inspection
    issueMemberCookie();
    const forbiddenRes = await postAdminDelete(
      new Request("https://portal.lunaris-guild.test/api/admin/member/delete", {
        method: "POST",
        body: "{bad"
      })
    );
    expect(forbiddenRes.status).toBe(403);

    // 3. Valid empty telemetry events array succeeds with 200
    const validTelemetryRes = await postTelemetry(
      new Request("https://portal.lunaris-guild.test/api/telemetry/activity", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ events: [] })
      })
    );
    expect(validTelemetryRes.status).toBe(200);

    // 4. Valid empty body on /api/roster/presence for an authenticated Officer succeeds with 200
    issueOfficerCookie();
    const baseMock = mockFrom.getMockImplementation()!;
    mockFrom.mockImplementation((table: string) => {
      if (table === "officer_presence") {
        return {
          upsert: async () => ({ error: null })
        };
      }
      return baseMock(table);
    });
    const presenceRes = await postRosterPresence(
      new Request("https://portal.lunaris-guild.test/api/roster/presence", {
        method: "POST"
      })
    );
    expect(presenceRes.status).toBe(200);
  });
});
