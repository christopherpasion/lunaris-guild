import { createHash } from "crypto";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";
import { resetRateLimitFallbackStateForTests } from "@/src/lib/rate-limit";

/**
 * Cross-Route Guild & Roster Admission Control Regression Suite
 * (TASK-P0-04 Step 4B — B01-F04 + Step 4A OTP Non-Consumption Guarantees)
 *
 * Verifies identical authorization decisions across ALL 5 portal sign-in/activation routes:
 *   1. POST /api/auth/login
 *   2. POST /api/auth/register
 *   3. POST /api/auth/otp
 *   4. GET  /api/auth/token
 *   5. GET  /api/auth/discord/callback
 */

const cookieJar = new Map<string, { value: string; options: Record<string, unknown> }>();

vi.mock("next/headers", () => ({
  cookies: vi.fn(async () => ({
    set: (name: string, value: string, options: Record<string, unknown>) => {
      cookieJar.set(name, { value, options });
    },
    get: (name: string) => {
      const entry = cookieJar.get(name);
      return entry ? { name, value: entry.value } : undefined;
    },
    delete: (name: string) => {
      cookieJar.delete(name);
    },
  })),
}));

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn(async () => {}),
}));

interface SimMember {
  id: string;
  ign: unknown;
  discord_id: string;
  discord_name: string;
  main_class: string;
  rank: unknown;
  status: unknown;
  main_team_assignment: unknown;
}

interface SimOtp {
  id: string;
  discord_id: string;
  ign: string;
  code_hash: string;
  token_hash: string;
  attempt_count: number;
  max_attempts: number;
  expires_at_ms: number;
  used: boolean;
}

interface SimWebAccount {
  id: string;
  username: string;
  password_hash: string | null;
  discord_id: string;
  discord_name: string;
  ign: string;
  role: "member" | "admin";
}

function sha256Hex(s: string): string {
  return createHash("sha256").update(s.trim(), "utf8").digest("hex");
}

let currentMember: SimMember | null = null;
let otpStore: SimOtp[] = [];
let webAccounts: SimWebAccount[] = [];

const mockRpc = vi.fn(async (fnName: string, args: Record<string, any>) => {
  const now = Date.now();

  if (fnName === "get_portal_member") {
    if (!currentMember) {
      return { data: [], error: null };
    }
    return { data: [currentMember], error: null };
  }

  if (fnName === "verify_portal_otp") {
    const codeHash = sha256Hex(String(args.p_code || ""));
    const consume = args.p_consume !== undefined ? Boolean(args.p_consume) : true;
    const row = otpStore.find(
      (o) => !o.used && o.expires_at_ms > now && o.code_hash === codeHash
    );
    if (!row) return { data: [], error: null };
    if (consume) row.used = true;
    return {
      data: [
        {
          id: row.id,
          discord_id: row.discord_id,
          ign: row.ign,
          expires_at: new Date(row.expires_at_ms).toISOString(),
          used: row.used,
          attempt_count: row.attempt_count,
        },
      ],
      error: null,
    };
  }

  if (fnName === "verify_portal_token") {
    const tokenHash = sha256Hex(String(args.p_token || ""));
    const consume = args.p_consume !== undefined ? Boolean(args.p_consume) : true;
    const row = otpStore.find(
      (o) => !o.used && o.expires_at_ms > now && o.token_hash === tokenHash
    );
    if (!row) return { data: [], error: null };
    if (consume) row.used = true;
    return {
      data: [
        {
          id: row.id,
          discord_id: row.discord_id,
          ign: row.ign,
          expires_at: new Date(row.expires_at_ms).toISOString(),
          used: row.used,
          attempt_count: row.attempt_count,
        },
      ],
      error: null,
    };
  }

  if (fnName === "redeem_portal_otp_for_account") {
    const row = otpStore.find((o) => o.id === args.p_otp_id && !o.used && o.expires_at_ms > now);
    if (!row) {
      return { data: null, error: { code: "P0001", message: "OTP_INVALID_OR_CONSUMED" } };
    }
    row.used = true;
    let acc = webAccounts.find((w) => w.discord_id === args.p_discord_id);
    if (!acc) {
      acc = {
        id: `acc-${webAccounts.length + 1}`,
        username: String(args.p_ign).toLowerCase(),
        password_hash: args.p_password_hash || null,
        discord_id: args.p_discord_id,
        discord_name: args.p_discord_name,
        ign: args.p_ign,
        role: args.p_role === "admin" ? "admin" : "member",
      };
      webAccounts.push(acc);
    } else {
      acc.role = args.p_role === "admin" ? "admin" : "member";
      acc.ign = args.p_ign;
    }
    return {
      data: [
        {
          account_id: acc.id,
          username: acc.username,
          ign: acc.ign,
          discord_id: acc.discord_id,
          discord_name: acc.discord_name,
          role: acc.role,
        },
      ],
      error: null,
    };
  }

  if (fnName === "check_and_increment_auth_rate_limit") {
    return undefined;
  }

  throw new Error(`Unexpected RPC: ${fnName}`);
});

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    rpc: (...args: [string, Record<string, any>]) => mockRpc(...args),
    from: (table: string) => {
      if (table === "members") {
        return {
          select: () => ({
            eq: () => ({
              limit: () => ({
                maybeSingle: async () => ({ data: currentMember, error: null }),
              }),
            }),
            ilike: () => ({
              limit: () => ({
                maybeSingle: async () => ({ data: currentMember, error: null }),
              }),
            }),
          }),
          update: () => ({
            eq: async () => ({ error: null }),
          }),
        };
      }
      if (table === "web_accounts") {
        return {
          select: () => ({
            or: () => ({
              limit: async () => ({ data: webAccounts, error: null }),
            }),
            eq: (_col: string, val: string) => ({
              limit: () => ({
                then: (
                  onfulfilled?: (v: { data: SimWebAccount[]; error: null }) => unknown
                ) =>
                  Promise.resolve({
                    data: webAccounts.filter((w) => w.discord_id === val || w.username === val),
                    error: null,
                  }).then(onfulfilled),
                maybeSingle: async () => ({
                  data:
                    webAccounts.find((w) => w.discord_id === val || w.username === val) ?? null,
                  error: null,
                }),
              }),
            }),
          }),
          update: (patch: Partial<SimWebAccount>) => ({
            eq: async (_col: string, id: string) => {
              const target = webAccounts.find((w) => w.id === id);
              if (target) Object.assign(target, patch);
              return { error: null };
            },
          }),
          insert: (row: SimWebAccount) => ({
            select: () => ({
              single: async () => {
                const created = { ...row, id: `acc-${webAccounts.length + 1}` };
                webAccounts.push(created);
                return { data: created, error: null };
              },
            }),
          }),
        };
      }
      throw new Error(`Unexpected table: ${table}`);
    },
  },
}));

describe("Cross-Route Guild & Roster Admission Control (TASK-P0-04 Step 4B — B01-F04)", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();
  const DISCORD_ID = "555666777888999000";
  const PIN_CODE = "738291";
  const MAGIC_TOKEN = "magic_link_token_cross_route_99887766";
  const PASSWORD = "CorrectHorseBatteryStaple!";
  let passwordHash = "";

  beforeEach(async () => {
    cookieJar.clear();
    mockRpc.mockClear();
    resetRateLimitFallbackStateForTests();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);

    process.env = {
      ...ORIGINAL_ENV,
      NODE_ENV: "test",
      SESSION_SECRET_KEY: "b".repeat(64),
      DISCORD_CLIENT_ID: "1556140913510711296",
      DISCORD_CLIENT_SECRET: "synthetic_test_discord_client_secret",
      DISCORD_BOT_TOKEN: "synthetic_test_discord_bot_token",
      GUILD_ID: "1313387745241989181",
      NEXT_PUBLIC_APP_URL: "http://localhost:3000",
      DISCORD_REDIRECT_URI: "http://localhost:3000/api/auth/discord/callback",
    };

    const { hashPassword, resetConsumedOAuthNoncesForTests } = await import("@/src/lib/auth");
    resetConsumedOAuthNoncesForTests();
    if (!passwordHash) {
      passwordHash = await hashPassword(PASSWORD);
    }

    currentMember = {
      id: "mem-cross-1",
      ign: "SniperWolf",
      discord_id: DISCORD_ID,
      discord_name: "sniperwolf",
      main_class: "Sniper",
      rank: "Member",
      status: "Active",
      main_team_assignment: "Team 1",
    };

    otpStore = [
      {
        id: "otp-cross-1",
        discord_id: DISCORD_ID,
        ign: "SniperWolf",
        code_hash: sha256Hex(PIN_CODE),
        token_hash: sha256Hex(MAGIC_TOKEN),
        attempt_count: 0,
        max_attempts: 5,
        expires_at_ms: Date.now() + 15 * 60 * 1000,
        used: false,
      },
    ];

    webAccounts = [];
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
    vi.unstubAllGlobals();
  });

  function configureDiscordApi(params: {
    guildStatus: number;
    roles?: string[];
    retryAfter?: string;
    throwTimeout?: boolean;
  }) {
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "https://discord.com/api/v10/oauth2/token") {
        return new Response(JSON.stringify({ access_token: "oauth_tok_123" }), { status: 200 });
      }
      if (url === "https://discord.com/api/v10/users/@me") {
        return new Response(
          JSON.stringify({ id: DISCORD_ID, username: "sniperwolf", global_name: "SniperWolf" }),
          { status: 200 }
        );
      }
      if (url.includes(`/guilds/1313387745241989181/members/${DISCORD_ID}`)) {
        if (params.throwTimeout) {
          const err = new Error("Aborted due to timeout");
          err.name = "TimeoutError";
          throw err;
        }
        if (params.guildStatus !== 200) {
          return new Response("{}", {
            status: params.guildStatus,
            headers: params.retryAfter ? { "Retry-After": params.retryAfter } : {},
          });
        }
        return new Response(
          JSON.stringify({
            roles: params.roles ?? ["1526892371487227924"],
            user: { id: DISCORD_ID, username: "sniperwolf" },
          }),
          { status: 200 }
        );
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    });
  }

  async function invokeOAuthCallback() {
    const { createSignedOAuthState } = await import("@/src/lib/auth");
    const { GET } = await import("@/app/api/auth/discord/callback/route");
    const state = createSignedOAuthState("http://localhost:3000/api/auth/discord/callback");
    const req = new NextRequest(
      `http://localhost:3000/api/auth/discord/callback?code=oauth_code&state=${encodeURIComponent(state)}`,
      { headers: { cookie: `lunaris_oauth_state=${state}` } }
    );
    return GET(req);
  }

  it("denies confirmed non-guild members (404) consistently across OTP, magic-link, register, password login, and OAuth", async () => {
    configureDiscordApi({ guildStatus: 404 });
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const { POST: postOtp } = await import("@/app/api/auth/otp/route");
      const { GET: getToken } = await import("@/app/api/auth/token/route");
      const { POST: postRegister } = await import("@/app/api/auth/register/route");
      const { POST: postLogin } = await import("@/app/api/auth/login/route");

      // 1. OTP route (previously allowed non-guild members in B01-F04!)
      const otpRes = await postOtp(
        new Request("http://localhost:3000/api/auth/otp", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ code: PIN_CODE }),
        })
      );
      expect(otpRes.status).toBe(403);
      expect((await otpRes.json()).code).toBe("not_in_guild");
      expect(cookieJar.has("lunaris_session")).toBe(false);

      // 2. Magic-link token route (previously allowed non-guild members in B01-F04!)
      const tokRes = await getToken(
        new NextRequest(
          `http://localhost:3000/api/auth/token?token=${encodeURIComponent(MAGIC_TOKEN)}`
        )
      );
      expect(tokRes.headers.get("location")).toBe("http://localhost:3000/?error=not_in_guild");
      expect(tokRes.cookies.get("lunaris_session")).toBeUndefined();

      // 3. Register route
      const regRes = await postRegister(
        new Request("http://localhost:3000/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ ign: "SniperWolf", password: PASSWORD, code: PIN_CODE }),
        })
      );
      expect(regRes.status).toBe(403);
      expect((await regRes.json()).code).toBe("not_in_guild");
      expect(cookieJar.has("lunaris_session")).toBe(false);

      // 4. Password login route
      webAccounts = [
        {
          id: "acc-existing",
          username: "sniperwolf",
          password_hash: passwordHash,
          discord_id: DISCORD_ID,
          discord_name: "sniperwolf",
          ign: "SniperWolf",
          role: "member",
        },
      ];
      const loginRes = await postLogin(
        new Request("http://localhost:3000/api/auth/login", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ identifier: "SniperWolf", password: PASSWORD }),
        })
      );
      expect(loginRes.status).toBe(403);
      expect((await loginRes.json()).code).toBe("not_in_guild");
      expect(cookieJar.has("lunaris_session")).toBe(false);

      // 5. Discord OAuth callback
      const oauthRes = await invokeOAuthCallback();
      expect(oauthRes.headers.get("location")).toBe("http://localhost:3000/?error=not_in_guild");
      expect(oauthRes.cookies.get("lunaris_session")).toBeUndefined();
    } finally {
      warnSpy.mockRestore();
    }
  });

  it("distinguishes Inactive and Retired members and denies both across all 5 routes for non-officers", async () => {
    configureDiscordApi({ guildStatus: 200 });
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const { POST: postOtp } = await import("@/app/api/auth/otp/route");
      const { GET: getToken } = await import("@/app/api/auth/token/route");
      const { POST: postRegister } = await import("@/app/api/auth/register/route");
      const { POST: postLogin } = await import("@/app/api/auth/login/route");

      for (const [rosterStatus, expectedCode, expectedRedirect] of [
        ["Inactive", "inactive_member", "access_denied_inactive_roster_member"],
        ["Retired", "retired_member", "access_denied_retired_roster_member"],
      ] as const) {
        currentMember!.status = rosterStatus;
        webAccounts = [];

        // Register (previously lacked Inactive/Retired gate in B01-F04!)
        const regRes = await postRegister(
          new Request("http://localhost:3000/api/auth/register", {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ ign: "SniperWolf", password: PASSWORD, code: PIN_CODE }),
          })
        );
        expect(regRes.status).toBe(403);
        expect((await regRes.json()).code).toBe(expectedCode);

        // OTP
        const otpRes = await postOtp(
          new Request("http://localhost:3000/api/auth/otp", {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ code: PIN_CODE }),
          })
        );
        expect(otpRes.status).toBe(403);
        expect((await otpRes.json()).code).toBe(expectedCode);

        // Magic Token
        const tokRes = await getToken(
          new NextRequest(
            `http://localhost:3000/api/auth/token?token=${encodeURIComponent(MAGIC_TOKEN)}`
          )
        );
        expect(tokRes.headers.get("location")).toBe(
          `http://localhost:3000/?error=${expectedRedirect}`
        );

        // OAuth Callback
        const oauthRes = await invokeOAuthCallback();
        expect(oauthRes.headers.get("location")).toBe(
          `http://localhost:3000/?error=${expectedRedirect}`
        );

        // Password Login
        webAccounts = [
          {
            id: "acc-1",
            username: "sniperwolf",
            password_hash: passwordHash,
            discord_id: DISCORD_ID,
            discord_name: "sniperwolf",
            ign: "SniperWolf",
            role: "member",
          },
        ];
        const loginRes = await postLogin(
          new Request("http://localhost:3000/api/auth/login", {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ identifier: "SniperWolf", password: PASSWORD }),
          })
        );
        expect(loginRes.status).toBe(403);
        expect((await loginRes.json()).code).toBe(expectedCode);
        expect(cookieJar.has("lunaris_session")).toBe(false);
      }
    } finally {
      warnSpy.mockRestore();
    }
  });

  it("permits verified live Discord Officers on Retired/Inactive roster rows while blocking unauthorized officer claims", async () => {
    const { POST: postLogin } = await import("@/app/api/auth/login/route");
    const { POST: postOtp } = await import("@/app/api/auth/otp/route");
    const { verifySessionToken } = await import("@/src/lib/auth");

    // A. Unauthorized officer claims:
    //    - Retired member with stale rank='Officer' on roster AND stale web_accounts.role='admin'
    //    - Plus client-submitted body { role: 'admin', isAdmin: true }
    //    - WITHOUT live Discord Officer role -> MUST BE DENIED (403)!
    configureDiscordApi({ guildStatus: 200, roles: ["1526892371487227924"] });
    currentMember!.status = "Retired";
    currentMember!.rank = "Officer";
    webAccounts = [
      {
        id: "acc-stale-admin",
        username: "sniperwolf",
        password_hash: passwordHash,
        discord_id: DISCORD_ID,
        discord_name: "sniperwolf",
        ign: "SniperWolf",
        role: "admin",
      },
    ];

    const spoofLoginRes = await postLogin(
      new Request("http://localhost:3000/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          identifier: "SniperWolf",
          password: PASSWORD,
          role: "admin",
          isAdmin: true,
          status: "Active",
        }),
      })
    );
    expect(spoofLoginRes.status).toBe(403);
    expect((await spoofLoginRes.json()).code).toBe("retired_member");
    expect(cookieJar.has("lunaris_session")).toBe(false);

    // B. Active ordinary member with substring rank 'Ex-Officer' and body { role: 'admin' } -> admitted ONLY as 'member'
    currentMember!.status = "Active";
    currentMember!.rank = "Ex-Officer";
    const ordinaryLoginRes = await postLogin(
      new Request("http://localhost:3000/api/auth/login", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          identifier: "SniperWolf",
          password: PASSWORD,
          role: "admin",
          isAdmin: true,
        }),
      })
    );
    expect(ordinaryLoginRes.status).toBe(200);
    const ordinaryBody = await ordinaryLoginRes.json();
    expect(ordinaryBody.user.role).toBe("member");
    expect(verifySessionToken(cookieJar.get("lunaris_session")!.value)?.role).toBe("member");

    // C. Valid Officer Exception: Live Discord Officer role ('1313389172643463209') on Retired row -> admitted as 'admin'
    cookieJar.clear();
    currentMember!.status = "Retired";
    configureDiscordApi({ guildStatus: 200, roles: ["1313389172643463209"] });

    const officerOtpRes = await postOtp(
      new Request("http://localhost:3000/api/auth/otp", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ code: PIN_CODE }),
      })
    );
    expect(officerOtpRes.status).toBe(200);
    const officerJson = await officerOtpRes.json();
    expect(officerJson.user.role).toBe("admin");
    expect(verifySessionToken(cookieJar.get("lunaris_session")!.value)?.role).toBe("admin");
  });

  it("treats Discord 429, 5xx, and timeouts as temporary 503 failures WITHOUT burning OTPs and allows retry on recovery", async () => {
    const { POST: postOtp } = await import("@/app/api/auth/otp/route");
    const { POST: postRegister } = await import("@/app/api/auth/register/route");
    const { GET: getToken } = await import("@/app/api/auth/token/route");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      // 1. Discord 429 Rate Limit on /api/auth/otp -> 503 with Retry-After, OTP stays unused
      configureDiscordApi({ guildStatus: 429, retryAfter: "7" });
      const res429 = await postOtp(
        new Request("http://localhost:3000/api/auth/otp", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ code: PIN_CODE }),
        })
      );
      expect(res429.status).toBe(503);
      expect(res429.headers.get("Retry-After")).toBe("7");
      expect(otpStore[0].used).toBe(false);
      expect(cookieJar.has("lunaris_session")).toBe(false);

      // 2. Discord 503 Upstream Error on /api/auth/register -> 503, OTP stays unused
      configureDiscordApi({ guildStatus: 503 });
      const res503 = await postRegister(
        new Request("http://localhost:3000/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ ign: "SniperWolf", password: PASSWORD, code: PIN_CODE }),
        })
      );
      expect(res503.status).toBe(503);
      expect(otpStore[0].used).toBe(false);
      expect(cookieJar.has("lunaris_session")).toBe(false);

      // 3. Discord Timeout on /api/auth/token -> redirects to discord_unavailable, magic link stays unused
      configureDiscordApi({ guildStatus: 200, throwTimeout: true });
      const resTimeout = await getToken(
        new NextRequest(
          `http://localhost:3000/api/auth/token?token=${encodeURIComponent(MAGIC_TOKEN)}`
        )
      );
      expect(resTimeout.headers.get("location")).toBe(
        "http://localhost:3000/?error=discord_unavailable"
      );
      expect(otpStore[0].used).toBe(false);

      // 4. Discord recovers (200 OK) -> user retries with the SAME unburned PIN and succeeds!
      configureDiscordApi({ guildStatus: 200 });
      const retrySuccess = await postRegister(
        new Request("http://localhost:3000/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ ign: "SniperWolf", password: PASSWORD, code: PIN_CODE }),
        })
      );
      expect(retrySuccess.status).toBe(200);
      expect(otpStore[0].used).toBe(true);
      expect(cookieJar.has("lunaris_session")).toBe(true);
    } finally {
      warnSpy.mockRestore();
    }
  });

  it("rejects corrupt or invalid roster data and unlisted non-officer OAuth visitors without issuing sessions", async () => {
    configureDiscordApi({ guildStatus: 200 });
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const { POST: postOtp } = await import("@/app/api/auth/otp/route");

      // 1. Unrecognized status string ('Suspended')
      currentMember!.status = "Suspended";
      const badStatusRes = await postOtp(
        new Request("http://localhost:3000/api/auth/otp", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ code: PIN_CODE }),
        })
      );
      expect(badStatusRes.status).toBe(403);
      expect((await badStatusRes.json()).code).toBe("invalid_roster_data");
      expect(cookieJar.has("lunaris_session")).toBe(false);

      // 2. Unlisted Discord server visitor (currentMember = null, non-officer) via OAuth -> denied
      currentMember = null;
      const visitorOAuthRes = await invokeOAuthCallback();
      expect(visitorOAuthRes.headers.get("location")).toBe(
        "http://localhost:3000/?error=access_denied_not_on_roster"
      );
      expect(visitorOAuthRes.cookies.get("lunaris_session")).toBeUndefined();
      expect(webAccounts).toHaveLength(0);
    } finally {
      warnSpy.mockRestore();
    }
  });
});
