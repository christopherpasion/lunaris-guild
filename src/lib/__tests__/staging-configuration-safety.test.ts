import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  isStagingEnvironment,
  validateStagingWebConfig,
  PRODUCTION_DISCORD_GUILD_IDS,
  PRODUCTION_DISCORD_CLIENT_IDS,
  PRODUCTION_DISCORD_ROLE_IDS,
  PRODUCTION_DOMAINS
} from "@/src/lib/auth-policy";

describe("Staging Configuration Safety & Production Isolation (Phase 5)", () => {
  const ORIGINAL_ENV = { ...process.env };
  const fetchMock = vi.fn();

  beforeEach(() => {
    vi.restoreAllMocks();
    fetchMock.mockReset();
    vi.stubGlobal("fetch", fetchMock);
    process.env = { ...ORIGINAL_ENV };
  });

  afterEach(() => {
    process.env = { ...ORIGINAL_ENV };
    vi.unstubAllGlobals();
  });

  describe("Environment Mode Detection", () => {
    it("detects staging environment mode via ENVIRONMENT or APP_ENV", () => {
      process.env.ENVIRONMENT = "staging";
      delete process.env.APP_ENV;
      expect(isStagingEnvironment()).toBe(true);

      process.env.ENVIRONMENT = "STAGING";
      expect(isStagingEnvironment()).toBe(true);

      delete process.env.ENVIRONMENT;
      process.env.APP_ENV = "staging";
      expect(isStagingEnvironment()).toBe(true);

      delete process.env.APP_ENV;
      process.env.ENVIRONMENT = "production";
      expect(isStagingEnvironment()).toBe(false);

      process.env.ENVIRONMENT = "development";
      expect(isStagingEnvironment()).toBe(false);

      delete process.env.ENVIRONMENT;
      expect(isStagingEnvironment()).toBe(false);
    });
  });

  describe("Web Staging Configuration Validation", () => {
    it("fails closed when staging configuration is completely unconfigured", () => {
      process.env.ENVIRONMENT = "staging";
      delete process.env.GUILD_ID;
      delete process.env.DISCORD_CLIENT_ID;
      delete process.env.DISCORD_CLIENT_SECRET;
      delete process.env.NEXT_PUBLIC_APP_URL;
      delete process.env.DISCORD_REDIRECT_URI;
      delete process.env.SUPABASE_URL;
      delete process.env.NEXT_PUBLIC_SUPABASE_URL;
      delete process.env.SESSION_SECRET_KEY;

      const result = validateStagingWebConfig();
      expect(result.valid).toBe(false);
      expect(result.errors.length).toBeGreaterThanOrEqual(5);
      expect(result.errors.some((e) => e.includes("GUILD_ID"))).toBe(true);
      expect(result.errors.some((e) => e.includes("DISCORD_CLIENT_ID"))).toBe(true);
      expect(result.errors.some((e) => e.includes("NEXT_PUBLIC_APP_URL"))).toBe(true);
    });

    it("rejects production defaults for guild ID, client ID, and web URLs in staging mode", () => {
      process.env.ENVIRONMENT = "staging";
      process.env.GUILD_ID = "1313387745241989181"; // Production guild
      process.env.DISCORD_CLIENT_ID = "1556140913510711296"; // Production client ID
      process.env.DISCORD_CLIENT_SECRET = "test_secret";
      process.env.NEXT_PUBLIC_APP_URL = "https://lunaris-olive.vercel.app"; // Production web URL
      process.env.DISCORD_REDIRECT_URI = "https://lunaris-olive.vercel.app/api/auth/discord/callback";
      process.env.SUPABASE_URL = "https://staging-ref.supabase.co";
      process.env.SESSION_SECRET_KEY = "x".repeat(64);

      const result = validateStagingWebConfig();
      expect(result.valid).toBe(false);
      expect(result.errors.some((e) => e.includes("production guild"))).toBe(true);
      expect(result.errors.some((e) => e.includes("production Discord client ID"))).toBe(true);
      expect(result.errors.some((e) => e.includes("production domain"))).toBe(true);
    });

    it("accepts a complete, valid synthetic staging configuration", () => {
      process.env.ENVIRONMENT = "staging";
      process.env.GUILD_ID = "999888777666555444";
      process.env.DISCORD_CLIENT_ID = "999888777666555445";
      process.env.DISCORD_CLIENT_SECRET = "staging_client_secret_valid_123456";
      process.env.NEXT_PUBLIC_APP_URL = "http://localhost:3000";
      process.env.DISCORD_REDIRECT_URI = "http://localhost:3000/api/auth/discord/callback";
      process.env.SUPABASE_URL = "https://staging-project-isolated.supabase.co";
      process.env.SESSION_SECRET_KEY = "y".repeat(64);

      const result = validateStagingWebConfig();
      expect(result.valid).toBe(true);
      expect(result.errors).toEqual([]);
    });
  });

  describe("Discord Guild Membership Check Protection in Staging", () => {
    it("fails closed without fetching Discord API when GUILD_ID is missing in staging mode", async () => {
      const { checkDiscordGuildMembership } = await import("@/src/lib/auth");

      process.env.ENVIRONMENT = "staging";
      delete process.env.GUILD_ID;
      process.env.DISCORD_BOT_TOKEN = "synthetic_staging_bot_token";

      const res = await checkDiscordGuildMembership("111222333444555666");
      expect(res.status).toBe("unavailable");
      expect(res.errorReason).toBe("staging_unconfigured_or_production_guild");
      // Must NOT attempt to call Discord API
      expect(fetchMock).not.toHaveBeenCalled();
    });

    it("fails closed without fetching Discord API when GUILD_ID matches production in staging mode", async () => {
      const { checkDiscordGuildMembership } = await import("@/src/lib/auth");

      process.env.ENVIRONMENT = "staging";
      process.env.GUILD_ID = "1313387745241989181"; // Production guild
      process.env.DISCORD_BOT_TOKEN = "synthetic_staging_bot_token";

      const res = await checkDiscordGuildMembership("111222333444555666");
      expect(res.status).toBe("unavailable");
      expect(res.errorReason).toBe("staging_unconfigured_or_production_guild");
      // Must NOT attempt to call Discord API
      expect(fetchMock).not.toHaveBeenCalled();
    });
  });

  describe("Role Resolution & Production Default Filtering in Staging", () => {
    it("does not inject default legacy officer role IDs in staging mode", async () => {
      const { getOfficerRoleIds } = await import("@/src/lib/auth");

      process.env.ENVIRONMENT = "staging";
      delete process.env.DISCORD_OFFICER_ROLE_IDS;
      delete process.env.LEGACY_OFFICER_ROLE_IDS;
      delete process.env.OFFICER_ROLE_ID;

      const roles = getOfficerRoleIds();
      // Should not contain the production default officer role or legacy IDs
      expect(roles.has("1313389172643463209")).toBe(false);
      expect(roles.has("1527203718595088434")).toBe(false);
      expect(roles.has("1533493352043909395")).toBe(false);
      expect(roles.has("1556059862348202077")).toBe(false);
    });

    it("preserves canonical production defaults when ENVIRONMENT is production", async () => {
      const { getOfficerRoleIds } = await import("@/src/lib/auth");

      process.env.ENVIRONMENT = "production";
      delete process.env.DISCORD_OFFICER_ROLE_IDS;
      delete process.env.LEGACY_OFFICER_ROLE_IDS;
      delete process.env.OFFICER_ROLE_ID;

      const roles = getOfficerRoleIds();
      expect(roles.has("1313389172643463209")).toBe(true);
      expect(roles.has("1527203718595088434")).toBe(true);
      expect(roles.has("1533493352043909395")).toBe(true);
      expect(roles.has("1556059862348202077")).toBe(true);
    });
  });
});
