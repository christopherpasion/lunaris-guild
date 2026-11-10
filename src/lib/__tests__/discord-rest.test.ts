import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import {
  DISCORD_API_BASE_URL,
  DEFAULT_DISCORD_TIMEOUT_MS,
  withSafeAllowedMentions,
  discordBotFetch,
  postDiscordChannelMessage,
  createDiscordThread,
  modifyDiscordChannel,
  updateDiscordGuildMemberNickname,
  getDiscordGuildRoles,
  getDiscordGuildMember,
  addDiscordMemberRole,
  removeDiscordMemberRole
} from "@/src/lib/discord-rest";

describe("src/lib/discord-rest.ts", () => {
  const originalEnv = process.env.DISCORD_BOT_TOKEN;
  let mockFetch: any;

  beforeEach(() => {
    process.env.DISCORD_BOT_TOKEN = "test-secret-token";
    mockFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" }
      })
    );
    vi.stubGlobal("fetch", mockFetch);
  });

  afterEach(() => {
    process.env.DISCORD_BOT_TOKEN = originalEnv;
    vi.restoreAllMocks();
  });

  describe("withSafeAllowedMentions", () => {
    it("adds default allowed_mentions: { parse: ['users'] } when none provided", () => {
      const payload = { content: "Hello world" };
      const safe = withSafeAllowedMentions(payload);
      expect(safe.allowed_mentions).toEqual({ parse: ["users"] });
      expect(safe.content).toBe("Hello world");
    });

    it("strips 'everyone' from parse list to prevent mention injection", () => {
      const payload = {
        content: "Malicious @everyone attempt",
        allowed_mentions: { parse: ["everyone" as any, "users" as any] }
      };
      const safe = withSafeAllowedMentions(payload);
      expect(safe.allowed_mentions.parse).toEqual(["users"]);
    });

    it("preserves explicit allowed mentions when specified safely", () => {
      const payload = { content: "Targeted announcement" };
      const explicit = { parse: [] as any[], roles: ["role-123"], users: ["user-456"] };
      const safe = withSafeAllowedMentions(payload, explicit);
      expect(safe.allowed_mentions).toEqual({
        parse: [],
        roles: ["role-123"],
        users: ["user-456"]
      });
    });
  });

  describe("discordBotFetch", () => {
    it("prepends base URL if relative path is provided", async () => {
      await discordBotFetch("/channels/123/messages");
      expect(mockFetch).toHaveBeenCalledWith(
        `${DISCORD_API_BASE_URL}/channels/123/messages`,
        expect.objectContaining({
          headers: expect.any(Headers)
        })
      );
    });

    it("keeps full URL if absolute URL is provided", async () => {
      await discordBotFetch("https://discord.com/api/v10/guilds/456");
      expect(mockFetch).toHaveBeenCalledWith(
        "https://discord.com/api/v10/guilds/456",
        expect.any(Object)
      );
    });

    it("attaches Authorization: Bot <token> header", async () => {
      await discordBotFetch("/users/@me");
      const callHeaders: Headers = mockFetch.mock.calls[0][1].headers;
      expect(callHeaders.get("Authorization")).toBe("Bot test-secret-token");
    });

    it("attaches Content-Type: application/json when body is a string", async () => {
      await discordBotFetch("/channels/123/messages", {
        method: "POST",
        body: JSON.stringify({ content: "test" })
      });
      const callHeaders: Headers = mockFetch.mock.calls[0][1].headers;
      expect(callHeaders.get("Content-Type")).toBe("application/json");
    });

    it("encodes X-Audit-Log-Reason header when auditLogReason is provided", async () => {
      await discordBotFetch("/guilds/123/members/456/roles/789", {
        method: "DELETE",
        auditLogReason: "Test Reason: Role Change"
      });
      const callHeaders: Headers = mockFetch.mock.calls[0][1].headers;
      expect(callHeaders.get("X-Audit-Log-Reason")).toBe(
        encodeURIComponent("Test Reason: Role Change")
      );
    });
  });

  describe("High-Level Helpers", () => {
    it("postDiscordChannelMessage posts sanitized payload", async () => {
      await postDiscordChannelMessage("ch-999", {
        content: "@everyone alert",
        embeds: [{ title: "Alert" }]
      });

      expect(mockFetch).toHaveBeenCalledWith(
        `${DISCORD_API_BASE_URL}/channels/ch-999/messages`,
        expect.objectContaining({
          method: "POST",
          body: expect.stringContaining('"allowed_mentions":{"parse":["users"]}')
        })
      );
    });

    it("createDiscordThread sends thread payload", async () => {
      await createDiscordThread("ch-999", {
        name: "test-thread",
        auto_archive_duration: 1440,
        type: 12
      });

      expect(mockFetch).toHaveBeenCalledWith(
        `${DISCORD_API_BASE_URL}/channels/ch-999/threads`,
        expect.objectContaining({
          method: "POST",
          body: JSON.stringify({
            name: "test-thread",
            auto_archive_duration: 1440,
            type: 12
          })
        })
      );
    });

    it("modifyDiscordChannel sends PATCH payload", async () => {
      await modifyDiscordChannel("th-111", { archived: true, locked: true });

      expect(mockFetch).toHaveBeenCalledWith(
        `${DISCORD_API_BASE_URL}/channels/th-111`,
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({ archived: true, locked: true })
        })
      );
    });

    it("updateDiscordGuildMemberNickname sends PATCH nickname", async () => {
      await updateDiscordGuildMemberNickname("g-1", "u-2", "NewNick");

      expect(mockFetch).toHaveBeenCalledWith(
        `${DISCORD_API_BASE_URL}/guilds/g-1/members/u-2`,
        expect.objectContaining({
          method: "PATCH",
          body: JSON.stringify({ nick: "NewNick" })
        })
      );
    });

    it("getDiscordGuildRoles sends GET", async () => {
      await getDiscordGuildRoles("g-1");

      expect(mockFetch).toHaveBeenCalledWith(
        `${DISCORD_API_BASE_URL}/guilds/g-1/roles`,
        expect.objectContaining({ method: "GET" })
      );
    });

    it("getDiscordGuildMember sends GET", async () => {
      await getDiscordGuildMember("g-1", "u-2");

      expect(mockFetch).toHaveBeenCalledWith(
        `${DISCORD_API_BASE_URL}/guilds/g-1/members/u-2`,
        expect.objectContaining({ method: "GET" })
      );
    });

    it("addDiscordMemberRole and removeDiscordMemberRole send PUT / DELETE", async () => {
      await addDiscordMemberRole("g-1", "u-2", "r-3", "Assigning class");
      expect(mockFetch).toHaveBeenCalledWith(
        `${DISCORD_API_BASE_URL}/guilds/g-1/members/u-2/roles/r-3`,
        expect.objectContaining({
          method: "PUT",
          headers: expect.any(Headers)
        })
      );

      await removeDiscordMemberRole("g-1", "u-2", "r-3", "Removing class");
      expect(mockFetch).toHaveBeenCalledWith(
        `${DISCORD_API_BASE_URL}/guilds/g-1/members/u-2/roles/r-3`,
        expect.objectContaining({
          method: "DELETE",
          headers: expect.any(Headers)
        })
      );
    });
  });
});
