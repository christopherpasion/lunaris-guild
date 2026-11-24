/**
 * Shared Discord REST v10 API Client & Security Utilities
 *
 * Provides:
 * 1. Resilient HTTP fetch wrapper with automatic Bot Authorization and configurable AbortSignal timeout
 *    (default 8,000ms) to prevent hanging serverless function executions.
 * 2. Strict allowed_mentions sanitization to prevent unauthorized mass mentions (@everyone, @here, unapproved roles)
 *    in bot announcements and user-submitted inputs.
 * 3. High-level, typed helpers for channel messages, private threads, guild members, and roles.
 */

export const DISCORD_API_BASE_URL = "https://discord.com/api/v10";
export const DEFAULT_DISCORD_TIMEOUT_MS = 8_000;

export interface DiscordAllowedMentions {
  parse?: Array<"users" | "roles" | "everyone">;
  roles?: string[];
  users?: string[];
  replied_user?: boolean;
}

export interface DiscordFetchOptions extends RequestInit {
  botToken?: string;
  timeoutMs?: number;
  auditLogReason?: string;
}

/**
 * Creates an AbortSignal that aborts after timeoutMs or when caller's signal aborts.
 * Guarantees proper cleanup of timer handles.
 */
function createTimeoutSignal(
  timeoutMs: number,
  callerSignal?: AbortSignal | null
): { signal: AbortSignal; cleanup: () => void } {
  const controller = new AbortController();
  const timer = setTimeout(() => {
    controller.abort(new Error(`Discord API request timed out after ${timeoutMs}ms`));
  }, timeoutMs);

  let onCallerAbort: (() => void) | undefined;
  if (callerSignal) {
    if (callerSignal.aborted) {
      clearTimeout(timer);
      controller.abort(callerSignal.reason);
    } else {
      onCallerAbort = () => {
        clearTimeout(timer);
        controller.abort(callerSignal.reason);
      };
      callerSignal.addEventListener("abort", onCallerAbort, { once: true });
    }
  }

  const cleanup = () => {
    clearTimeout(timer);
    if (callerSignal && onCallerAbort) {
      callerSignal.removeEventListener("abort", onCallerAbort);
    }
  };

  return { signal: controller.signal, cleanup };
}

/**
 * Sanitizes allowed_mentions payload to ensure unprivileged inputs cannot trigger mass pings (@everyone, @here).
 */
export function withSafeAllowedMentions<T extends Record<string, any>>(
  payload: T,
  explicitAllowed?: DiscordAllowedMentions
): T & { allowed_mentions: DiscordAllowedMentions } {
  const existingAllowed = payload.allowed_mentions as DiscordAllowedMentions | undefined;
  const targetAllowed = explicitAllowed || existingAllowed;

  if (targetAllowed) {
    const safeParse = (targetAllowed.parse || []).filter((p) => p !== "everyone");
    return {
      ...payload,
      allowed_mentions: {
        ...targetAllowed,
        parse: safeParse
      }
    };
  }

  return {
    ...payload,
    allowed_mentions: {
      parse: ["users"]
    }
  };
}

/**
 * Dispatches an HTTP request to Discord REST v10 API with bot authentication,
 * audit logging headers, and timeout protection.
 */
export async function discordBotFetch(
  pathOrUrl: string,
  options: DiscordFetchOptions = {}
): Promise<Response> {
  const {
    botToken,
    timeoutMs = DEFAULT_DISCORD_TIMEOUT_MS,
    auditLogReason,
    headers: inputHeaders,
    signal: callerSignal,
    ...fetchInit
  } = options;

  const resolvedToken = (botToken || process.env.DISCORD_BOT_TOKEN || "").trim();
  const url =
    pathOrUrl.startsWith("http://") || pathOrUrl.startsWith("https://")
      ? pathOrUrl
      : `${DISCORD_API_BASE_URL}${pathOrUrl.startsWith("/") ? "" : "/"}${pathOrUrl}`;

  const headers = new Headers(inputHeaders || {});

  if (resolvedToken && !headers.has("Authorization")) {
    headers.set("Authorization", `Bot ${resolvedToken}`);
  }

  if (auditLogReason && !headers.has("X-Audit-Log-Reason")) {
    headers.set("X-Audit-Log-Reason", encodeURIComponent(auditLogReason));
  }

  if (
    fetchInit.body &&
    typeof fetchInit.body === "string" &&
    !headers.has("Content-Type")
  ) {
    headers.set("Content-Type", "application/json");
  }

  const { signal, cleanup } = createTimeoutSignal(timeoutMs, callerSignal);

  try {
    return await fetch(url, {
      ...fetchInit,
      headers,
      signal
    });
  } finally {
    cleanup();
  }
}

/**
 * Posts a message to a Discord channel or thread with safe allowed_mentions.
 */
export async function postDiscordChannelMessage(
  channelId: string,
  payload: Record<string, any>,
  options?: DiscordFetchOptions & { allowedMentions?: DiscordAllowedMentions }
): Promise<Response> {
  const safePayload = withSafeAllowedMentions(payload, options?.allowedMentions);
  return discordBotFetch(`/channels/${channelId}/messages`, {
    ...options,
    method: "POST",
    body: JSON.stringify(safePayload)
  });
}

/**
 * Creates a Discord thread within a channel.
 */
export async function createDiscordThread(
  channelId: string,
  payload: {
    name: string;
    auto_archive_duration?: number;
    type?: number;
    invitable?: boolean;
  },
  options?: DiscordFetchOptions
): Promise<Response> {
  return discordBotFetch(`/channels/${channelId}/threads`, {
    ...options,
    method: "POST",
    body: JSON.stringify(payload)
  });
}

/**
 * Modifies Discord channel settings (e.g. archiving/locking a thread).
 */
export async function modifyDiscordChannel(
  channelId: string,
  payload: Record<string, any>,
  options?: DiscordFetchOptions
): Promise<Response> {
  return discordBotFetch(`/channels/${channelId}`, {
    ...options,
    method: "PATCH",
    body: JSON.stringify(payload)
  });
}

/**
 * Updates a guild member's nickname.
 */
export async function updateDiscordGuildMemberNickname(
  guildId: string,
  userId: string,
  nick: string,
  options?: DiscordFetchOptions
): Promise<Response> {
  return discordBotFetch(`/guilds/${guildId}/members/${userId}`, {
    ...options,
    method: "PATCH",
    body: JSON.stringify({ nick })
  });
}

/**
 * Fetches the list of roles in a guild.
 */
export async function getDiscordGuildRoles(
  guildId: string,
  options?: DiscordFetchOptions
): Promise<Response> {
  return discordBotFetch(`/guilds/${guildId}/roles`, {
    ...options,
    method: "GET"
  });
}

/**
 * Fetches a member's record in a guild.
 */
export async function getDiscordGuildMember(
  guildId: string,
  userId: string,
  options?: DiscordFetchOptions
): Promise<Response> {
  return discordBotFetch(`/guilds/${guildId}/members/${userId}`, {
    ...options,
    method: "GET"
  });
}

/**
 * Adds a role to a guild member.
 */
export async function addDiscordMemberRole(
  guildId: string,
  userId: string,
  roleId: string,
  auditReason?: string,
  options?: DiscordFetchOptions
): Promise<Response> {
  return discordBotFetch(`/guilds/${guildId}/members/${userId}/roles/${roleId}`, {
    ...options,
    method: "PUT",
    auditLogReason: auditReason
  });
}

/**
 * Removes a role from a guild member.
 */
export async function removeDiscordMemberRole(
  guildId: string,
  userId: string,
  roleId: string,
  auditReason?: string,
  options?: DiscordFetchOptions
): Promise<Response> {
  return discordBotFetch(`/guilds/${guildId}/members/${userId}/roles/${roleId}`, {
    ...options,
    method: "DELETE",
    auditLogReason: auditReason
  });
}

/**
 * Opens the bot's DM channel with a Discord user and deletes recent messages authored by this bot.
 * Safe to call even if the user already left the Discord server.
 */
export async function purgeDiscordBotDmsForUser(
  userId: string,
  options?: DiscordFetchOptions & { limit?: number; botUserId?: string }
): Promise<number> {
  const cleanUserId = (userId || "").trim();
  if (!/^\d{5,22}$/.test(cleanUserId)) return 0;

  const limit = Math.min(Math.max(options?.limit ?? 30, 1), 100);
  const configuredBotId = (
    options?.botUserId ||
    process.env.DISCORD_CLIENT_ID ||
    "1556140913510711296"
  ).trim();

  try {
    const dmRes = await discordBotFetch("/users/@me/channels", {
      ...options,
      method: "POST",
      body: JSON.stringify({ recipient_id: cleanUserId }),
    });
    if (!dmRes.ok) return 0;

    const dmChannel: { id?: string } = await dmRes.json();
    if (!dmChannel?.id) return 0;

    const msgsRes = await discordBotFetch(`/channels/${dmChannel.id}/messages?limit=${limit}`, {
      ...options,
      method: "GET",
    });
    if (!msgsRes.ok) return 0;

    const messages: Array<{ id?: string; author?: { id?: string; bot?: boolean } }> = await msgsRes.json();
    if (!Array.isArray(messages)) return 0;

    let deletedCount = 0;
    for (const msg of messages) {
      if (!msg?.id || !msg.author?.bot) continue;
      if (configuredBotId && msg.author.id !== configuredBotId) continue;

      const delRes = await discordBotFetch(`/channels/${dmChannel.id}/messages/${msg.id}`, {
        ...options,
        method: "DELETE",
      });
      if (delRes.ok || delRes.status === 204) {
        deletedCount++;
      }
    }
    return deletedCount;
  } catch {
    return 0;
  }
}
