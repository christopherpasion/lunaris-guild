import { describe, it, expect, vi, beforeEach } from "vitest";
import { NextRequest } from "next/server";
import crypto from "crypto";

const VALID_TOKEN = "test_valid_magic_token_32chars_long_xyz";
const VALID_TOKEN_HASH = crypto.createHash("sha256").update(VALID_TOKEN).digest("hex");

let mockOtpStore: Array<{
  id: string;
  token_hash: string;
  used: boolean;
  expires_at: string;
  discord_id: string;
  ign: string;
}> = [];

let mockRpc = vi.fn();
let mockFrom = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    rpc: (...args: any[]) => mockRpc(...args),
    from: (...args: any[]) => mockFrom(...args),
  },
}));

vi.mock("@/src/lib/auth", () => ({
  checkDiscordGuildMembership: vi.fn(async () => ({
    inGuild: true,
    status: "ok",
    roles: ["member"],
    username: "TestMember",
  })),
  createSessionToken: vi.fn(() => "mock_session_token_xyz"),
  resolveEffectiveSessionVersion: vi.fn(() => 1),
  verifySessionToken: vi.fn((token: string) => {
    if (token === "valid_active_session") {
      return {
        id: "acc-123",
        username: "testuser",
        ign: "TestUser",
        discordId: "1234567890",
        discordName: "TestUser",
        role: "member",
        sessionVersion: 1,
      };
    }
    return null;
  }),
  SESSION_COOKIE_NAME: "lunaris_session",
}));

describe("Magic Link Crawler & Prefetch Protection (TASK-MAGIC-LINK)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockOtpStore = [
      {
        id: "otp-uuid-1",
        token_hash: VALID_TOKEN_HASH,
        used: false,
        expires_at: new Date(Date.now() + 15 * 60 * 1000).toISOString(),
        discord_id: "1234567890",
        ign: "TestMember",
      },
    ];

    mockRpc.mockImplementation(async (fnName: string, args: any) => {
      if (fnName === "check_and_increment_auth_rate_limit") {
        return { data: [{ allowed: true, remaining: 9, current_count: 1, reset_at: new Date().toISOString() }], error: null };
      }
      if (fnName === "verify_portal_token") {
        const hash = crypto.createHash("sha256").update(String(args.p_token || "").trim()).digest("hex");
        const found = mockOtpStore.find((o) => o.token_hash === hash && !o.used);
        return { data: found ? [found] : [], error: null };
      }
      if (fnName === "get_portal_member") {
        return {
          data: [
            {
              id: "mem-uuid-1",
              discord_id: "1234567890",
              ign: "TestMember",
              main_class: "Sniper",
              main_team_assignment: "Team A",
              status: "Active",
              role: "member",
            },
          ],
          error: null,
        };
      }
      if (fnName === "redeem_portal_otp_for_account") {
        const found = mockOtpStore.find((o) => o.id === args.p_otp_id && !o.used);
        if (!found) {
          return { data: null, error: { message: "OTP_INVALID_OR_CONSUMED" } };
        }
        found.used = true;
        return {
          data: [
            {
              account_id: "acc-uuid-1",
              username: "testmember",
              ign: "TestMember",
              discord_id: "1234567890",
              discord_name: "TestMember",
              role: args.p_role || "member",
              session_version: 1,
            },
          ],
          error: null,
        };
      }
      return { data: [], error: null };
    });

    mockFrom.mockImplementation((table: string) => {
      if (table === "portal_otps") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn((col: string, val: any) => {
            const found = mockOtpStore.find((o) => o.token_hash === val);
            return {
              order: vi.fn().mockReturnThis(),
              limit: vi.fn().mockResolvedValue({
                data: found ? [{ id: found.id, used: found.used }] : [],
                error: null,
              }),
            };
          }),
        };
      }
      if (table === "web_accounts") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockReturnThis(),
          limit: vi.fn().mockResolvedValue({ data: [], error: null }),
          update: vi.fn().mockReturnThis(),
        };
      }
      return {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        limit: vi.fn().mockResolvedValue({ data: [], error: null }),
      };
    });
  });

  it("1. prevents Discordbot crawler from redeeming or burning one-time tokens", async () => {
    const { GET } = await import("@/app/api/auth/token/route");

    const req = new NextRequest(`http://localhost:3000/api/auth/token?token=${VALID_TOKEN}`, {
      headers: {
        "user-agent": "Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)",
      },
    });

    const res = await GET(req);

    // Must return 200 preview HTML, NOT 302/307 redirect
    expect(res.status).toBe(200);
    const body = await res.text();
    expect(body).toContain("LUNARIS Member Portal");

    // Token must remain unconsumed
    expect(mockOtpStore[0].used).toBe(false);
    expect(mockRpc).not.toHaveBeenCalledWith("redeem_portal_otp_for_account", expect.anything());
  });

  it("2. prevents browser speculative prefetching from consuming one-time tokens", async () => {
    const { GET } = await import("@/app/api/auth/token/route");

    const req = new NextRequest(`http://localhost:3000/api/auth/token?token=${VALID_TOKEN}`, {
      headers: {
        "sec-purpose": "prefetch",
      },
    });

    const res = await GET(req);
    expect(res.status).toBe(200);
    expect(mockOtpStore[0].used).toBe(false);
  });

  it("3. handles HEAD requests safely without consuming tokens", async () => {
    const { HEAD } = await import("@/app/api/auth/token/route");

    const res = await HEAD();
    expect(res.status).toBe(200);
    expect(mockOtpStore[0].used).toBe(false);
  });

  it("4. GET renders confirmation card and preserves token unconsumed without burning it", async () => {
    const { GET } = await import("@/app/api/auth/token/route");

    const req = new NextRequest(`http://localhost:3000/api/auth/token?token=${VALID_TOKEN}`, {
      headers: {
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0",
      },
    });

    const res = await GET(req);

    expect(res.status).toBe(200);
    const html = await res.text();
    expect(html).toContain("LUNARIS Guild Portal");
    expect(html).toContain('name="token"');
    expect(html).toContain("Complete 1-Click Sign-In");
    expect(mockOtpStore[0].used).toBe(false);
    expect(mockRpc).not.toHaveBeenCalledWith("redeem_portal_otp_for_account", expect.anything());
  });

  it("4b. POST form submission consumes token, sets session cookie, and redirects 303 to /", async () => {
    const { POST } = await import("@/app/api/auth/token/route");

    const req = new NextRequest("http://localhost:3000/api/auth/token", {
      method: "POST",
      headers: {
        "content-type": "application/x-www-form-urlencoded",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      },
      body: `token=${encodeURIComponent(VALID_TOKEN)}`,
    });

    const res = await POST(req);

    expect(res.status).toBe(303);
    expect(res.headers.get("location")).toBe("http://localhost:3000/");
    expect(res.cookies.get("lunaris_session")?.value).toBe("mock_session_token_xyz");
    expect(mockOtpStore[0].used).toBe(true);
  });

  it("4c. POST programmatic JSON consumes token, sets session cookie, and returns JSON", async () => {
    const { POST } = await import("@/app/api/auth/token/route");

    const req = new NextRequest("http://localhost:3000/api/auth/token", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      },
      body: JSON.stringify({ token: VALID_TOKEN }),
    });

    const res = await POST(req);

    expect(res.status).toBe(200);
    const body = await res.json();
    expect(body.success).toBe(true);
    expect(body.redirectUrl).toBe("/");
    expect(res.cookies.get("lunaris_session")?.value).toBe("mock_session_token_xyz");
    expect(mockOtpStore[0].used).toBe(true);
  });

  it("4d. Replay POST rejects with 401 already_consumed", async () => {
    const { POST } = await import("@/app/api/auth/token/route");

    mockOtpStore[0].used = true;

    const req = new NextRequest("http://localhost:3000/api/auth/token", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      },
      body: JSON.stringify({ token: VALID_TOKEN }),
    });

    const res = await POST(req);

    expect(res.status).toBe(401);
    const body = await res.json();
    expect(body.success).toBe(false);
    expect(body.error).toContain("already been used");
  });

  it("5. seamlessly redirects active logged-in user if link is clicked after consumption", async () => {
    const { GET } = await import("@/app/api/auth/token/route");

    // Mark token used (simulating previous click)
    mockOtpStore[0].used = true;

    const req = new NextRequest(`http://localhost:3000/api/auth/token?token=${VALID_TOKEN}`, {
      headers: {
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
        cookie: "lunaris_session=valid_active_session",
      },
    });

    const res = await GET(req);

    // Active session should be redirected directly without showing error banner
    expect(res.status).toBe(302);
    expect(res.headers.get("location")).toBe("http://localhost:3000/");
  });

  it("6. identifies already-consumed tokens when unauthenticated and directs to PIN fallback", async () => {
    const { GET } = await import("@/app/api/auth/token/route");

    mockOtpStore[0].used = true;

    const req = new NextRequest(`http://localhost:3000/api/auth/token?token=${VALID_TOKEN}`, {
      headers: {
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      },
    });

    const res = await GET(req);

    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toContain("error=already_consumed");
  });

  it("7. preserves SuperAdmin role across 1-click magic link logins", async () => {
    const { POST } = await import("@/app/api/auth/token/route");

    // Mock an existing SuperAdmin in web_accounts
    mockFrom.mockImplementation((table: string) => {
      if (table === "portal_otps") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn(() => ({
            order: vi.fn().mockReturnThis(),
            limit: vi.fn().mockResolvedValue({ data: [], error: null }),
          })),
        };
      }
      if (table === "web_accounts") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockReturnThis(),
          limit: vi.fn().mockResolvedValue({
            data: [{ id: "superadmin-acc", username: "aeridea", role: "superadmin" }],
            error: null,
          }),
          update: vi.fn().mockReturnThis(),
        };
      }
      return {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        limit: vi.fn().mockResolvedValue({ data: [], error: null }),
      };
    });

    const { createSessionToken } = await import("@/src/lib/auth");

    const req = new NextRequest("http://localhost:3000/api/auth/token", {
      method: "POST",
      headers: {
        "content-type": "application/x-www-form-urlencoded",
        "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      },
      body: `token=${encodeURIComponent(VALID_TOKEN)}`,
    });

    await POST(req);

    expect(createSessionToken).toHaveBeenCalledWith(
      expect.objectContaining({
        role: "superadmin",
        canManageAdmins: true,
      }),
      14
    );
  });
});
