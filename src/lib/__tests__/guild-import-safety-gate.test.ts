import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

// Hoisted mocks for supabase
const { mockSupabase } = vi.hoisted(() => {
  return {
    mockSupabase: {
      from: vi.fn(),
      rpc: vi.fn(),
    },
  };
});

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: vi.fn(),
  buildSessionFailureResponse: vi.fn((validated: any) => {
    return new Response(
      JSON.stringify({ success: false, error: validated.error || "Unauthorized" }),
      {
        status: validated.status || 401,
        headers: { "Content-Type": "application/json" },
      }
    );
  }),
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase,
  supabaseAdmin: mockSupabase,
}));

import { validateServerSession } from "@/src/lib/auth";
import { POST as confirmRoute } from "@/app/api/admin/members/import/confirm/route";
import { POST as previewRoute } from "@/app/api/admin/members/import/preview/route";

describe("Guild Import Write Gate & Review-Only Mode (ENABLE_GUILD_IMPORT_APPLY)", () => {
  const originalEnv = process.env.ENABLE_GUILD_IMPORT_APPLY;

  const godAdminUser = {
    id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
    username: "meowi",
    role: "godadmin",
    discordId: "123456789",
    discordName: "meowi",
    canManageAdmins: true,
  };

  const superAdminUser = {
    id: "uuid-superadmin",
    username: "superadmin_officer",
    role: "superadmin",
    discordId: "987654321",
    discordName: "officer",
    canManageAdmins: true,
  };

  const sampleCsv = `Player,Class,Title,Gear Score
Espi,Creator,Trailblazer III,96782
`;

  beforeEach(() => {
    vi.clearAllMocks();
    delete process.env.ENABLE_GUILD_IMPORT_APPLY;
  });

  afterEach(() => {
    if (originalEnv !== undefined) {
      process.env.ENABLE_GUILD_IMPORT_APPLY = originalEnv;
    } else {
      delete process.env.ENABLE_GUILD_IMPORT_APPLY;
    }
  });

  it("1. rejects unauthenticated requests on confirm with 401", async () => {
    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: false,
      status: 401,
      error: "Authentication required",
    } as any);

    const req = new Request("https://lunaris-olive.vercel.app/api/admin/members/import/confirm", {
      method: "POST",
      body: JSON.stringify({ fileData: Buffer.from(sampleCsv).toString("base64") }),
      headers: { "Content-Type": "application/json" },
    });

    const res = await confirmRoute(req);
    expect(res.status).toBe(401);
    const body = await res.json();
    expect(body.success).toBe(false);
  });

  it("2. rejects non-admin member on confirm with 403", async () => {
    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: {
        id: "uuid-member",
        username: "regular_member",
        role: "member",
        discordId: "111222333",
        discordName: "member",
      },
      member: { id: "m-member", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    const req = new Request("https://lunaris-olive.vercel.app/api/admin/members/import/confirm", {
      method: "POST",
      body: JSON.stringify({ fileData: Buffer.from(sampleCsv).toString("base64") }),
      headers: { "Content-Type": "application/json" },
    });

    const res = await confirmRoute(req);
    expect(res.status).toBe(403);
    const body = await res.json();
    expect(body.success).toBe(false);
    expect(body.error).toContain("requires an authenticated Admin account");
    expect(mockSupabase.rpc).not.toHaveBeenCalled();
  });

  it("3. rejects GodAdmin with 403 REVIEW_ONLY_MODE when ENABLE_GUILD_IMPORT_APPLY is false/absent", async () => {
    process.env.ENABLE_GUILD_IMPORT_APPLY = "false";

    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: godAdminUser,
      member: { id: "m-godadmin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    const req = new Request("https://lunaris-olive.vercel.app/api/admin/members/import/confirm", {
      method: "POST",
      body: JSON.stringify({ fileData: Buffer.from(sampleCsv).toString("base64") }),
      headers: { "Content-Type": "application/json" },
    });

    const res = await confirmRoute(req);
    expect(res.status).toBe(403);
    const body = await res.json();
    expect(body.success).toBe(false);
    expect(body.code).toBe("REVIEW_ONLY_MODE");
    expect(body.reviewOnly).toBe(true);
    expect(body.error).toContain("Review-Only Mode");
    expect(mockSupabase.rpc).not.toHaveBeenCalled();
  });

  it("4. forged client parameters (force, bypass, env param) cannot bypass the write gate", async () => {
    // Environment explicitly locked in Review-Only Mode
    process.env.ENABLE_GUILD_IMPORT_APPLY = "false";

    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: godAdminUser,
      member: { id: "m-godadmin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    const req = new Request(
      "https://lunaris-olive.vercel.app/api/admin/members/import/confirm?force=true&ENABLE_GUILD_IMPORT_APPLY=true&bypassGate=1",
      {
        method: "POST",
        body: JSON.stringify({
          fileData: Buffer.from(sampleCsv).toString("base64"),
          force: true,
          ENABLE_GUILD_IMPORT_APPLY: true,
          bypassGate: true,
        }),
        headers: {
          "Content-Type": "application/json",
          "X-Bypass-Gate": "true",
          "X-Enable-Guild-Import-Apply": "true",
        },
      }
    );

    const res = await confirmRoute(req);
    expect(res.status).toBe(403);
    const body = await res.json();
    expect(body.code).toBe("REVIEW_ONLY_MODE");
    expect(mockSupabase.rpc).not.toHaveBeenCalled();
  });

  it("5. preview route succeeds and returns reviewOnly=true when gate is disabled", async () => {
    process.env.ENABLE_GUILD_IMPORT_APPLY = "false";

    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: superAdminUser,
      member: { id: "m-superadmin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    // Mock members query
    mockSupabase.from.mockImplementation((table: string) => {
      if (table === "members") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockResolvedValue({
            data: [
              {
                id: "m-espi",
                ign: "Espi",
                main_class: "Creator",
                role: "DPS",
                status: "Active",
                discord_id: null,
                discord_name: null,
                previous_igns: [],
              },
            ],
            error: null,
          }),
        };
      }
      if (table === "member_stats") {
        return {
          select: vi.fn().mockReturnThis(),
          or: vi.fn().mockReturnThis(),
          order: vi.fn().mockResolvedValue({
            data: [{ member_id: "m-espi", stats: { gearRating: 90000 }, source: null }],
            error: null,
          }),
        };
      }
      return { select: vi.fn().mockReturnThis() };
    });

    const req = new Request("https://lunaris-olive.vercel.app/api/admin/members/import/preview", {
      method: "POST",
      body: JSON.stringify({ fileData: Buffer.from(sampleCsv).toString("base64") }),
      headers: { "Content-Type": "application/json" },
    });

    const res = await previewRoute(req);
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.success).toBe(true);
    expect(body.reviewOnly).toBe(true);
    expect(body.isApplyEnabled).toBe(false);
    expect(body.preview).toBeDefined();
    expect(body.preview.summary.totalInExport).toBe(1);
  });

  it("6. preview route returns reviewOnly=false when ENABLE_GUILD_IMPORT_APPLY=true", async () => {
    process.env.ENABLE_GUILD_IMPORT_APPLY = "true";

    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: superAdminUser,
      member: { id: "m-superadmin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    mockSupabase.from.mockImplementation((table: string) => {
      if (table === "members") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockResolvedValue({
            data: [],
            error: null,
          }),
        };
      }
      if (table === "member_stats") {
        return {
          select: vi.fn().mockReturnThis(),
          or: vi.fn().mockReturnThis(),
          order: vi.fn().mockResolvedValue({
            data: [],
            error: null,
          }),
          insert: vi.fn().mockResolvedValue({ error: null }),
        };
      }
      return {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        insert: vi.fn().mockResolvedValue({ error: null }),
        update: vi.fn().mockReturnThis(),
      };
    });

    const req = new Request("https://lunaris-olive.vercel.app/api/admin/members/import/preview", {
      method: "POST",
      body: JSON.stringify({ fileData: Buffer.from(sampleCsv).toString("base64") }),
      headers: { "Content-Type": "application/json" },
    });

    const res = await previewRoute(req);
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.success).toBe(true);
    expect(body.reviewOnly).toBe(false);
    expect(body.isApplyEnabled).toBe(true);
  });

  it("7. confirm route allows authenticated SuperAdmin/Admin when ENABLE_GUILD_IMPORT_APPLY=true", async () => {
    process.env.ENABLE_GUILD_IMPORT_APPLY = "true";

    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: superAdminUser,
      member: { id: "m-superadmin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    mockSupabase.from.mockImplementation((table: string) => {
      if (table === "audit_logs") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockReturnThis(),
          contains: vi.fn().mockReturnThis(),
          maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null }),
          insert: vi.fn().mockResolvedValue({ error: null }),
        };
      }
      if (table === "members") {
        const queryObj: any = {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockReturnThis(),
          then: (resolve: any) =>
            resolve({
              data: [
                {
                  id: "m-espi",
                  ign: "Espi",
                  main_class: "Creator",
                  role: "DPS",
                  status: "Active",
                  discord_id: null,
                  discord_name: null,
                  previous_igns: [],
                },
              ],
              error: null,
            }),
        };
        return queryObj;
      }
      if (table === "member_stats") {
        return {
          select: vi.fn().mockReturnThis(),
          or: vi.fn().mockReturnThis(),
          order: vi.fn().mockResolvedValue({
            data: [],
            error: null,
          }),
          insert: vi.fn().mockResolvedValue({ error: null }),
        };
      }
      return {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        insert: vi.fn().mockResolvedValue({ error: null }),
        update: vi.fn().mockReturnThis(),
      };
    });

    mockSupabase.rpc.mockResolvedValueOnce({
      data: {
        success: true,
        summary: { updatedCount: 1, newCount: 0, inactiveCount: 0 },
      },
      error: null,
    });

    const req = new Request("https://lunaris-olive.vercel.app/api/admin/members/import/confirm", {
      method: "POST",
      body: JSON.stringify({ fileData: Buffer.from(sampleCsv).toString("base64") }),
      headers: { "Content-Type": "application/json" },
    });

    const res = await confirmRoute(req);
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.success).toBe(true);
    expect(mockSupabase.rpc).toHaveBeenCalledTimes(1);
  });

  it("8. confirm route executes RPC when GodAdmin calls it AND ENABLE_GUILD_IMPORT_APPLY=true", async () => {
    process.env.ENABLE_GUILD_IMPORT_APPLY = "true";

    vi.mocked(validateServerSession).mockResolvedValueOnce({
      ok: true,
      user: godAdminUser,
      member: { id: "m-godadmin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    mockSupabase.from.mockImplementation((table: string) => {
      if (table === "audit_logs") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockReturnThis(),
          contains: vi.fn().mockReturnThis(),
          maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null }),
          insert: vi.fn().mockResolvedValue({ error: null }),
        };
      }
      if (table === "members") {
        const queryObj: any = {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockReturnThis(),
          then: (resolve: any) =>
            resolve({
              data: [
                {
                  id: "m-espi",
                  ign: "Espi",
                  main_class: "Creator",
                  role: "DPS",
                  status: "Active",
                  discord_id: null,
                  discord_name: null,
                  previous_igns: [],
                },
              ],
              error: null,
            }),
        };
        return queryObj;
      }
      if (table === "member_stats") {
        return {
          select: vi.fn().mockReturnThis(),
          or: vi.fn().mockReturnThis(),
          order: vi.fn().mockResolvedValue({
            data: [],
            error: null,
          }),
          insert: vi.fn().mockResolvedValue({ error: null }),
        };
      }
      return {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        insert: vi.fn().mockResolvedValue({ error: null }),
        update: vi.fn().mockReturnThis(),
      };
    });

    mockSupabase.rpc.mockResolvedValueOnce({
      data: {
        success: true,
        summary: { updatedCount: 1, newCount: 0, inactiveCount: 0 },
      },
      error: null,
    });

    const req = new Request("https://lunaris-olive.vercel.app/api/admin/members/import/confirm", {
      method: "POST",
      body: JSON.stringify({ fileData: Buffer.from(sampleCsv).toString("base64") }),
      headers: { "Content-Type": "application/json" },
    });

    const res = await confirmRoute(req);
    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.success).toBe(true);
    expect(body.updatedCount).toBe(1);
    expect(body.newMembersCount).toBe(0);
  });
});
