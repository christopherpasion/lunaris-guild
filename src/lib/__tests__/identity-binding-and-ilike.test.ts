import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { NextRequest } from "next/server";
import {
  canBindDiscordIdentityToMember,
  escapeIlikePattern,
  hasConflictingDiscordId,
  isExactCaseInsensitiveMatch,
  resolveAuthenticatedMemberRecord,
  sanitizePostgrestFilterLiteral
} from "@/src/lib/auth-policy";
import {
  OAUTH_STATE_COOKIE_NAME,
  SESSION_COOKIE_NAME,
  createSignedOAuthState,
  createSessionToken,
  hashPassword,
  resetConsumedOAuthNoncesForTests
} from "@/src/lib/auth";
import { resetRateLimitFallbackStateForTests } from "@/src/lib/rate-limit";

/**
 * Simulates PostgreSQL ILIKE matching with default escape character `\`
 * where unescaped `_` matches any single character and unescaped `%` matches 0+ characters.
 */
function simulatePostgresIlike(value: string, pattern: string): boolean {
  let regexStr = "^";
  for (let i = 0; i < pattern.length; i++) {
    const ch = pattern[i];
    if (ch === "\\" && i + 1 < pattern.length) {
      i++;
      regexStr += pattern[i].replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    } else if (ch === "%") {
      regexStr += ".*";
    } else if (ch === "_") {
      regexStr += ".";
    } else {
      regexStr += ch.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }
  }
  regexStr += "$";
  return new RegExp(regexStr, "is").test(value);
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
    delete: (name: string) => {
      cookieJar.delete(name);
    }
  }))
}));

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn(async () => {})
}));

const mockFrom = vi.fn();
const mockRpc = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (...args: unknown[]) => mockFrom(...args),
    rpc: (...args: unknown[]) => mockRpc(...args)
  }
}));

describe("Identity Binding & Wildcard Escaping (TASK-P0-04 Step 4C — B01-F05)", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.restoreAllMocks();
    cookieJar.clear();
    fetchMock.mockReset();
    mockFrom.mockReset();
    mockRpc.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    resetConsumedOAuthNoncesForTests();
    resetRateLimitFallbackStateForTests();

    process.env = {
      ...ORIGINAL_ENV,
      NODE_ENV: "test",
      SESSION_SECRET_KEY: "b".repeat(64),
      DISCORD_CLIENT_ID: "1556140913510711296",
      DISCORD_CLIENT_SECRET: "synthetic_test_discord_client_secret",
      DISCORD_BOT_TOKEN: "synthetic_test_discord_bot_token",
      GUILD_ID: "1313387745241989181",
      NEXT_PUBLIC_APP_URL: "https://portal.lunaris-guild.test",
      DISCORD_REDIRECT_URI: "https://portal.lunaris-guild.test/api/auth/discord/callback"
    };
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
    vi.unstubAllGlobals();
  });

  it("1. escapes %, _, and \\ for ILIKE so `a_b` never matches `axb` and `100%` never acts as a prefix wildcard", () => {
    expect(escapeIlikePattern("a_b")).toBe("a\\_b");
    expect(escapeIlikePattern("100%")).toBe("100\\%");
    expect(escapeIlikePattern("c:\\temp\\user_1%")).toBe("c:\\\\temp\\\\user\\_1\\%");

    // Unescaped pattern "a_b" in PostgreSQL ILIKE matches "axb"
    expect(simulatePostgresIlike("axb", "a_b")).toBe(true);

    // Escaped pattern "a\_b" in PostgreSQL ILIKE ONLY matches literal "a_b" / "A_B", never "axb"
    const escaped = escapeIlikePattern("a_b");
    expect(simulatePostgresIlike("axb", escaped)).toBe(false);
    expect(simulatePostgresIlike("a_b", escaped)).toBe(true);
    expect(simulatePostgresIlike("A_B", escaped)).toBe(true);

    // Sanitized PostgREST filter literal strips syntax delimiters and escapes wildcards
    expect(sanitizePostgrestFilterLiteral("a_b,ign.eq.admin")).toBe("a\\_bign.eq.admin");
    expect(isExactCaseInsensitiveMatch("a_b", "axb")).toBe(false);
    expect(isExactCaseInsensitiveMatch("Astraea", "  astraea ")).toBe(true);
  });

  it("2. blocks OAuth callback from claiming or overwriting another member's discord_id via mutable discord_name", async () => {
    // Roster has Victim (discord_id = "111111111111111111", discord_name = "victim_handle")
    // Attacker (discord_id = "999999999999999999") sets their Discord username to "victim_handle"
    const rosterRows = [
      {
        id: "mem-victim-1",
        ign: "VictimHero",
        discord_id: "111111111111111111",
        discord_name: "victim_handle",
        main_class: "High Priest",
        rank: "Member",
        status: "Active",
        main_team_assignment: "Elite"
      }
    ];

    const memberUpdateSpy = vi.fn(async (_id: string, _payload: Record<string, unknown>) => ({
      error: null
    }));
    const ilikeSpy = vi.fn();

    mockFrom.mockImplementation((table: string) => {
      if (table === "members") {
        return {
          select: () => ({
            eq: (col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data: rosterRows.find((r) => (r as any)[col] === val) ?? null,
                  error: null
                })
              })
            }),
            ilike: (...args: unknown[]) => {
              ilikeSpy(...args);
              return {
                limit: () => ({
                  maybeSingle: async () => ({ data: rosterRows[0], error: null })
                })
              };
            }
          }),
          update: (payload: Record<string, unknown>) => ({
            eq: (_col: string, id: string) => memberUpdateSpy(id, payload)
          })
        };
      }
      throw new Error(`Unexpected table access: ${table}`);
    });

    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "https://discord.com/api/v10/oauth2/token") {
        return new Response(JSON.stringify({ access_token: "attacker_token" }), { status: 200 });
      }
      if (url === "https://discord.com/api/v10/users/@me") {
        return new Response(
          JSON.stringify({
            id: "999999999999999999",
            username: "victim_handle",
            global_name: "VictimHero"
          }),
          { status: 200 }
        );
      }
      if (url.includes("/guilds/1313387745241989181/members/999999999999999999")) {
        return new Response(
          JSON.stringify({
            user: { id: "999999999999999999", username: "victim_handle" },
            roles: ["1526892371487227924"]
          }),
          { status: 200 }
        );
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    });

    const redirectUri = "https://portal.lunaris-guild.test/api/auth/discord/callback";
    const state = createSignedOAuthState(redirectUri, "/");

    const { GET: callbackGet } = await import("@/app/api/auth/discord/callback/route");
    const req = new NextRequest(
      `${redirectUri}?code=attacker_code&state=${encodeURIComponent(state)}`,
      {
        headers: {
          cookie: `${OAUTH_STATE_COOKIE_NAME}=${state}`
        }
      }
    );

    const res = await callbackGet(req);
    expect(res.status).toBe(302);
    expect(res.headers.get("location")).toBe(
      "https://portal.lunaris-guild.test/?error=access_denied_not_on_roster"
    );

    // Must NEVER fall back to ilike("discord_name", ...) or update Victim's member record
    expect(ilikeSpy).not.toHaveBeenCalled();
    expect(memberUpdateSpy).not.toHaveBeenCalled();
    expect(res.cookies.get(SESSION_COOKIE_NAME)?.value).toBeFalsy();
  });

  it("3. matches OAuth callback by immutable discord_id after username change without overwriting discord_id", async () => {
    const memberUpdatePayloads: Array<{ id: string; payload: Record<string, unknown> }> = [];

    mockFrom.mockImplementation((table: string) => {
      if (table === "members") {
        return {
          select: () => ({
            eq: (_col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data:
                    val === "222333444555666777"
                      ? {
                          id: "mem-1",
                          ign: "Astraea",
                          discord_id: "222333444555666777",
                          discord_name: "old_discord_handle",
                          main_class: "High Priest",
                          rank: "Member",
                          status: "Active",
                          main_team_assignment: "Elite"
                        }
                      : null,
                  error: null
                })
              })
            })
          }),
          update: (payload: Record<string, unknown>) => ({
            eq: async (_col: string, id: string) => {
              memberUpdatePayloads.push({ id, payload });
              return { error: null };
            }
          })
        };
      }
      if (table === "web_accounts") {
        return {
          select: () => ({
            eq: () => ({
              limit: async () => ({
                data: [
                  {
                    id: "acc-1",
                    username: "astraea",
                    ign: "Astraea",
                    role: "member",
                    discord_id: "222333444555666777"
                  }
                ],
                error: null
              })
            })
          }),
          update: () => ({
            eq: async () => ({ error: null })
          })
        };
      }
      throw new Error(`Unexpected table: ${table}`);
    });

    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "https://discord.com/api/v10/oauth2/token") {
        return new Response(JSON.stringify({ access_token: "valid_token" }), { status: 200 });
      }
      if (url === "https://discord.com/api/v10/users/@me") {
        return new Response(
          JSON.stringify({
            id: "222333444555666777",
            username: "brand_new_handle",
            global_name: "Astraea"
          }),
          { status: 200 }
        );
      }
      if (url.includes("/guilds/1313387745241989181/members/222333444555666777")) {
        return new Response(
          JSON.stringify({
            user: { id: "222333444555666777", username: "brand_new_handle" },
            roles: ["1526892371487227924"]
          }),
          { status: 200 }
        );
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    });

    const redirectUri = "https://portal.lunaris-guild.test/api/auth/discord/callback";
    const state = createSignedOAuthState(redirectUri, "/");

    const { GET: callbackGet } = await import("@/app/api/auth/discord/callback/route");
    const req = new NextRequest(
      `${redirectUri}?code=valid_code&state=${encodeURIComponent(state)}`,
      {
        headers: {
          cookie: `${OAUTH_STATE_COOKIE_NAME}=${state}`
        }
      }
    );

    const res = await callbackGet(req);
    expect(res.status).toBe(302);
    expect(res.headers.get("location")).toBe("https://portal.lunaris-guild.test/");
    expect(res.cookies.get(SESSION_COOKIE_NAME)?.value).toBeTruthy();

    // Only discord_name is synced on matchedMember; discord_id is never overwritten
    expect(memberUpdatePayloads).toEqual([
      {
        id: "mem-1",
        payload: { discord_name: "brand_new_handle" }
      }
    ]);
  });

  it("4. prevents wildcard characters (`_`, `%`) and mutable discord_name from matching accounts in POST /api/auth/login", async () => {
    const pwHash = await hashPassword("CorrectHorseBatteryStaple!");
    const orFiltersSeen: string[] = [];

    const dbAccounts = [
      {
        id: "acc-axb",
        username: "axb",
        ign: "AxbKnight",
        discord_id: "333444555666777888",
        discord_name: "mutable_display_name",
        password_hash: pwHash,
        role: "member"
      }
    ];

    mockFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            or: (filterStr: string) => {
              orFiltersSeen.push(filterStr);
              return {
                // Even if a naive DB mock returned dbAccounts before filtering, route must reject non-exact matches
                limit: async () => ({ data: dbAccounts, error: null })
              };
            }
          })
        };
      }
      if (table === "members") {
        return {
          select: () => ({
            ilike: (_col: string, pattern: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data: simulatePostgresIlike("AxbKnight", pattern) ? { ign: "AxbKnight" } : null,
                  error: null
                })
              })
            })
          })
        };
      }
      throw new Error(`Unexpected table: ${table}`);
    });

    const { POST: loginPost } = await import("@/app/api/auth/login/route");

    // Case A: Attacker passes `a_b` hoping `_` wildcard matches `axb`
    const wildcardReq = new Request("https://portal.lunaris-guild.test/api/auth/login", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ identifier: "a_b", password: "CorrectHorseBatteryStaple!" })
    });
    const wildcardRes = await loginPost(wildcardReq);
    expect(wildcardRes.status).toBe(401);
    expect(orFiltersSeen[0]).toBe("username.ilike.a\\_b,ign.ilike.a\\_b");
    expect(orFiltersSeen[0]).not.toContain("discord_name");

    // Case B: Attacker passes mutable `discord_name` ("mutable_display_name")
    const discordNameReq = new Request("https://portal.lunaris-guild.test/api/auth/login", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        identifier: "mutable_display_name",
        password: "CorrectHorseBatteryStaple!"
      })
    });
    const discordNameRes = await loginPost(discordNameReq);
    expect(discordNameRes.status).toBe(401);
  });

  it("5. fails closed when multiple accounts match an ambiguous identifier in POST /api/auth/login", async () => {
    const pwHash = await hashPassword("SharedPassword123!");
    mockFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            or: () => ({
              limit: async () => ({
                data: [
                  {
                    id: "acc-1",
                    username: "dup_hero",
                    ign: "HeroOne",
                    discord_id: "111",
                    password_hash: pwHash
                  },
                  {
                    id: "acc-2",
                    username: "other_user",
                    ign: "dup_hero",
                    discord_id: "222",
                    password_hash: pwHash
                  }
                ],
                error: null
              })
            })
          })
        };
      }
      throw new Error(`Unexpected table: ${table}`);
    });

    const { POST: loginPost } = await import("@/app/api/auth/login/route");
    const req = new Request("https://portal.lunaris-guild.test/api/auth/login", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ identifier: "dup_hero", password: "SharedPassword123!" })
    });

    const res = await loginPost(req);
    expect(res.status).toBe(403);
    const json = await res.json();
    expect(json.code).toBe("invalid_roster_data");
    expect(cookieJar.get(SESSION_COOKIE_NAME)).toBeUndefined();
  });

  it("6. prioritizes immutable discordId in GET /api/auth/me and rejects conflicting discord_id ownership on fallback", async () => {
    const eqCalls: Array<{ col: string; val: string }> = [];
    const ilikeCalls: Array<{ col: string; val: string }> = [];

    fetchMock.mockImplementation(async () =>
      new Response(
        JSON.stringify({
          user: { id: "555666777888999000", username: "valk_ro" },
          roles: ["1526892371487227924"]
        }),
        { status: 200 }
      )
    );

    mockFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            eq: (_col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data:
                    val === "acc-valk"
                      ? {
                          id: "acc-valk",
                          username: "valk",
                          ign: "StaleIgn",
                          discord_id: "555666777888999000",
                          discord_name: "valk_ro",
                          role: "member",
                          session_version: 1
                        }
                      : val === "acc-conflict"
                        ? {
                            id: "acc-conflict",
                            username: "conflict",
                            ign: "StaleIgn",
                            discord_id: "999999999999999999",
                            discord_name: "conflict_ro",
                            role: "member",
                            session_version: 1
                          }
                        : null,
                  error: null
                })
              })
            })
          }),
          update: () => ({
            eq: async () => ({ error: null })
          })
        };
      }
      if (table === "members") {
        return {
          select: () => ({
            eq: (col: string, val: string) => {
              eqCalls.push({ col, val });
              return {
                limit: () => ({
                  maybeSingle: async () => ({
                    data:
                      val === "555666777888999000"
                        ? {
                            id: "mem-renamed-1",
                            ign: "RenamedValkyrie",
                            discord_id: "555666777888999000",
                            discord_name: "valk_ro",
                            main_class: "Paladin",
                            rank: "Member",
                            status: "Active",
                            main_team_assignment: "Elite"
                          }
                        : null,
                    error: null
                  })
                })
              };
            },
            ilike: (col: string, val: string) => {
              ilikeCalls.push({ col, val });
              return {
                limit: () => ({
                  maybeSingle: async () => ({
                    // Row belongs to a DIFFERENT discord_id ("111111111111111111")
                    data: {
                      id: "mem-other-owner",
                      ign: "StaleIgn",
                      discord_id: "111111111111111111",
                      status: "Active"
                    },
                    error: null
                  })
                })
              };
            }
          })
        };
      }
      throw new Error(`Unexpected table: ${table}`);
    });

    const { GET: authMeGet } = await import("@/app/api/auth/me/route");

    // Case A: Session has discordId "555666777888999000" and old IGN "StaleIgn" -> resolves by discord_id!
    const validSessionToken = createSessionToken({
      id: "acc-valk",
      username: "valk",
      ign: "StaleIgn",
      discordId: "555666777888999000",
      discordName: "valk_ro",
      role: "member",
      mainTeamAssignment: "Bench",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: validSessionToken, options: {} });

    const resA = await authMeGet();
    expect(resA.status).toBe(200);
    const bodyA = await resA.json();
    expect(bodyA.success).toBe(true);
    expect(bodyA.user.ign).toBe("RenamedValkyrie");
    expect(bodyA.user.mainTeamAssignment).toBe("Elite");
    expect(eqCalls[0]).toEqual({ col: "discord_id", val: "555666777888999000" });
    expect(ilikeCalls).toHaveLength(0);

    // Case B: Session has discordId "999999999999999999" (not bound on roster) and IGN "StaleIgn" (owned by "111111111111111111")
    // Fallback finds "StaleIgn", detects conflicting discord_id ("111111111111111111" !== "999999999999999999"), and rejects with 403!
    const conflictingSessionToken = createSessionToken({
      id: "acc-conflict",
      username: "conflict",
      ign: "StaleIgn",
      discordId: "999999999999999999",
      discordName: "conflict_ro",
      role: "member",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: conflictingSessionToken, options: {} });

    const resB = await authMeGet();
    expect(resB.status).toBe(403);
    const bodyB = await resB.json();
    expect(bodyB.success).toBe(false);
    expect(bodyB.code).toBe("invalid_roster_data");
  });

  it("7. rejects member self-service rename when newIgn uses wildcards or when member record belongs to another discord_id", async () => {
    const ilikePatterns: string[] = [];
    let memberIlikeCallCount = 0;

    fetchMock.mockImplementation(async () =>
      new Response(
        JSON.stringify({
          user: { id: "999999999999999999", username: "attacker_ro" },
          roles: ["1526892371487227924"]
        }),
        { status: 200 }
      )
    );

    mockFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            eq: () => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data: {
                    id: "acc-attacker",
                    username: "attacker",
                    ign: "AttackerHero",
                    discord_id: "999999999999999999",
                    discord_name: "attacker_ro",
                    role: "member",
                    session_version: 1
                  },
                  error: null
                })
              })
            })
          }),
          update: () => ({
            eq: async () => ({ error: null })
          })
        };
      }
      if (table === "members") {
        return {
          select: () => ({
            ilike: (_col: string, pattern: string) => {
              ilikePatterns.push(pattern);
              memberIlikeCallCount++;
              return {
                neq: () => ({
                  limit: () => ({
                    maybeSingle: async () => ({
                      // Simulate naive DB returning "axb" when pattern is "a\_b"
                      data: { id: "mem-axb", ign: "axb" },
                      error: null
                    })
                  })
                }),
                limit: () => ({
                  maybeSingle: async () => ({
                    // On first lookup (validateServerSession), return valid Active row for attacker;
                    // On second lookup (profile lookup by IGN), simulate conflicting discord_id on row
                    data:
                      memberIlikeCallCount === 1
                        ? {
                            id: "mem-attacker",
                            ign: "AttackerHero",
                            discord_id: "999999999999999999",
                            status: "Active",
                            rank: "Member",
                            main_team_assignment: "Bench"
                          }
                        : {
                            id: "mem-victim",
                            ign: "AttackerHero",
                            discord_id: "111111111111111111",
                            previous_igns: []
                          },
                    error: null
                  })
                })
              };
            },
            eq: () => ({
              limit: () => ({
                maybeSingle: async () => ({ data: null, error: null })
              })
            })
          })
        };
      }
      throw new Error(`Unexpected table: ${table}`);
    });

    const sessionToken = createSessionToken({
      id: "acc-attacker",
      username: "attacker",
      ign: "AttackerHero",
      discordId: "999999999999999999",
      discordName: "attacker_ro",
      role: "member",
      sessionVersion: 1
    });
    cookieJar.set(SESSION_COOKIE_NAME, { value: sessionToken, options: {} });

    const { POST: renamePost } = await import("@/app/api/member/name/route");
    const req = new Request("https://portal.lunaris-guild.test/api/member/name", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ newIgn: "a_b" })
    });

    const res = await renamePost(req);
    // 1) newIgn "a_b" was escaped as "a\_b" and did NOT falsely collide with "axb"
    expect(ilikePatterns).toContain("a\\_b");
    // 2) Profile lookup detected conflicting discord_id ("111111111111111111" !== "999999999999999999") and returned 403
    expect(res.status).toBe(403);

    // Direct unit checks on helper invariants
    expect(hasConflictingDiscordId("111", "222")).toBe(true);
    expect(hasConflictingDiscordId("111", "111")).toBe(false);
    expect(canBindDiscordIdentityToMember({ discord_id: "111" }, "222")).toBe(false);
    expect(canBindDiscordIdentityToMember({ discord_id: "111" }, "111")).toBe(true);
    expect(canBindDiscordIdentityToMember({ discord_id: null }, "111", { allowUnbound: false })).toBe(false);

    const unboundSessionLookup = await resolveAuthenticatedMemberRecord({
      supabaseClient: {
        from: () => ({
          select: () => ({
            ilike: () => ({
              limit: () => ({
                maybeSingle: async () => ({
                  data: { id: "m1", ign: "BoundHero", discord_id: "111" },
                  error: null
                })
              })
            })
          })
        })
      },
      selectColumns: "id, ign",
      sessionUser: { ign: "BoundHero", discordId: "" }
    });
    expect(unboundSessionLookup.conflict).toBe(true);
    expect(unboundSessionLookup.member).toBeNull();
  });

  it("8. blocks OAuth callback and admission when an incoming user's Discord ID differs from the existing member's Discord ID (even if character name / global name matches)", async () => {
    // Existing synthetic member bound to placeholder Discord ID
    const existingMember = {
      id: "mem-synth-01",
      ign: "SynthHero_01",
      discord_id: "999000111222333444",
      discord_name: "placeholder_discord_name",
      main_class: "High Priest",
      rank: "Member",
      status: "Active",
      main_team_assignment: "Elite"
    };

    const memberUpdateSpy = vi.fn(async (_id: string, _payload: Record<string, unknown>) => ({
      error: null
    }));

    mockFrom.mockImplementation((table: string) => {
      if (table === "members") {
        return {
          select: () => ({
            eq: (_col: string, val: string) => ({
              limit: () => ({
                maybeSingle: async () => ({
                  // Lookup strictly by discord_id: incoming user 573675919873671219 does NOT match 999000111222333444
                  data: val === existingMember.discord_id ? existingMember : null,
                  error: null
                })
              })
            })
          }),
          update: (payload: Record<string, unknown>) => ({
            eq: (_col: string, id: string) => memberUpdateSpy(id, payload)
          })
        };
      }
      if (table === "web_accounts") {
        return {
          select: () => ({
            eq: () => ({
              limit: async () => ({ data: [], error: null })
            })
          }),
          insert: () => ({
            select: () => ({
              single: async () => ({ data: null, error: null })
            })
          })
        };
      }
      throw new Error(`Unexpected table access: ${table}`);
    });

    // User authenticates with Discord ID 573675919873671219 and sets global name / username to SynthHero_01
    fetchMock.mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "https://discord.com/api/v10/oauth2/token") {
        return new Response(JSON.stringify({ access_token: "incoming_token" }), { status: 200 });
      }
      if (url === "https://discord.com/api/v10/users/@me") {
        return new Response(
          JSON.stringify({
            id: "573675919873671219",
            username: "frogfairie",
            global_name: "SynthHero_01"
          }),
          { status: 200 }
        );
      }
      if (url.includes("/guilds/1313387745241989181/members/573675919873671219")) {
        return new Response(
          JSON.stringify({
            user: { id: "573675919873671219", username: "frogfairie" },
            roles: ["1526892371487227924"] // Non-officer member role
          }),
          { status: 200 }
        );
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    });

    const redirectUri = "https://portal.lunaris-guild.test/api/auth/discord/callback";
    const state = createSignedOAuthState(redirectUri, "/");

    const { GET: callbackGet } = await import("@/app/api/auth/discord/callback/route");
    const req = new NextRequest(
      `${redirectUri}?code=incoming_code&state=${encodeURIComponent(state)}`,
      {
        headers: {
          cookie: `${OAUTH_STATE_COOKIE_NAME}=${state}`
        }
      }
    );

    const res = await callbackGet(req);

    // 1. Admission MUST be denied with access_denied_not_on_roster
    expect(res.status).toBe(302);
    expect(res.headers.get("location")).toBe(
      "https://portal.lunaris-guild.test/?error=access_denied_not_on_roster"
    );

    // 2. Member update MUST NEVER be called (cannot overwrite existing member's discord_id)
    expect(memberUpdateSpy).not.toHaveBeenCalled();

    // 3. No session token cookie is issued
    expect(res.cookies.get(SESSION_COOKIE_NAME)?.value).toBeFalsy();

    // 4. Invariant checks
    expect(hasConflictingDiscordId(existingMember.discord_id, "573675919873671219")).toBe(true);
    expect(canBindDiscordIdentityToMember(existingMember, "573675919873671219")).toBe(false);

    // 5. resolveAuthenticatedMemberRecord detects conflicting discord_id and returns conflict=true
    const conflictLookup = await resolveAuthenticatedMemberRecord({
      supabaseClient: {
        from: () => ({
          select: () => ({
            eq: () => ({
              limit: () => ({
                maybeSingle: async () => ({ data: null, error: null })
              })
            }),
            ilike: () => ({
              limit: () => ({
                maybeSingle: async () => ({ data: existingMember, error: null })
              })
            })
          })
        })
      },
      selectColumns: "id, ign, discord_id",
      sessionUser: { ign: "SynthHero_01", discordId: "573675919873671219" }
    });
    expect(conflictLookup.conflict).toBe(true);
    expect(conflictLookup.member).toBeNull();
  });
});
