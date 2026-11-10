import crypto from "crypto";

export const OAUTH_STATE_COOKIE_NAME = "lunaris_oauth_state";
export const OAUTH_STATE_TTL_SECONDS = 15 * 60;
export const DISCORD_CALLBACK_PATH = "/api/auth/discord/callback";

const AUTHORITATIVE_OFFICER_RANKS = new Set([
  "guild leader",
  "guild master",
  "officer",
  "leadership"
]);

export type GuildCheckStatus = "ok" | "not_in_guild" | "forbidden" | "unavailable";

export interface GuildMembershipSnapshot {
  status?: GuildCheckStatus;
  inGuild: boolean;
  username?: string;
  roles?: string[];
  isAdmin: boolean;
  isMember?: boolean;
  httpStatus?: number;
  retryAfterSeconds?: number;
  errorReason?: string;
}

export interface RosterMemberSnapshot {
  id?: string | null;
  guild_id?: string | null;
  ign?: unknown;
  discord_id?: unknown;
  discord_name?: unknown;
  main_class?: unknown;
  rank?: unknown;
  status?: unknown;
  main_team_assignment?: unknown;
}

export type AdmissionDenialCode =
  | "discord_unavailable"
  | "not_in_guild"
  | "not_on_roster"
  | "inactive_member"
  | "retired_member"
  | "invalid_roster_data";

export type PortalAdmissionDecision =
  | {
      allowed: true;
      role: "admin" | "member";
      memberStatus: "Active" | "OfficerException";
      resolvedIgn: string;
      mainTeamAssignment: string;
      isOfficerException: boolean;
    }
  | {
      allowed: false;
      code: AdmissionDenialCode;
      redirectErrorCode: string;
      httpStatus: 403 | 503;
      isTemporaryFailure: boolean;
      retryAfterSeconds?: number;
      publicMessage: string;
    };

/**
 * Constant-time string equality check using crypto.timingSafeEqual on UTF-8 byte buffers.
 */
export function timingSafeEqualStrings(a: string, b: string): boolean {
  if (typeof a !== "string" || typeof b !== "string") {
    return false;
  }
  const bufA = Buffer.from(a, "utf8");
  const bufB = Buffer.from(b, "utf8");
  if (bufA.byteLength === 0 || bufA.byteLength !== bufB.byteLength) {
    if (bufA.byteLength > 0) {
      crypto.timingSafeEqual(bufA, bufA);
    }
    return false;
  }
  return crypto.timingSafeEqual(bufA, bufB);
}

function isLoopbackHostname(hostname: string): boolean {
  const normalized = hostname.trim().toLowerCase();
  return normalized === "localhost" || normalized === "127.0.0.1" || normalized === "[::1]";
}

function isPlaceholderConfigValue(raw: string): boolean {
  const lower = raw.trim().toLowerCase();
  return (
    !lower ||
    lower.includes("[ref]") ||
    lower.includes("your_discord") ||
    lower.includes("your_") ||
    lower.includes("placeholder")
  );
}

export const PRODUCTION_DISCORD_GUILD_IDS = new Set(["1313387745241989181"]);
export const PRODUCTION_DISCORD_CLIENT_IDS = new Set(["1556140913510711296"]);
export const PRODUCTION_DISCORD_ROLE_IDS = new Set([
  "1313389172643463209", // Officer
  "1526892371487227924", // Member / RONW
  "1340143822113476650", // ROMC
  "1556145924244377600", // Elite
  "1556145925926428713", // Sub
  "1559808903665946634", // Recruiter / Job Change Reviewer
  "1559809488637268029", // Bot Moderator
  "1527203718595088434", // Legacy officer
  "1533493352043909395", // Legacy officer
  "1556059862348202077"  // Legacy officer
]);
export const PRODUCTION_DOMAINS = [
  "lunaris-guild.online",
  "www.lunaris-guild.online",
  "lunaris-olive.vercel.app"
];

export function isStagingEnvironment(): boolean {
  const env = (process.env.ENVIRONMENT || process.env.APP_ENV || process.env.NEXT_PUBLIC_ENVIRONMENT || "").trim().toLowerCase();
  return env === "staging";
}

export function validateStagingWebConfig(): {
  valid: boolean;
  errors: string[];
} {
  const errors: string[] = [];

  // 1. Guild ID
  const rawGuildId = (process.env.GUILD_ID || "").trim();
  if (!rawGuildId) {
    errors.push("Missing GUILD_ID in staging mode.");
  } else if (!/^[1-9]\d{16,20}$/.test(rawGuildId)) {
    errors.push(`GUILD_ID '${rawGuildId}' is not a valid Discord snowflake.`);
  } else if (PRODUCTION_DISCORD_GUILD_IDS.has(rawGuildId)) {
    errors.push(`GUILD_ID cannot be set to production guild (${rawGuildId}) in staging mode.`);
  }

  // 2. Discord OAuth Client ID
  const clientId = (process.env.DISCORD_CLIENT_ID || "").trim();
  if (!clientId || isPlaceholderConfigValue(clientId)) {
    errors.push("Missing DISCORD_CLIENT_ID in staging mode.");
  } else if (PRODUCTION_DISCORD_CLIENT_IDS.has(clientId)) {
    errors.push("DISCORD_CLIENT_ID cannot be set to production Discord client ID in staging mode.");
  }

  // 3. Discord Client Secret
  const clientSecret = (process.env.DISCORD_CLIENT_SECRET || "").trim();
  if (!clientSecret || isPlaceholderConfigValue(clientSecret)) {
    errors.push("Missing DISCORD_CLIENT_SECRET in staging mode.");
  }

  // 4. App URL / Base URL
  const appUrl = (process.env.NEXT_PUBLIC_APP_URL || "").trim().toLowerCase();
  if (!appUrl) {
    errors.push("Missing NEXT_PUBLIC_APP_URL in staging mode.");
  } else if (PRODUCTION_DOMAINS.some((domain) => appUrl.includes(domain))) {
    errors.push(`NEXT_PUBLIC_APP_URL cannot point to production domain in staging mode: ${appUrl}`);
  }

  // 5. Redirect URI
  const redirectUri = (process.env.DISCORD_REDIRECT_URI || "").trim().toLowerCase();
  if (!redirectUri) {
    errors.push("Missing DISCORD_REDIRECT_URI in staging mode.");
  } else if (PRODUCTION_DOMAINS.some((domain) => redirectUri.includes(domain))) {
    errors.push(`DISCORD_REDIRECT_URI cannot point to production domain in staging mode: ${redirectUri}`);
  }

  // 6. Supabase URL
  const supabaseUrl = (process.env.SUPABASE_URL || process.env.NEXT_PUBLIC_SUPABASE_URL || "").trim().toLowerCase();
  if (!supabaseUrl || isPlaceholderConfigValue(supabaseUrl)) {
    errors.push("Missing or placeholder Supabase URL in staging mode.");
  }

  // 7. Session Secret
  const sessionSecret = (process.env.SESSION_SECRET_KEY || process.env.PORTAL_JWT_SECRET || "").trim();
  if (!sessionSecret || sessionSecret.length < 32 || isPlaceholderConfigValue(sessionSecret)) {
    errors.push("Persistent SESSION_SECRET_KEY (>= 32 chars, non-placeholder) is required in staging mode.");
  }

  return {
    valid: errors.length === 0,
    errors
  };
}

function parseConfiguredUrl(
  rawUrl: string | undefined,
  options?: { requirePath?: string; disallowLoopback?: boolean }
): URL | null {
  if (!rawUrl || typeof rawUrl !== "string") {
    return null;
  }
  const trimmed = rawUrl.trim().replace(/^["']|["']$/g, "");
  if (isPlaceholderConfigValue(trimmed)) {
    return null;
  }

  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
      return null;
    }
    if (parsed.username || parsed.password) {
      return null;
    }
    if (options?.disallowLoopback && isLoopbackHostname(parsed.hostname)) {
      return null;
    }
    if (process.env.NODE_ENV === "production" && !isLoopbackHostname(parsed.hostname) && parsed.protocol !== "https:") {
      return null;
    }
    if (options?.requirePath) {
      if (parsed.pathname !== options.requirePath || parsed.search || parsed.hash) {
        return null;
      }
    }
    return parsed;
  } catch {
    return null;
  }
}

/**
 * Returns the deduplicated allowlist of trusted application origins derived strictly
 * from server/deployment configuration — NEVER from request Host or x-forwarded-host headers.
 */
export function getTrustedAppOrigins(): string[] {
  const isProd = process.env.NODE_ENV === "production";
  const origins: string[] = [];
  const pushUnique = (origin: string) => {
    if (origin && !origins.includes(origin)) {
      if (isStagingEnvironment() && PRODUCTION_DOMAINS.some((domain) => origin.toLowerCase().includes(domain))) {
        return;
      }
      origins.push(origin);
      if (origin === "https://lunaris-guild.online" && !origins.includes("https://www.lunaris-guild.online")) {
        origins.push("https://www.lunaris-guild.online");
      } else if (origin === "https://www.lunaris-guild.online" && !origins.includes("https://lunaris-guild.online")) {
        origins.push("https://lunaris-guild.online");
      }
    }
  };

  const appUrl = parseConfiguredUrl(process.env.NEXT_PUBLIC_APP_URL, {
    disallowLoopback: isProd
  });
  if (appUrl) {
    pushUnique(appUrl.origin);
  }

  const redirectUrl = parseConfiguredUrl(process.env.DISCORD_REDIRECT_URI, {
    requirePath: DISCORD_CALLBACK_PATH,
    disallowLoopback: isProd
  });
  if (redirectUrl) {
    pushUnique(redirectUrl.origin);
  }

  for (const vercelHost of [
    process.env.VERCEL_PROJECT_PRODUCTION_URL,
    process.env.VERCEL_URL
  ]) {
    if (vercelHost && typeof vercelHost === "string") {
      const cleanHost = vercelHost.trim().replace(/^https?:\/\//i, "").replace(/\/.*$/, "");
      if (cleanHost && !isPlaceholderConfigValue(cleanHost)) {
        const parsedVercel = parseConfiguredUrl(`https://${cleanHost}`, {
          disallowLoopback: isProd
        });
        if (parsedVercel) {
          pushUnique(parsedVercel.origin);
        }
      }
    }
  }

  return origins;
}

/**
 * Resolves a trusted base origin for redirects without trusting attacker-controlled
 * Host or X-Forwarded-Host headers.
 */
export function resolveTrustedAppOrigin(req?: Request): string {
  const isProd = process.env.NODE_ENV === "production";
  const trustedOrigins = getTrustedAppOrigins();

  if (req?.url) {
    try {
      const reqUrl = new URL(req.url);
      if (trustedOrigins.includes(reqUrl.origin)) {
        return reqUrl.origin;
      }
      if (
        !isProd &&
        trustedOrigins.length === 0 &&
        (reqUrl.protocol === "http:" || reqUrl.protocol === "https:") &&
        isLoopbackHostname(reqUrl.hostname)
      ) {
        return reqUrl.origin;
      }
    } catch {
      // Ignore malformed request URL and fall back to trusted configuration
    }
  }

  if (trustedOrigins.length > 0) {
    return trustedOrigins[0];
  }

  if (!isProd) {
    return "http://localhost:3000";
  }

  throw new Error(
    "CRITICAL SECURITY ERROR: NEXT_PUBLIC_APP_URL or DISCORD_REDIRECT_URI must be configured in production."
  );
}

/**
 * Resolves the canonical Discord OAuth2 callback redirect_uri strictly from trusted configuration.
 */
export function resolveTrustedDiscordRedirectUri(req?: Request): string {
  const isProd = process.env.NODE_ENV === "production";
  const explicitRedirect = parseConfiguredUrl(process.env.DISCORD_REDIRECT_URI, {
    requirePath: DISCORD_CALLBACK_PATH,
    disallowLoopback: isProd
  });
  if (explicitRedirect) {
    if (isStagingEnvironment() && PRODUCTION_DOMAINS.some((domain) => explicitRedirect.origin.toLowerCase().includes(domain))) {
      throw new Error("CRITICAL SECURITY ERROR: Staging redirect URI cannot point to production domain.");
    }
    return `${explicitRedirect.origin}${DISCORD_CALLBACK_PATH}`;
  }
  const origin = resolveTrustedAppOrigin(req);
  if (isStagingEnvironment() && PRODUCTION_DOMAINS.some((domain) => origin.toLowerCase().includes(domain))) {
    throw new Error("CRITICAL SECURITY ERROR: Staging origin cannot point to production domain.");
  }
  return `${origin}${DISCORD_CALLBACK_PATH}`;
}

/**
 * Validates that a candidate OAuth redirectUri exactly matches a trusted origin + callback path.
 */
export function isTrustedDiscordRedirectUri(
  candidateUri: unknown,
  expectedRedirectUri?: string
): boolean {
  if (typeof candidateUri !== "string" || !candidateUri.trim()) {
    return false;
  }
  const isProd = process.env.NODE_ENV === "production";
  const parsed = parseConfiguredUrl(candidateUri, {
    requirePath: DISCORD_CALLBACK_PATH,
    disallowLoopback: isProd
  });
  if (!parsed) {
    return false;
  }

  const normalizedCandidate = `${parsed.origin}${DISCORD_CALLBACK_PATH}`;
  if (expectedRedirectUri) {
    return timingSafeEqualStrings(normalizedCandidate, expectedRedirectUri);
  }

  const trustedOrigins = getTrustedAppOrigins();
  if (trustedOrigins.length > 0) {
    return trustedOrigins.includes(parsed.origin);
  }

  return !isProd && isLoopbackHostname(parsed.hostname);
}

/**
 * Validates optional post-login relative redirect paths to block open redirects
 * (e.g. https://evil.com, //evil.com, /\evil.com, javascript:, control chars).
 */
export function sanitizePostAuthRedirectPath(
  rawPath: string | null | undefined
): { valid: boolean; path: string } {
  if (rawPath === null || rawPath === undefined || rawPath === "") {
    return { valid: true, path: "/" };
  }
  if (typeof rawPath !== "string" || rawPath.length > 512) {
    return { valid: false, path: "/" };
  }
  if (/[\x00-\x1f\x7f\\]/.test(rawPath)) {
    return { valid: false, path: "/" };
  }
  if (!rawPath.startsWith("/") || rawPath.startsWith("//")) {
    return { valid: false, path: "/" };
  }

  try {
    const resolved = new URL(rawPath, "https://lunaris.internal");
    if (resolved.origin !== "https://lunaris.internal" || !resolved.pathname.startsWith("/")) {
      return { valid: false, path: "/" };
    }
    return { valid: true, path: `${resolved.pathname}${resolved.search}${resolved.hash}` };
  } catch {
    return { valid: false, path: "/" };
  }
}

export function isSecureOrigin(origin: string): boolean {
  if (process.env.NODE_ENV === "production") {
    return true;
  }
  return origin.startsWith("https://");
}

export function isSecureCookieRequest(req?: Request): boolean {
  if (process.env.NODE_ENV === "production") {
    return true;
  }
  try {
    const origin = resolveTrustedAppOrigin(req);
    return isSecureOrigin(origin);
  } catch {
    return false;
  }
}

export function buildOAuthStateCookieOptions(secure: boolean, maxAgeSeconds: number) {
  return {
    httpOnly: true as const,
    secure,
    sameSite: "lax" as const,
    path: "/",
    maxAge: maxAgeSeconds,
    ...(maxAgeSeconds <= 0 ? { expires: new Date(0) } : {})
  };
}

export function isAuthoritativeRosterOfficerRank(rank: unknown): boolean {
  if (typeof rank !== "string") {
    return false;
  }
  const normalized = rank.trim().toLowerCase();
  return AUTHORITATIVE_OFFICER_RANKS.has(normalized);
}

/**
 * Centralized, typed guild & roster admission evaluator enforced identically across
 * Discord OAuth, password login, registration, 6-digit PIN, and 1-click magic token flows.
 *
 * Rules:
 * 1. Discord API 429 / 5xx / timeout / unavailable -> 503 temporary failure (no session, no OTP burn).
 * 2. Confirmed non-guild member (inGuild === false) -> 403 not_in_guild across all flows.
 * 3. Officer exception to Inactive / Retired / Unlisted combat-roster gates requires
 *    LIVE server-verified Discord Officer membership (guildCheck.inGuild && guildCheck.isAdmin).
 *    Stale database role columns, inactive/retired rank strings, or client-submitted claims
 *    NEVER grant an officer exception.
 * 4. Non-officers must exist on public.members with valid structural fields and status === 'Active'.
 *    'Inactive' and 'Retired' statuses are distinguished explicitly.
 */
export type PortalRoleSource =
  | "owner"
  | "superadmin"
  | "manual_admin"
  | "manual_revoked"
  | "discord_officer"
  | "roster_member";

export function normalizeRoleOverride(raw: unknown): "admin" | "member" | null {
  if (typeof raw !== "string") {
    return null;
  }
  const clean = raw.trim().toLowerCase();
  if (clean === "admin" || clean === "member") {
    return clean;
  }
  return null;
}

export function resolveEffectivePortalRole(params: {
  isGodAdmin: boolean;
  dbRole?: string | null;
  roleOverride?: unknown;
  admissionRole: "admin" | "member";
  isOfficerException?: boolean;
}): {
  effectiveRole: "superadmin" | "admin" | "member";
  roleSource: PortalRoleSource;
} {
  if (params.isGodAdmin) {
    return { effectiveRole: "superadmin", roleSource: "owner" };
  }
  if (params.dbRole === "superadmin") {
    return { effectiveRole: "superadmin", roleSource: "superadmin" };
  }
  const normalizedOverride = normalizeRoleOverride(params.roleOverride);
  if (normalizedOverride === "member") {
    return { effectiveRole: "member", roleSource: "manual_revoked" };
  }
  if (normalizedOverride === "admin") {
    return { effectiveRole: "admin", roleSource: "manual_admin" };
  }
  if (params.isOfficerException || params.admissionRole === "admin") {
    return { effectiveRole: "admin", roleSource: "discord_officer" };
  }
  return { effectiveRole: "member", roleSource: "roster_member" };
}

export function evaluatePortalAdmission(params: {
  guildCheck: GuildMembershipSnapshot | null | undefined;
  member: RosterMemberSnapshot | null | undefined;
  fallbackOfficerIgn?: string | null;
  serverVerifiedRole?: string | null;
  roleOverride?: "admin" | "member" | string | null;
}): PortalAdmissionDecision {
  const { guildCheck, member, fallbackOfficerIgn, serverVerifiedRole, roleOverride } = params;
  const normalizedOverride = normalizeRoleOverride(roleOverride);
  const isManuallyRevoked = normalizedOverride === "member";

  const isServerAdmin =
    !isManuallyRevoked &&
    (serverVerifiedRole === "admin" ||
      serverVerifiedRole === "superadmin" ||
      serverVerifiedRole === "godadmin" ||
      normalizedOverride === "admin");
  const isLiveDiscordOfficer =
    !isManuallyRevoked && guildCheck?.inGuild === true && guildCheck?.isAdmin === true;
  const isAuthorizedAdmin = isLiveDiscordOfficer || isServerAdmin;

  // Unlisted administrator without a public.members roster row (e.g. portal admin accounts like meowi)
  if ((member === null || member === undefined) && isAuthorizedAdmin) {
    const candidateIgn =
      (typeof fallbackOfficerIgn === "string" && fallbackOfficerIgn.trim()) ||
      (typeof guildCheck?.username === "string" && guildCheck.username.trim()) ||
      "Admin";
    if (!candidateIgn || candidateIgn.length > 64) {
      return {
        allowed: false,
        code: "invalid_roster_data",
        redirectErrorCode: "invalid_roster_data",
        httpStatus: 403,
        isTemporaryFailure: false,
        publicMessage:
          "Access Denied: Unable to resolve a valid officer profile identifier."
      };
    }
    return {
      allowed: true,
      role: "admin",
      memberStatus: "OfficerException",
      resolvedIgn: candidateIgn,
      mainTeamAssignment: "Command",
      isOfficerException: true
    };
  }

  if (!guildCheck || typeof guildCheck !== "object") {
    return {
      allowed: false,
      code: "discord_unavailable",
      redirectErrorCode: "discord_unavailable",
      httpStatus: 503,
      isTemporaryFailure: true,
      publicMessage:
        "Discord membership verification is temporarily unavailable. Please wait a moment and try again."
    };
  }

  let effectiveGuildStatus: GuildCheckStatus;
  if (guildCheck.status === "unavailable") {
    effectiveGuildStatus = "unavailable";
  } else if (guildCheck.status === "forbidden") {
    effectiveGuildStatus = "forbidden";
  } else if (guildCheck.status === "not_in_guild") {
    effectiveGuildStatus = "not_in_guild";
  } else {
    effectiveGuildStatus = guildCheck.inGuild === true ? "ok" : "not_in_guild";
  }

  if (effectiveGuildStatus === "unavailable") {
    return {
      allowed: false,
      code: "discord_unavailable",
      redirectErrorCode: "discord_unavailable",
      httpStatus: 503,
      isTemporaryFailure: true,
      retryAfterSeconds: guildCheck.retryAfterSeconds,
      publicMessage:
        "Discord membership verification is temporarily unavailable. Please wait a moment and try again."
    };
  }

  if (effectiveGuildStatus === "not_in_guild" || effectiveGuildStatus === "forbidden") {
    return {
      allowed: false,
      code: "not_in_guild",
      redirectErrorCode: "not_in_guild",
      httpStatus: 403,
      isTemporaryFailure: false,
      publicMessage:
        "Access Denied: You must be an active member of the Lunaris Discord server to sign in."
    };
  }

  // Unlisted ordinary account on public.members
  if (member === null || member === undefined) {
    return {
      allowed: false,
      code: "not_on_roster",
      redirectErrorCode: "access_denied_not_on_roster",
      httpStatus: 403,
      isTemporaryFailure: false,
      publicMessage:
        "Access Denied: Your account is not registered on the Lunaris guild roster."
    };
  }

  // Validate structural integrity of the roster record
  if (typeof member !== "object") {
    return {
      allowed: false,
      code: "invalid_roster_data",
      redirectErrorCode: "invalid_roster_data",
      httpStatus: 403,
      isTemporaryFailure: false,
      publicMessage:
        "Access Denied: Your guild roster record could not be validated. Please contact an Officer."
    };
  }

  const rawIgn = typeof member.ign === "string" ? member.ign.trim() : "";
  const rawStatus = typeof member.status === "string" ? member.status.trim() : "";
  const normalizedStatus = rawStatus.toLowerCase();

  if (
    !rawIgn ||
    rawIgn.length > 64 ||
    (normalizedStatus !== "active" &&
      normalizedStatus !== "inactive" &&
      normalizedStatus !== "retired") ||
    (member.rank !== null && member.rank !== undefined && typeof member.rank !== "string") ||
    (member.main_team_assignment !== null &&
      member.main_team_assignment !== undefined &&
      typeof member.main_team_assignment !== "string")
  ) {
    return {
      allowed: false,
      code: "invalid_roster_data",
      redirectErrorCode: "invalid_roster_data",
      httpStatus: 403,
      isTemporaryFailure: false,
      publicMessage:
        "Access Denied: Your guild roster record is incomplete or invalid. Please contact an Officer."
    };
  }

  const resolvedTeam =
    typeof member.main_team_assignment === "string" && member.main_team_assignment.trim()
      ? member.main_team_assignment.trim()
      : isLiveDiscordOfficer
        ? "Command"
        : "Bench";

  if (normalizedStatus === "inactive") {
    if (isLiveDiscordOfficer) {
      return {
        allowed: true,
        role: "admin",
        memberStatus: "OfficerException",
        resolvedIgn: rawIgn,
        mainTeamAssignment: resolvedTeam,
        isOfficerException: true
      };
    }
    return {
      allowed: false,
      code: "inactive_member",
      redirectErrorCode: "access_denied_inactive_roster_member",
      httpStatus: 403,
      isTemporaryFailure: false,
      publicMessage:
        "Access Denied: Your account is marked as Inactive on the guild roster. Inactive members cannot access the portal."
    };
  }

  if (normalizedStatus === "retired") {
    if (isLiveDiscordOfficer) {
      return {
        allowed: true,
        role: "admin",
        memberStatus: "OfficerException",
        resolvedIgn: rawIgn,
        mainTeamAssignment: resolvedTeam,
        isOfficerException: true
      };
    }
    return {
      allowed: false,
      code: "retired_member",
      redirectErrorCode: "access_denied_retired_roster_member",
      httpStatus: 403,
      isTemporaryFailure: false,
      publicMessage:
        "Access Denied: Your account is marked as Retired on the guild roster. Retired members cannot access the portal."
    };
  }

  // normalizedStatus === "active"
  // Live Discord Officer role membership is the sole authority for admin privilege;
  // stale roster rank (e.g., rank='Officer' after Discord demotion) must never retain admin access (B04-F03).
  const effectiveRole: "admin" | "member" = isLiveDiscordOfficer ? "admin" : "member";

  return {
    allowed: true,
    role: effectiveRole,
    memberStatus: "Active",
    resolvedIgn: rawIgn,
    mainTeamAssignment: resolvedTeam,
    isOfficerException: false
  };
}

/**
 * Escapes PostgreSQL LIKE/ILIKE wildcard characters (%, _) and the default escape character (\)
 * so pattern-based lookups execute as literal case-insensitive comparisons (B01-F05).
 */
export function escapeIlikePattern(raw: string): string {
  if (typeof raw !== "string") {
    return "";
  }
  return raw.replace(/[\\%_]/g, "\\$&");
}

/**
 * Sanitizes a user-supplied identifier for safe interpolation inside a PostgREST `.or(...)` filter
 * by stripping PostgREST syntax delimiters (`,`, `(`, `)`, `*`, quotes, control chars) and escaping
 * SQL ILIKE wildcards (`\`, `%`, `_`).
 */
export function sanitizePostgrestFilterLiteral(raw: string): string {
  if (typeof raw !== "string") {
    return "";
  }
  const stripped = raw.replace(/[\x00-\x1f\x7f,()*'"]/g, "").trim();
  if (!stripped) {
    return "";
  }
  return escapeIlikePattern(stripped);
}

/**
 * Normalizes an identity string (IGN, username, or handle) for exact case-insensitive comparison.
 */
export function normalizeIdentityValue(raw: unknown): string {
  if (typeof raw !== "string") {
    return "";
  }
  return raw.trim().toLowerCase();
}

/**
 * Verifies that two identity strings match exactly (case-insensitively) after trimming,
 * rejecting empty strings and wildcard/substring false positives (e.g. `a_b` vs `axb`).
 */
export function isExactCaseInsensitiveMatch(a: unknown, b: unknown): boolean {
  const normA = normalizeIdentityValue(a);
  const normB = normalizeIdentityValue(b);
  return normA.length > 0 && normA === normB;
}

/**
 * Returns true when both `recordDiscordId` and `expectedDiscordId` are non-empty and
 * refer to DIFFERENT Discord users (preventing cross-account overwrites or profile leakage).
 */
export function hasConflictingDiscordId(
  recordDiscordId: unknown,
  expectedDiscordId: unknown
): boolean {
  const rec = typeof recordDiscordId === "string" ? recordDiscordId.trim() : "";
  const exp = typeof expectedDiscordId === "string" ? expectedDiscordId.trim() : "";
  if (!rec || !exp) {
    return false;
  }
  return rec !== exp;
}

/**
 * Validates whether a roster member record can be bound to or accessed by `incomingDiscordId`.
 * By default (`allowUnbound = false`), requires the roster record to already be bound to the exact
 * same `incomingDiscordId`. Even when `allowUnbound = true` (e.g. legacy fallback), it NEVER allows
 * binding or access if the roster record is already bound to a different `discord_id`.
 */
export function canBindDiscordIdentityToMember(
  memberRecord: { discord_id?: unknown } | null | undefined,
  incomingDiscordId: unknown,
  options?: { allowUnbound?: boolean }
): boolean {
  if (!memberRecord || typeof memberRecord !== "object") {
    return false;
  }
  const incoming = typeof incomingDiscordId === "string" ? incomingDiscordId.trim() : "";
  if (!incoming) {
    return false;
  }
  const existing = typeof memberRecord.discord_id === "string" ? memberRecord.discord_id.trim() : "";
  if (!existing) {
    return options?.allowUnbound === true;
  }
  return existing === incoming;
}

export interface ResolvedMemberLookupResult<T = Record<string, any>> {
  member: T | null;
  conflict: boolean;
  ambiguous: boolean;
  error: any | null;
}

export async function runSingleRowQuery(
  queryWithFilter: any
): Promise<{ data: any; error: any; ambiguous: boolean }> {
  if (!queryWithFilter) {
    return { data: null, error: null, ambiguous: false };
  }
  if (typeof queryWithFilter.limit === "function") {
    const limited = queryWithFilter.limit(2);
    if (limited && typeof limited.maybeSingle === "function") {
      const res = await limited.maybeSingle();
      if (res?.error?.code === "PGRST116") {
        return { data: null, error: res.error, ambiguous: true };
      }
      return { data: res?.data ?? null, error: res?.error ?? null, ambiguous: false };
    }
    const res = await limited;
    if (Array.isArray(res?.data)) {
      if (res.data.length > 1) {
        return { data: null, error: null, ambiguous: true };
      }
      return { data: res.data[0] ?? null, error: res?.error ?? null, ambiguous: false };
    }
    return { data: res?.data ?? null, error: res?.error ?? null, ambiguous: false };
  }
  if (typeof queryWithFilter.maybeSingle === "function") {
    const res = await queryWithFilter.maybeSingle();
    if (res?.error?.code === "PGRST116") {
      return { data: null, error: res.error, ambiguous: true };
    }
    return { data: res?.data ?? null, error: res?.error ?? null, ambiguous: false };
  }
  if (typeof queryWithFilter.single === "function") {
    const res = await queryWithFilter.single();
    return { data: res?.data ?? null, error: res?.error ?? null, ambiguous: false };
  }
  const res = await queryWithFilter;
  return { data: res?.data ?? null, error: res?.error ?? null, ambiguous: false };
}

/**
 * Resolves a member record from `public.members` for an authenticated session user,
 * prioritizing immutable `discordId` (`eq("discord_id", ...)`), escaping `%`, `_`, and `\`
 * on any `ign` fallback, requiring an unambiguous single-row exact match, and rejecting
 * any record whose `discord_id` belongs to a different user (B01-F05).
 */
export async function resolveAuthenticatedMemberRecord<
  T extends Record<string, any> = Record<string, any>
>(params: {
  supabaseClient: any;
  selectColumns: string;
  sessionUser: { ign?: string | null; discordId?: string | null };
}): Promise<ResolvedMemberLookupResult<T>> {
  const { supabaseClient, selectColumns, sessionUser } = params;
  if (!supabaseClient || !sessionUser) {
    return { member: null, conflict: false, ambiguous: false, error: null };
  }

  const cleanDiscordId =
    typeof sessionUser.discordId === "string" ? sessionUser.discordId.trim() : "";
  const cleanIgn = typeof sessionUser.ign === "string" ? sessionUser.ign.trim() : "";

  const normalizedCols = /\bdiscord_id\b/.test(selectColumns)
    ? selectColumns
    : `${selectColumns}, discord_id`;

  // 1. Primary authoritative lookup by immutable discord_id
  if (cleanDiscordId) {
    const baseSelect = supabaseClient.from("members").select(normalizedCols);
    if (baseSelect && typeof baseSelect.eq === "function") {
      const byDiscord = await runSingleRowQuery(baseSelect.eq("discord_id", cleanDiscordId));
      if (byDiscord.ambiguous) {
        return { member: null, conflict: false, ambiguous: true, error: byDiscord.error };
      }
      if (byDiscord.error) {
        return { member: null, conflict: false, ambiguous: false, error: byDiscord.error };
      }
      if (byDiscord.data) {
        if (hasConflictingDiscordId(byDiscord.data.discord_id, cleanDiscordId)) {
          return { member: null, conflict: true, ambiguous: false, error: null };
        }
        return { member: byDiscord.data as T, conflict: false, ambiguous: false, error: null };
      }
    }
  }

  // 2. Controlled fallback by escaped literal IGN (only if unbound or matching discord_id)
  if (cleanIgn) {
    const escapedIgn = escapeIlikePattern(cleanIgn);
    const baseSelect = supabaseClient.from("members").select(normalizedCols);
    if (baseSelect && typeof baseSelect.ilike === "function") {
      const byIgn = await runSingleRowQuery(baseSelect.ilike("ign", escapedIgn));
      if (byIgn.ambiguous) {
        return { member: null, conflict: false, ambiguous: true, error: byIgn.error };
      }
      if (byIgn.error) {
        return { member: null, conflict: false, ambiguous: false, error: byIgn.error };
      }
      if (byIgn.data) {
        if (
          byIgn.data.ign !== undefined &&
          !isExactCaseInsensitiveMatch(byIgn.data.ign, cleanIgn)
        ) {
          return { member: null, conflict: false, ambiguous: false, error: null };
        }
        const rowDiscordId =
          typeof byIgn.data.discord_id === "string" ? byIgn.data.discord_id.trim() : "";
        if (cleanDiscordId) {
          if (hasConflictingDiscordId(rowDiscordId, cleanDiscordId)) {
            return { member: null, conflict: true, ambiguous: false, error: null };
          }
        } else if (rowDiscordId) {
          // A session without discordId must not claim a roster row already bound to a discord_id
          return { member: null, conflict: true, ambiguous: false, error: null };
        }
        return { member: byIgn.data as T, conflict: false, ambiguous: false, error: null };
      }
    }
  }

  return { member: null, conflict: false, ambiguous: false, error: null };
}

