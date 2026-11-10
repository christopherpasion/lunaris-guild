import { createHash } from "crypto";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { NextRequest } from "next/server";
import { resetRateLimitFallbackStateForTests } from "@/src/lib/rate-limit";

/**
 * Regression suite for TASK-P0-04 — Step 4A (B01-F07, B02-F09, B02-F05):
 * Verifies Next.js auth route contracts (/api/auth/otp, /api/auth/token, /api/auth/register)
 * against a deterministic stateful RPC harness modeling Migration 05's atomic OTP
 * verification, 5-attempt lockout, single-use consumption, and rollback on account
 * persistence failure.
 *
 * NOTE ON VERIFICATION BOUNDARY:
 * True PostgreSQL row-level locking (SELECT ... FOR UPDATE / EvalPlanQual) across
 * concurrent database connections requires an isolated PostgreSQL instance and
 * cannot be proven by a single-process JavaScript harness alone.
 */

interface OtpRow {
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

interface MemberRow {
  id: string;
  ign: string;
  discord_id: string;
  discord_name: string;
  main_class: string;
  rank: string;
  status: string;
  main_team_assignment: string;
}

interface WebAccountRow {
  id: string;
  username: string;
  password_hash: string | null;
  discord_id: string;
  discord_name: string;
  ign: string;
  role: "member" | "admin";
}

function sha256Hex(input: string): string {
  return createHash("sha256").update(input.trim(), "utf8").digest("hex");
}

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
  })),
}));

const mockCheckDiscordGuildMembership = vi.fn();
const mockHashPassword = vi.fn(async (pw: string) => `hashed:${pw}`);
const mockCreateSessionToken = vi.fn((user: { id: string; ign: string; role: string }) => {
  return `sess_${user.id}_${user.ign}_${user.role}`;
});

vi.mock("@/src/lib/auth", () => ({
  checkDiscordGuildMembership: (...args: unknown[]) => mockCheckDiscordGuildMembership(...args),
  hashPassword: (...args: [string]) => mockHashPassword(...args),
  createSessionToken: (...args: [{ id: string; ign: string; role: string }]) =>
    mockCreateSessionToken(...args),
  resolveEffectiveSessionVersion: (v: unknown) =>
    typeof v === "number" && Number.isInteger(v) && v >= 1 ? v : 1,
  SESSION_COOKIE_NAME: "lunaris_session",
}));

let otpStore: OtpRow[] = [];
let memberStore: MemberRow[] = [];
let webAccountStore: WebAccountRow[] = [];
let failNextRedeemDbWrite = false;

const mockRpc = vi.fn(async (fnName: string, args: Record<string, any>) => {
  const now = Date.now();

  if (fnName === "get_portal_member") {
    const discordId = args.p_discord_id ? String(args.p_discord_id).trim() : "";
    const ign = args.p_ign ? String(args.p_ign).trim().toLowerCase() : "";
    let match = discordId
      ? memberStore.find((m) => m.discord_id === discordId)
      : undefined;
    if (!match && ign) {
      match = memberStore.find((m) => m.ign.toLowerCase() === ign);
    }
    return { data: match ? [match] : [], error: null };
  }

  if (fnName === "verify_portal_otp") {
    const code = String(args.p_code || "").trim();
    const consume = args.p_consume !== undefined ? Boolean(args.p_consume) : true;
    const discordId = args.p_discord_id ? String(args.p_discord_id).trim() : "";
    const ign = args.p_ign ? String(args.p_ign).trim().toLowerCase() : "";
    const codeHash = /^\d{6}$/.test(code) ? sha256Hex(code) : null;

    if (discordId || ign) {
      const target = otpStore.find(
        (o) =>
          !o.used &&
          o.expires_at_ms > now &&
          (discordId ? o.discord_id === discordId : o.ign.toLowerCase() === ign)
      );
      if (!target) {
        return { data: [], error: null };
      }
      if (target.attempt_count >= target.max_attempts) {
        target.used = true;
        return { data: [], error: null };
      }
      if (!codeHash || target.code_hash !== codeHash) {
        target.attempt_count += 1;
        if (target.attempt_count >= target.max_attempts) {
          target.used = true;
        }
        return { data: [], error: null };
      }
      if (consume) {
        target.used = true;
      }
      return {
        data: [
          {
            id: target.id,
            discord_id: target.discord_id,
            ign: target.ign,
            expires_at: new Date(target.expires_at_ms).toISOString(),
            used: target.used,
            attempt_count: target.attempt_count,
          },
        ],
        error: null,
      };
    }

    if (!codeHash) {
      return { data: [], error: null };
    }
    const matches = otpStore.filter(
      (o) =>
        o.code_hash === codeHash &&
        !o.used &&
        o.expires_at_ms > now &&
        o.attempt_count < o.max_attempts
    );
    if (matches.length !== 1) {
      if (matches.length > 1) {
        for (const m of matches) m.used = true;
      }
      return { data: [], error: null };
    }
    const row = matches[0];
    if (consume) {
      row.used = true;
    }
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
    const token = String(args.p_token || "").trim();
    const consume = args.p_consume !== undefined ? Boolean(args.p_consume) : true;
    if (token.length < 16) {
      return { data: [], error: null };
    }
    const tokenHash = sha256Hex(token);
    const matches = otpStore.filter(
      (o) =>
        o.token_hash === tokenHash &&
        !o.used &&
        o.expires_at_ms > now &&
        o.attempt_count < o.max_attempts
    );
    if (matches.length !== 1) {
      return { data: [], error: null };
    }
    const row = matches[0];
    if (consume) {
      row.used = true;
    }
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
    const targetOtp = otpStore.find(
      (o) =>
        o.id === args.p_otp_id &&
        !o.used &&
        o.expires_at_ms > now &&
        o.attempt_count < o.max_attempts &&
        o.discord_id === String(args.p_discord_id).trim()
    );
    if (!targetOtp) {
      return {
        data: null,
        error: { code: "P0001", message: "OTP_INVALID_OR_CONSUMED" },
      };
    }

    // Simulate single-transaction rollback if web_accounts write fails!
    if (failNextRedeemDbWrite) {
      failNextRedeemDbWrite = false;
      return {
        data: null,
        error: { code: "XX000", message: "simulated_db_write_failure_sensitive_detail" },
      };
    }

    const existing = webAccountStore.find((w) => w.discord_id === args.p_discord_id);
    if (args.p_mode === "register" && existing) {
      if (!args.p_allow_passwordless_activation || existing.password_hash !== null) {
        // Rolls back OTP consumption in SQL so PIN is not burned
        return {
          data: null,
          error: { code: "P0001", message: "ACCOUNT_ALREADY_ACTIVATED" },
        };
      }
    }

    // Commit atomic OTP consumption + account upsert together
    targetOtp.used = true;

    let account = existing;
    if (account) {
      account.ign = args.p_ign;
      account.discord_name = args.p_discord_name;
      account.role = args.p_role === "admin" ? "admin" : "member";
      if (args.p_mode === "register" && args.p_password_hash) {
        account.password_hash = args.p_password_hash;
      }
    } else {
      account = {
        id: `acc-${webAccountStore.length + 1}`,
        username: String(args.p_ign).toLowerCase(),
        password_hash: args.p_mode === "register" ? args.p_password_hash : null,
        discord_id: args.p_discord_id,
        discord_name: args.p_discord_name,
        ign: args.p_ign,
        role: args.p_role === "admin" ? "admin" : "member",
      };
      webAccountStore.push(account);
    }

    return {
      data: [
        {
          account_id: account.id,
          username: account.username,
          ign: account.ign,
          discord_id: account.discord_id,
          discord_name: account.discord_name,
          role: account.role,
          session_version: 1,
        },
      ],
      error: null,
    };
  }

  if (fnName === "check_and_increment_auth_rate_limit") {
    return undefined;
  }

  throw new Error(`Unexpected RPC call: ${fnName}`);
});

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    rpc: (...args: [string, Record<string, any>]) => mockRpc(...args),
    from: (table: string) => {
      if (table !== "web_accounts") {
        throw new Error(`Unexpected direct table access: ${table}`);
      }
      return {
        select: () => ({
          eq: (_col: string, val: string) => ({
            limit: () => ({
              maybeSingle: async () => {
                const found = webAccountStore.find((w) => w.discord_id === val) ?? null;
                return { data: found, error: null };
              },
            }),
          }),
        }),
      };
    },
  },
}));

describe("Atomic OTP & Magic Token Redemption (TASK-P0-04 Step 4A — B01-F07 / B02-F09)", () => {
  const VALID_PIN = "492817";
  const VALID_TOKEN = "magic_portal_token_secret_abcdef123456";

  beforeEach(() => {
    cookieJar.clear();
    mockRpc.mockClear();
    resetRateLimitFallbackStateForTests();
    mockCheckDiscordGuildMembership.mockReset();
    mockCheckDiscordGuildMembership.mockResolvedValue({
      inGuild: true,
      isAdmin: false,
      username: "valkyrie_user",
    });
    failNextRedeemDbWrite = false;

    memberStore = [
      {
        id: "mem-1",
        ign: "Valkyrie",
        discord_id: "100200300400500600",
        discord_name: "valkyrie_user",
        main_class: "Lord Knight",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Team 1",
      },
    ];

    otpStore = [
      {
        id: "otp-uuid-1",
        discord_id: "100200300400500600",
        ign: "Valkyrie",
        code_hash: sha256Hex(VALID_PIN),
        token_hash: sha256Hex(VALID_TOKEN),
        attempt_count: 0,
        max_attempts: 5,
        expires_at_ms: Date.now() + 15 * 60 * 1000,
        used: false,
      },
    ];

    webAccountStore = [];
  });

  it("redeems a valid 6-digit PIN once on /api/auth/otp and rejects subsequent replay", async () => {
    const { POST } = await import("@/app/api/auth/otp/route");

    const req1 = new Request("http://localhost:3000/api/auth/otp", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ code: VALID_PIN }),
    });
    const res1 = await POST(req1);
    const json1 = await res1.json();

    expect(res1.status).toBe(200);
    expect(json1.success).toBe(true);
    expect(json1.user.ign).toBe("Valkyrie");
    expect(cookieJar.get("lunaris_session")?.value).toContain("Valkyrie");
    expect(otpStore[0].used).toBe(true);

    // Replay with the same PIN must fail with 401 and NOT mint a new session cookie
    cookieJar.clear();
    const req2 = new Request("http://localhost:3000/api/auth/otp", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ code: VALID_PIN }),
    });
    const res2 = await POST(req2);
    expect(res2.status).toBe(401);
    expect(cookieJar.has("lunaris_session")).toBe(false);
  });

  it("enforces 5-attempt lockout on /api/auth/register and rejects the 6th attempt even with valid PIN", async () => {
    const { POST } = await import("@/app/api/auth/register/route");

    for (let i = 1; i <= 5; i += 1) {
      const badReq = new Request("http://localhost:3000/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: "Valkyrie",
          password: "StrongPassword123!",
          confirmPassword: "StrongPassword123!",
          code: "000000",
        }),
      });
      const badRes = await POST(badReq);
      expect(badRes.status).toBe(401);
      expect(otpStore[0].attempt_count).toBe(i);
    }

    expect(otpStore[0].used).toBe(true);

    // 6th attempt with the ACTUAL valid PIN must still fail because budget was exhausted
    const sixthReq = new Request("http://localhost:3000/api/auth/register", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        ign: "Valkyrie",
        password: "StrongPassword123!",
        confirmPassword: "StrongPassword123!",
        code: VALID_PIN,
      }),
    });
    const sixthRes = await POST(sixthReq);
    expect(sixthRes.status).toBe(401);
    expect(webAccountStore).toHaveLength(0);
    expect(cookieJar.has("lunaris_session")).toBe(false);
  });

  it("rejects expired OTPs across /api/auth/otp, /api/auth/register, and /api/auth/token", async () => {
    otpStore[0].expires_at_ms = Date.now() - 1000;

    const { POST: postOtp } = await import("@/app/api/auth/otp/route");
    const { POST: postRegister } = await import("@/app/api/auth/register/route");
    const { GET: getToken } = await import("@/app/api/auth/token/route");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const otpRes = await postOtp(
        new Request("http://localhost:3000/api/auth/otp", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ code: VALID_PIN }),
        })
      );
      expect(otpRes.status).toBe(401);

      const regRes = await postRegister(
        new Request("http://localhost:3000/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            ign: "Valkyrie",
            password: "StrongPassword123!",
            code: VALID_PIN,
          }),
        })
      );
      expect(regRes.status).toBe(401);

      const tokRes = await getToken(
        new NextRequest(
          `http://localhost:3000/api/auth/token?token=${encodeURIComponent(VALID_TOKEN)}`
        )
      );
      expect(tokRes.status).toBe(307);
      expect(tokRes.headers.get("location")).toContain("expired_or_invalid_magic_link");
      expect(cookieJar.has("lunaris_session")).toBe(false);
    } finally {
      warnSpy.mockRestore();
    }
  });

  it("allows only ONE winner when concurrent /api/auth/register requests race with the same OTP", async () => {
    const { POST } = await import("@/app/api/auth/register/route");

    const makeRegisterReq = () =>
      new Request("http://localhost:3000/api/auth/register", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          ign: "Valkyrie",
          password: "StrongPassword123!",
          confirmPassword: "StrongPassword123!",
          code: VALID_PIN,
        }),
      });

    const [resA, resB] = await Promise.all([POST(makeRegisterReq()), POST(makeRegisterReq())]);
    const statuses = [resA.status, resB.status].sort((a, b) => a - b);

    expect(statuses).toEqual([200, 401]);
    expect(webAccountStore).toHaveLength(1);
    expect(otpStore[0].used).toBe(true);
  });

  it("allows only ONE winner when concurrent /api/auth/otp and /api/auth/token race on the same OTP row", async () => {
    const { POST: postOtp } = await import("@/app/api/auth/otp/route");
    const { POST: postToken } = await import("@/app/api/auth/token/route");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const otpReq = new Request("http://localhost:3000/api/auth/otp", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ code: VALID_PIN }),
      });
      const tokReq = new NextRequest(
        "http://localhost:3000/api/auth/token",
        {
          method: "POST",
          headers: { "content-type": "application/x-www-form-urlencoded" },
          body: `token=${encodeURIComponent(VALID_TOKEN)}`,
        }
      );

      const [otpRes, tokRes] = await Promise.all([postOtp(otpReq), postToken(tokReq)]);
      const otpWon = otpRes.status === 200;
      const tokWon = tokRes.status === 303 && !tokRes.headers.get("location")?.includes("error=");

      expect(Number(otpWon) + Number(tokWon)).toBe(1);
      expect(otpStore[0].used).toBe(true);
    } finally {
      warnSpy.mockRestore();
    }
  });

  it("aborts session creation, hides internal DB details, and preserves OTP when account persistence fails (B01-F07)", async () => {
    const { POST: postRegister } = await import("@/app/api/auth/register/route");
    const { POST: postOtp } = await import("@/app/api/auth/otp/route");
    const { POST: postToken } = await import("@/app/api/auth/token/route");
    const errSpy = vi.spyOn(console, "error").mockImplementation(() => {});

    try {
      // 1. Register failure rolls back OTP consumption and leaks zero raw DB message
      failNextRedeemDbWrite = true;
      const regRes = await postRegister(
        new Request("http://localhost:3000/api/auth/register", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            ign: "Valkyrie",
            password: "StrongPassword123!",
            code: VALID_PIN,
          }),
        })
      );
      const regJson = await regRes.json();
      expect(regRes.status).toBe(500);
      expect(regJson.error).not.toContain("simulated_db_write_failure_sensitive_detail");
      expect(cookieJar.has("lunaris_session")).toBe(false);
      expect(otpStore[0].used).toBe(false);

      // 2. OTP login failure also rolls back OTP consumption and issues no session cookie
      failNextRedeemDbWrite = true;
      const otpRes = await postOtp(
        new Request("http://localhost:3000/api/auth/otp", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ code: VALID_PIN }),
        })
      );
      expect(otpRes.status).toBe(500);
      expect(cookieJar.has("lunaris_session")).toBe(false);
      expect(otpStore[0].used).toBe(false);

      // 3. Magic-token failure redirects to account_creation_failed without session cookie
      failNextRedeemDbWrite = true;
      const tokRes = await postToken(
        new NextRequest(
          "http://localhost:3000/api/auth/token",
          {
            method: "POST",
            headers: { "content-type": "application/x-www-form-urlencoded" },
            body: `token=${encodeURIComponent(VALID_TOKEN)}`,
          }
        )
      );
      expect(tokRes.status).toBe(307);
      expect(tokRes.headers.get("location")).toContain("account_creation_failed");
      expect(tokRes.cookies.get("lunaris_session")).toBeUndefined();
      expect(otpStore[0].used).toBe(false);
    } finally {
      errSpy.mockRestore();
    }
  });

  it("does not burn OTP during pre-validation if member status is Inactive on /api/auth/otp", async () => {
    memberStore[0].status = "Inactive";
    const { POST } = await import("@/app/api/auth/otp/route");

    const res = await POST(
      new Request("http://localhost:3000/api/auth/otp", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ code: VALID_PIN }),
      })
    );
    expect(res.status).toBe(403);
    expect(otpStore[0].used).toBe(false);
    expect(cookieJar.has("lunaris_session")).toBe(false);
  });
});
