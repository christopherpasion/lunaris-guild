import { describe, it, expect, vi, beforeEach } from "vitest";

const { mockSupabase } = vi.hoisted(() => ({
  mockSupabase: {
    from: vi.fn(),
  },
}));

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: vi.fn(),
  buildSessionFailureResponse: vi.fn((validated: any) => {
    return new Response(JSON.stringify({ success: false, error: validated.error || "Unauthorized" }), {
      status: validated.status || 401,
      headers: { "Content-Type": "application/json" },
    });
  }),
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase,
}));

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn().mockResolvedValue(undefined),
}));

vi.mock("@/src/lib/origin-validation", () => ({
  validateRequestOrigin: vi.fn(),
}));

import { GET, POST, DELETE } from "@/app/api/admin/pilots/route";
import { validateServerSession } from "@/src/lib/auth";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

describe("/api/admin/pilots RBAC & Origin Security", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(validateRequestOrigin).mockReturnValue({ ok: true });
  });

  it("rejects unauthenticated GET requests with 401", async () => {
    vi.mocked(validateServerSession).mockResolvedValue({
      ok: false,
      status: 401,
      error: "Unauthorized",
    } as any);

    const res = await GET(new Request("https://www.lunaris-guild.online/api/admin/pilots"));
    expect(res.status).toBe(401);
  });

  it("rejects POST requests with invalid origin (403)", async () => {
    vi.mocked(validateRequestOrigin).mockReturnValue({
      ok: false,
      response: new Response(JSON.stringify({ success: false, error: "Forbidden origin" }), {
        status: 403,
        headers: { "Content-Type": "application/json" },
      }) as any,
    });

    const res = await POST(
      new Request("https://www.lunaris-guild.online/api/admin/pilots", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memberId: "m-1", pilotDiscordId: "775714116413030411" }),
      })
    );
    expect(res.status).toBe(403);
  });

  it("rejects invalid pilotDiscordId snowflake on POST (400)", async () => {
    vi.mocked(validateServerSession).mockResolvedValue({
      ok: true,
      user: { id: "u-1", role: "admin", guildId: "g-1", discordId: "123456" },
      member: { guild_id: "g-1" },
    } as any);

    const res = await POST(
      new Request("https://www.lunaris-guild.online/api/admin/pilots", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memberId: "m-1", pilotDiscordId: "not-a-snowflake" }),
      })
    );
    expect(res.status).toBe(400);
  });

  it("rejects DELETE without pilot link id (400)", async () => {
    vi.mocked(validateServerSession).mockResolvedValue({
      ok: true,
      user: { id: "u-1", role: "admin", guildId: "g-1", discordId: "123456" },
      member: { guild_id: "g-1" },
    } as any);

    const res = await DELETE(
      new Request("https://www.lunaris-guild.online/api/admin/pilots", {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      })
    );
    expect(res.status).toBe(400);
  });
});
