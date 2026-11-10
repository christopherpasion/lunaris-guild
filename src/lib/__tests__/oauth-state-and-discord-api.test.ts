import crypto from "crypto";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";

const mockSupabaseFrom = vi.fn();
vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (...args: unknown[]) => mockSupabaseFrom(...args),
  },
}));

describe("OAuth State Binding, Redirect Validation & Discord API Classification (TASK-P0-04 Step 4B — B01-F01 / B01-F04)", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  beforeEach(async () => {
    vi.restoreAllMocks();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);

    process.env = {
      ...ORIGINAL_ENV,
      NODE_ENV: "test",
      SESSION_SECRET_KEY: "a".repeat(64),
      DISCORD_CLIENT_ID: "1556140913510711296",
      DISCORD_CLIENT_SECRET: "synthetic_test_discord_client_secret",
      DISCORD_BOT_TOKEN: "synthetic_test_discord_bot_token",
      GUILD_ID: "1313387745241989181",
      NEXT_PUBLIC_APP_URL: "https://portal.lunaris-guild.test",
      DISCORD_REDIRECT_URI: "https://portal.lunaris-guild.test/api/auth/discord/callback",
    };

    const { resetConsumedOAuthNoncesForTests } = await import("@/src/lib/auth");
    resetConsumedOAuthNoncesForTests();

    mockSupabaseFrom.mockImplementation((table: string) => {
      if (table === "members") {
        return {
          select: () => ({
            eq: () => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data: {
                    id: "mem-oauth-1",
                    ign: "Astraea",
                    discord_id: "222333444555666777",
                    discord_name: "astraea_ro",
                    main_class: "High Priest",
                    rank: "Member",
                    status: "Active",
                    main_team_assignment: "Team 2",
                  },
                  error: null,
                }),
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
            eq: () => ({
              limit: () => ({
                then: (onfulfilled?: (v: { data: never[]; error: null }) => unknown) =>
                  Promise.resolve({ data: [] as never[], error: null }).then(onfulfilled),
                maybeSingle: async () => ({ data: null, error: null }),
              }),
            }),
          }),
          insert: () => ({
            select: () => ({
              single: async () => ({
                data: { id: "acc-oauth-1", username: "astraea" },
                error: null,
              }),
            }),
          }),
          update: () => ({
            eq: async () => ({ error: null }),
          }),
        };
      }
      throw new Error(`Unexpected table: ${table}`);
    });
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
    vi.unstubAllGlobals();
  });

  function mockSuccessfulDiscordOAuthExchange(options?: {
    discordId?: string;
    guildStatus?: number;
    guildRoles?: string[];
  }) {
    const discordId = options?.discordId ?? "222333444555666777";
    const guildStatus = options?.guildStatus ?? 200;
    const guildRoles = options?.guildRoles ?? ["1526892371487227924"];

    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "https://discord.com/api/v10/oauth2/token") {
        return new Response(
          JSON.stringify({ access_token: "synthetic_oauth_access_token_xyz" }),
          { status: 200, headers: { "content-type": "application/json" } }
        );
      }
      if (url === "https://discord.com/api/v10/users/@me") {
        return new Response(
          JSON.stringify({
            id: discordId,
            username: "astraea_ro",
            global_name: "Astraea",
            avatar: "a1b2c3d4",
          }),
          { status: 200, headers: { "content-type": "application/json" } }
        );
      }
      if (url.includes(`/guilds/1313387745241989181/members/${discordId}`)) {
        if (guildStatus !== 200) {
          return new Response(JSON.stringify({ message: "Not Found / Error" }), {
            status: guildStatus,
            headers: guildStatus === 429 ? { "Retry-After": "9" } : {},
          });
        }
        return new Response(
          JSON.stringify({
            roles: guildRoles,
            user: { id: discordId, username: "astraea_ro" },
          }),
          { status: 200, headers: { "content-type": "application/json" } }
        );
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    });
  }

  it("completes a valid browser-bound OAuth flow, sets secure attributes, and clears state cookie", async () => {
    const { GET: startOAuth } = await import("@/app/api/auth/discord/route");
    const { GET: finishOAuth } = await import("@/app/api/auth/discord/callback/route");

    const initReq = new NextRequest("https://portal.lunaris-guild.test/api/auth/discord");
    const initRes = await startOAuth(initReq);

    expect(initRes.status).toBe(302);
    const authorizeUrl = new URL(initRes.headers.get("location")!);
    expect(authorizeUrl.origin).toBe("https://discord.com");
    expect(authorizeUrl.searchParams.get("redirect_uri")).toBe(
      "https://portal.lunaris-guild.test/api/auth/discord/callback"
    );

    const stateParam = authorizeUrl.searchParams.get("state")!;
    expect(stateParam).toBeTruthy();

    const stateCookie = initRes.cookies.get("lunaris_oauth_state");
    expect(stateCookie?.value).toBe(stateParam);
    expect(stateCookie?.httpOnly).toBe(true);
    expect(stateCookie?.secure).toBe(true);
    expect(stateCookie?.sameSite).toBe("lax");
    expect(stateCookie?.path).toBe("/");
    expect(stateCookie?.maxAge).toBe(900);

    mockSuccessfulDiscordOAuthExchange();

    const cbReq = new NextRequest(
      `https://portal.lunaris-guild.test/api/auth/discord/callback?code=valid_auth_code&state=${encodeURIComponent(stateParam)}`,
      {
        headers: {
          cookie: `lunaris_oauth_state=${stateCookie!.value}`,
        },
      }
    );
    const cbRes = await finishOAuth(cbReq);

    expect(cbRes.status).toBe(302);
    expect(cbRes.headers.get("location")).toBe("https://portal.lunaris-guild.test/");
    expect(cbRes.cookies.get("lunaris_session")?.value).toBeTruthy();
    expect(cbRes.cookies.get("lunaris_session")?.httpOnly).toBe(true);
    expect(cbRes.cookies.get("lunaris_oauth_state")?.maxAge).toBe(0);
    expect(cbRes.cookies.get("lunaris_oauth_state")?.value).toBe("");
  });

  it("rejects missing query state, missing browser state cookie, or both missing before calling Discord", async () => {
    const { createSignedOAuthState } = await import("@/src/lib/auth");
    const { GET: finishOAuth } = await import("@/app/api/auth/discord/callback/route");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const validState = createSignedOAuthState(
        "https://portal.lunaris-guild.test/api/auth/discord/callback"
      );

      // 1. Both missing
      const resBothMissing = await finishOAuth(
        new NextRequest("https://portal.lunaris-guild.test/api/auth/discord/callback?code=abc")
      );
      expect(resBothMissing.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=state_mismatch"
      );
      expect(resBothMissing.cookies.get("lunaris_oauth_state")?.maxAge).toBe(0);

      // 2. Signed query state present, browser cookie missing (cross-session Login-CSRF attempt)
      const resNoCookie = await finishOAuth(
        new NextRequest(
          `https://portal.lunaris-guild.test/api/auth/discord/callback?code=abc&state=${encodeURIComponent(validState)}`
        )
      );
      expect(resNoCookie.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=state_mismatch"
      );

      // 3. Browser cookie present, query state missing
      const resNoQuery = await finishOAuth(
        new NextRequest("https://portal.lunaris-guild.test/api/auth/discord/callback?code=abc", {
          headers: { cookie: `lunaris_oauth_state=${validState}` },
        })
      );
      expect(resNoQuery.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=state_mismatch"
      );

      expect(fetchMock).not.toHaveBeenCalled();
    } finally {
      warnSpy.mockRestore();
    }
  });

  it("rejects tampered state, expired state, and mismatched browser cookie before calling Discord", async () => {
    const { createSignedOAuthState } = await import("@/src/lib/auth");
    const { GET: finishOAuth } = await import("@/app/api/auth/discord/callback/route");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const redirectUri = "https://portal.lunaris-guild.test/api/auth/discord/callback";
      const stateBrowserA = createSignedOAuthState(redirectUri);
      const stateBrowserB = createSignedOAuthState(redirectUri);

      // 1. Mismatched valid signed states (Attacker stateA + Victim cookie stateB)
      const mismatchRes = await finishOAuth(
        new NextRequest(
          `https://portal.lunaris-guild.test/api/auth/discord/callback?code=abc&state=${encodeURIComponent(stateBrowserA)}`,
          { headers: { cookie: `lunaris_oauth_state=${stateBrowserB}` } }
        )
      );
      expect(mismatchRes.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=state_mismatch"
      );
      expect(mismatchRes.cookies.get("lunaris_oauth_state")?.maxAge).toBe(0);

      // 2. Tampered signature (even when cookie matches tampered query param)
      const tampered = `${stateBrowserA.slice(0, -2)}ZZ`;
      const tamperedRes = await finishOAuth(
        new NextRequest(
          `https://portal.lunaris-guild.test/api/auth/discord/callback?code=abc&state=${encodeURIComponent(tampered)}`,
          { headers: { cookie: `lunaris_oauth_state=${tampered}` } }
        )
      );
      expect(tamperedRes.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=state_mismatch"
      );

      // 3. Expired state (> 15 minutes old)
      const expiredPayload = Buffer.from(
        JSON.stringify({
          nonce: crypto.randomBytes(32).toString("hex"),
          redirectUri,
          postAuthPath: "/",
          timestamp: Math.floor(Date.now() / 1000) - 901,
        })
      ).toString("base64url");
      const expiredSig = crypto
        .createHmac("sha256", process.env.SESSION_SECRET_KEY!)
        .update(expiredPayload)
        .digest("base64url");
      const expiredState = `${expiredPayload}.${expiredSig}`;

      const expiredRes = await finishOAuth(
        new NextRequest(
          `https://portal.lunaris-guild.test/api/auth/discord/callback?code=abc&state=${encodeURIComponent(expiredState)}`,
          { headers: { cookie: `lunaris_oauth_state=${expiredState}` } }
        )
      );
      expect(expiredRes.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=state_mismatch"
      );

      expect(fetchMock).not.toHaveBeenCalled();
    } finally {
      warnSpy.mockRestore();
    }
  });

  it("blocks replay of a completed OAuth state even if the client resends the old state cookie", async () => {
    const { createSignedOAuthState } = await import("@/src/lib/auth");
    const { GET: finishOAuth } = await import("@/app/api/auth/discord/callback/route");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const state = createSignedOAuthState(
        "https://portal.lunaris-guild.test/api/auth/discord/callback"
      );
      mockSuccessfulDiscordOAuthExchange();

      const firstRes = await finishOAuth(
        new NextRequest(
          `https://portal.lunaris-guild.test/api/auth/discord/callback?code=code_one&state=${encodeURIComponent(state)}`,
          { headers: { cookie: `lunaris_oauth_state=${state}` } }
        )
      );
      expect(firstRes.headers.get("location")).toBe("https://portal.lunaris-guild.test/");
      expect(firstRes.cookies.get("lunaris_session")?.value).toBeTruthy();

      // Replay the exact same (state, cookie) pair with a second code
      fetchMock.mockClear();
      const replayRes = await finishOAuth(
        new NextRequest(
          `https://portal.lunaris-guild.test/api/auth/discord/callback?code=code_two&state=${encodeURIComponent(state)}`,
          { headers: { cookie: `lunaris_oauth_state=${state}` } }
        )
      );
      expect(replayRes.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=state_mismatch"
      );
      expect(replayRes.cookies.get("lunaris_session")).toBeUndefined();
      expect(replayRes.cookies.get("lunaris_oauth_state")?.maxAge).toBe(0);
      expect(fetchMock).not.toHaveBeenCalled();
    } finally {
      warnSpy.mockRestore();
    }
  });

  it("ignores malicious Host and X-Forwarded-Host headers and rejects untrusted redirect destinations", async () => {
    const { GET: startOAuth } = await import("@/app/api/auth/discord/route");
    const { GET: finishOAuth } = await import("@/app/api/auth/discord/callback/route");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      // 1. Spoofed X-Forwarded-Host and Host headers on OAuth initiation
      const poisonedInit = new NextRequest("https://evil.attacker.tld/api/auth/discord", {
        headers: {
          host: "evil.attacker.tld",
          "x-forwarded-host": "evil.attacker.tld",
          "x-forwarded-proto": "http",
        },
      });
      const initRes = await startOAuth(poisonedInit);
      const authUrl = new URL(initRes.headers.get("location")!);
      expect(authUrl.searchParams.get("redirect_uri")).toBe(
        "https://portal.lunaris-guild.test/api/auth/discord/callback"
      );
      expect(authUrl.toString()).not.toContain("evil.attacker.tld");

      // 2. Open-redirect attempts via ?redirect= parameter
      for (const badRedirect of [
        "https://evil.attacker.tld/phish",
        "//evil.attacker.tld",
        "/\\evil.attacker.tld",
        "javascript:alert(1)",
      ]) {
        const badReq = new NextRequest(
          `https://portal.lunaris-guild.test/api/auth/discord?redirect=${encodeURIComponent(badRedirect)}`
        );
        const badRes = await startOAuth(badReq);
        expect(badRes.status).toBe(302);
        expect(badRes.headers.get("location")).toBe(
          "https://portal.lunaris-guild.test/?error=invalid_redirect_uri"
        );
        expect(badRes.cookies.get("lunaris_oauth_state")?.maxAge).toBe(0);
      }

      // 3. Forged signed state pointing redirectUri to untrusted host
      const forgedPayload = Buffer.from(
        JSON.stringify({
          nonce: crypto.randomBytes(32).toString("hex"),
          redirectUri: "https://evil.attacker.tld/api/auth/discord/callback",
          postAuthPath: "/",
          timestamp: Math.floor(Date.now() / 1000),
        })
      ).toString("base64url");
      const forgedSig = crypto
        .createHmac("sha256", process.env.SESSION_SECRET_KEY!)
        .update(forgedPayload)
        .digest("base64url");
      const forgedState = `${forgedPayload}.${forgedSig}`;

      const forgedCbRes = await finishOAuth(
        new NextRequest(
          `https://evil.attacker.tld/api/auth/discord/callback?code=abc&state=${encodeURIComponent(forgedState)}`,
          {
            headers: {
              host: "evil.attacker.tld",
              "x-forwarded-host": "evil.attacker.tld",
              cookie: `lunaris_oauth_state=${forgedState}`,
            },
          }
        )
      );
      expect(forgedCbRes.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=state_mismatch"
      );
      expect(fetchMock).not.toHaveBeenCalled();
    } finally {
      warnSpy.mockRestore();
    }
  });

  it("clears OAuth state cookie on provider denial, token failure, and temporary Discord errors without leaking secrets", async () => {
    const { createSignedOAuthState } = await import("@/src/lib/auth");
    const { GET: finishOAuth } = await import("@/app/api/auth/discord/callback/route");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const redirectUri = "https://portal.lunaris-guild.test/api/auth/discord/callback";

      // 1. User cancelled on Discord (?error=access_denied) — ensure attacker error_description is NOT reflected
      const state1 = createSignedOAuthState(redirectUri);
      const cancelRes = await finishOAuth(
        new NextRequest(
          `${redirectUri}?error=access_denied&error_description=${encodeURIComponent("Phishing message https://evil.tld")}&state=${encodeURIComponent(state1)}`,
          { headers: { cookie: `lunaris_oauth_state=${state1}` } }
        )
      );
      expect(cancelRes.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=access_denied"
      );
      expect(cancelRes.headers.get("location")).not.toContain("evil.tld");
      expect(cancelRes.cookies.get("lunaris_oauth_state")?.maxAge).toBe(0);

      // 2. Discord token exchange returns 400 with sensitive body -> sanitized & cookie cleared
      const state2 = createSignedOAuthState(redirectUri);
      fetchMock.mockResolvedValueOnce(
        new Response(JSON.stringify({ error: "invalid_grant", secret_echo: "sensitive_xyz" }), {
          status: 400,
        })
      );
      const tokenFailRes = await finishOAuth(
        new NextRequest(`${redirectUri}?code=bad_code&state=${encodeURIComponent(state2)}`, {
          headers: { cookie: `lunaris_oauth_state=${state2}` },
        })
      );
      expect(tokenFailRes.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=token_exchange_failed"
      );
      expect(tokenFailRes.headers.get("location")).not.toContain("sensitive_xyz");
      expect(tokenFailRes.cookies.get("lunaris_oauth_state")?.maxAge).toBe(0);

      // 3. Discord guild check returns 503 -> redirects to discord_unavailable & clears cookie
      const state3 = createSignedOAuthState(redirectUri);
      mockSuccessfulDiscordOAuthExchange({ guildStatus: 503 });
      const outageRes = await finishOAuth(
        new NextRequest(`${redirectUri}?code=good_code&state=${encodeURIComponent(state3)}`, {
          headers: { cookie: `lunaris_oauth_state=${state3}` },
        })
      );
      expect(outageRes.headers.get("location")).toBe(
        "https://portal.lunaris-guild.test/?error=discord_unavailable"
      );
      expect(outageRes.cookies.get("lunaris_session")).toBeUndefined();
      expect(outageRes.cookies.get("lunaris_oauth_state")?.maxAge).toBe(0);
    } finally {
      warnSpy.mockRestore();
    }
  });

  it("classifies Discord guild check 200, 404, 429, 5xx, and timeout responses accurately", async () => {
    const { checkDiscordGuildMembership } = await import("@/src/lib/auth");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      // 404 -> confirmed not_in_guild
      fetchMock.mockResolvedValueOnce(new Response("{}", { status: 404 }));
      const notInGuild = await checkDiscordGuildMembership("222333444555666777");
      expect(notInGuild.status).toBe("not_in_guild");
      expect(notInGuild.inGuild).toBe(false);

      // 429 -> unavailable with retryAfterSeconds
      fetchMock.mockResolvedValueOnce(
        new Response("{}", { status: 429, headers: { "Retry-After": "14" } })
      );
      const rateLimited = await checkDiscordGuildMembership("222333444555666777");
      expect(rateLimited.status).toBe("unavailable");
      expect(rateLimited.inGuild).toBe(false);
      expect(rateLimited.retryAfterSeconds).toBe(14);

      // 502 -> unavailable
      fetchMock.mockResolvedValueOnce(new Response("Bad Gateway", { status: 502 }));
      const upstream5xx = await checkDiscordGuildMembership("222333444555666777");
      expect(upstream5xx.status).toBe("unavailable");
      expect(upstream5xx.errorReason).toBe("discord_upstream_5xx");

      // TimeoutError -> unavailable
      const timeoutErr = new Error("The operation was aborted due to timeout");
      timeoutErr.name = "TimeoutError";
      fetchMock.mockRejectedValueOnce(timeoutErr);
      const timedOut = await checkDiscordGuildMembership("222333444555666777");
      expect(timedOut.status).toBe("unavailable");
      expect(timedOut.errorReason).toBe("discord_timeout");

      // Ensure bot token was never logged
      const logged = warnSpy.mock.calls.flat().map(String).join(" ");
      expect(logged).not.toContain("synthetic_test_discord_bot_token");
    } finally {
      warnSpy.mockRestore();
    }
  });
});
