import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";

const mockSupabaseFrom = vi.fn();
vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: (...args: unknown[]) => mockSupabaseFrom(...args),
  },
}));

const CANONICAL_DEFAULT_OFFICER_IDS = [
  "1313389172643463209",
  "1559808903665946634",
  "1559809488637268029",
  "1527203718595088434",
  "1533493352043909395",
  "1556059862348202077",
];

describe("Officer Role Set Unification & Guild Membership Revalidation (TASK-P1-05 Step 1.5B — B04-F03 / B04-F01)", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  beforeEach(async () => {
    vi.restoreAllMocks();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);

    process.env = {
      ...ORIGINAL_ENV,
      NODE_ENV: "test",
      SESSION_SECRET_KEY: "d".repeat(64),
      DISCORD_BOT_TOKEN: "synthetic_test_discord_bot_token",
      GUILD_ID: "1313387745241989181",
    };
    delete process.env.DISCORD_OFFICER_ROLE_IDS;
    delete process.env.LEGACY_OFFICER_ROLE_IDS;
    delete process.env.OFFICER_ROLE_ID;
    delete process.env.RECRUITER_ROLE_ID;
    delete process.env.BOT_MODERATOR_ROLE_ID;
    delete process.env.JOB_CHANGE_REVIEWER_ROLE_ID;
    delete process.env.ROW_WARDEN_ROLE_ID;
    delete process.env.ROW_OFFICER_ROLE_ID;
    delete process.env.ALLOWED_GUILD_IDS;

    const { resetSessionRevocationStateForTests } = await import("@/src/lib/auth");
    resetSessionRevocationStateForTests();
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
    vi.unstubAllGlobals();
  });

  it("maintains exact Python/Next.js parity for default roles, custom ROW roles, legacy removal, and explicit overrides", async () => {
    const { getOfficerRoleIds, checkDiscordGuildMembership } = await import("@/src/lib/auth");

    // 1. Canonical defaults match Python config.get_officer_role_ids()
    expect(Array.from(getOfficerRoleIds()).sort()).toEqual(
      [...CANONICAL_DEFAULT_OFFICER_IDS].sort()
    );

    // 2. Custom ROW_WARDEN_ROLE_ID and ROW_OFFICER_ROLE_ID are honored
    process.env.ROW_WARDEN_ROLE_ID = "711111111111111111";
    process.env.ROW_OFFICER_ROLE_ID = "722222222222222222";
    const withCustom = getOfficerRoleIds();
    expect(withCustom.has("711111111111111111")).toBe(true);
    expect(withCustom.has("722222222222222222")).toBe(true);

    // 3. Clean removal of legacy roles via LEGACY_OFFICER_ROLE_IDS=""
    process.env.LEGACY_OFFICER_ROLE_IDS = "";
    const withoutLegacy = getOfficerRoleIds();
    expect(withoutLegacy.has("1527203718595088434")).toBe(false);
    expect(withoutLegacy.has("1533493352043909395")).toBe(false);
    expect(withoutLegacy.has("1556059862348202077")).toBe(false);
    expect(withoutLegacy.has("1313389172643463209")).toBe(true);

    // 4. Explicit DISCORD_OFFICER_ROLE_IDS override drops defaults/legacy and rejects role names/substrings
    delete process.env.ROW_WARDEN_ROLE_ID;
    delete process.env.ROW_OFFICER_ROLE_ID;
    process.env.DISCORD_OFFICER_ROLE_IDS =
      "833333333333333333, officer, admin, 0, -5, 833333333333333333_sub";
    expect(Array.from(getOfficerRoleIds())).toEqual(["833333333333333333"]);

    // Removed legacy role no longer grants isAdmin in live Discord membership check
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          roles: ["1527203718595088434", "1526892371487227924", "officer"],
          user: { id: "444555666777888999", username: "legacy_holder" },
        }),
        { status: 200, headers: { "content-type": "application/json" } }
      )
    );
    const legacyCheck = await checkDiscordGuildMembership("444555666777888999");
    expect(legacyCheck.status).toBe("ok");
    expect(legacyCheck.inGuild).toBe(true);
    expect(legacyCheck.isAdmin).toBe(false);
    expect(legacyCheck.isMember).toBe(true);
  });

  it("immediately revokes admin privileges on Discord demotion even when roster rank='Officer' and web_accounts.role='admin' are stale", async () => {
    const { createSessionToken, validateServerSession } = await import("@/src/lib/auth");

    const discordId = "333444555666777888";
    const staleAdminToken = createSessionToken({
      id: "acc-demoted-officer",
      username: "valkyrie_lead",
      ign: "ValkyrieLead",
      discordId,
      discordName: "valkyrie_lead",
      role: "admin",
      sessionVersion: 1,
    });

    mockSupabaseFrom.mockImplementation((table: string) => {
      if (table === "web_accounts") {
        return {
          select: () => ({
            eq: () => ({
              maybeSingle: async () => ({
                data: {
                  id: "acc-demoted-officer",
                  username: "valkyrie_lead",
                  ign: "ValkyrieLead",
                  discord_id: discordId,
                  role: "admin", // stale cached admin role
                  session_version: 1,
                },
                error: null,
              }),
            }),
          }),
          update: () => ({
            eq: async () => ({ error: null }),
          }),
        };
      }
      if (table === "members") {
        return {
          select: () => ({
            eq: () => ({
              limit: async () => ({
                data: [
                  {
                    id: "mem-demoted-1",
                    ign: "ValkyrieLead",
                    discord_id: discordId,
                    discord_name: "valkyrie_lead",
                    main_class: "Paladin",
                    rank: "Officer", // stale roster rank not yet updated in Supabase
                    status: "Active",
                    main_team_assignment: "Team 1",
                    is_raid_leader: false,
                  },
                ],
                error: null,
              }),
            }),
          }),
        };
      }
      throw new Error(`Unexpected table: ${table}`);
    });

    // Live Discord check shows Officer role was removed; user now only holds Member role
    fetchMock.mockImplementation(async () =>
      new Response(
        JSON.stringify({
          roles: ["1526892371487227924"],
          user: { id: discordId, username: "valkyrie_lead" },
        }),
        { status: 200, headers: { "content-type": "application/json" } }
      )
    );

    // Admin endpoint must deny immediately with 403 officer_role_revoked
    const adminRes = await validateServerSession({
      token: staleAdminToken,
      requireAdmin: true,
    });
    expect(adminRes.ok).toBe(false);
    expect(adminRes.status).toBe(403);
    if (!adminRes.ok) {
      expect(adminRes.code).toBe("officer_role_revoked");
    }

    // Member endpoint still permits ordinary member access with downgraded role='member'
    const memberRes = await validateServerSession({
      token: staleAdminToken,
      requireAdmin: false,
    });
    expect(memberRes.ok).toBe(true);
    if (memberRes.ok) {
      expect(memberRes.user?.role).toBe("member");
    }
  });

  it("distinguishes permanent Discord 403 / unauthorized ALLOWED_GUILD_IDS denials from temporary 429/5xx failures", async () => {
    const { checkDiscordGuildMembership } = await import("@/src/lib/auth");
    const { evaluatePortalAdmission } = await import("@/src/lib/auth-policy");

    const activeRosterMember = {
      id: "mem-1",
      ign: "Astra",
      discord_id: "555666777888999000",
      status: "Active",
      rank: "Member",
      main_team_assignment: "Team 1",
    };

    // 1. Discord 403 -> permanent forbidden (403, isTemporaryFailure=false)
    fetchMock.mockResolvedValueOnce(new Response("{}", { status: 403 }));
    const forbiddenCheck = await checkDiscordGuildMembership("555666777888999000");
    expect(forbiddenCheck.status).toBe("forbidden");
    const forbiddenAdmission = evaluatePortalAdmission({
      guildCheck: forbiddenCheck,
      member: activeRosterMember,
    });
    expect(forbiddenAdmission.allowed).toBe(false);
    if (!forbiddenAdmission.allowed) {
      expect(forbiddenAdmission.httpStatus).toBe(403);
      expect(forbiddenAdmission.isTemporaryFailure).toBe(false);
    }

    // 2. Unauthorized guild excluded by ALLOWED_GUILD_IDS -> permanent forbidden without calling Discord
    fetchMock.mockClear();
    process.env.ALLOWED_GUILD_IDS = "999888777666555444";
    const unauthGuildCheck = await checkDiscordGuildMembership("555666777888999000");
    expect(unauthGuildCheck.status).toBe("forbidden");
    expect(unauthGuildCheck.errorReason).toBe("unauthorized_guild");
    expect(fetchMock).not.toHaveBeenCalled();

    // 3. Discord 429 -> temporary unavailable (503, isTemporaryFailure=true)
    delete process.env.ALLOWED_GUILD_IDS;
    fetchMock.mockResolvedValueOnce(
      new Response("{}", { status: 429, headers: { "Retry-After": "7" } })
    );
    const rateLimitedCheck = await checkDiscordGuildMembership("555666777888999000");
    expect(rateLimitedCheck.status).toBe("unavailable");
    const tempAdmission = evaluatePortalAdmission({
      guildCheck: rateLimitedCheck,
      member: activeRosterMember,
    });
    expect(tempAdmission.allowed).toBe(false);
    if (!tempAdmission.allowed) {
      expect(tempAdmission.httpStatus).toBe(503);
      expect(tempAdmission.isTemporaryFailure).toBe(true);
    }
  });
});
