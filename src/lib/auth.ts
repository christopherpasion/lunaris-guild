import crypto from "crypto";
import bcrypt from "bcryptjs";
import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import {
  DISCORD_CALLBACK_PATH,
  OAUTH_STATE_COOKIE_NAME,
  OAUTH_STATE_TTL_SECONDS,
  PRODUCTION_DISCORD_GUILD_IDS,
  PRODUCTION_DISCORD_ROLE_IDS,
  GuildCheckStatus,
  GuildMembershipSnapshot,
  RosterMemberSnapshot,
  AdmissionDenialCode,
  PortalAdmissionDecision,
  PortalRoleSource,
  ResolvedMemberLookupResult,
  buildOAuthStateCookieOptions,
  canBindDiscordIdentityToMember,
  escapeIlikePattern,
  evaluatePortalAdmission,
  getTrustedAppOrigins,
  hasConflictingDiscordId,
  isAuthoritativeRosterOfficerRank,
  isExactCaseInsensitiveMatch,
  isSecureCookieRequest,
  isSecureOrigin,
  isStagingEnvironment,
  isTrustedDiscordRedirectUri,
  normalizeIdentityValue,
  normalizeRoleOverride,
  resolveAuthenticatedMemberRecord,
  resolveEffectivePortalRole,
  resolveTrustedAppOrigin,
  resolveTrustedDiscordRedirectUri,
  runSingleRowQuery,
  sanitizePostAuthRedirectPath,
  sanitizePostgrestFilterLiteral,
  timingSafeEqualStrings
} from "@/src/lib/auth-policy";

export type PortalRole = "superadmin" | "admin" | "member";

export interface AuthUser {
  id: string;
  username: string;
  ign: string;
  discordId: string;
  discordName: string;
  role: PortalRole;
  guildId?: string;
  canManageAdmins?: boolean;
  avatarUrl?: string;
  mainTeamAssignment?: string;
  sessionVersion?: number;
  jti?: string;
  iat?: number;
}

import {
  GODADMIN_ACCOUNT_ID,
  GODADMIN_USERNAME,
  isGodAdminAccount,
} from "./godadmin";
export {
  GODADMIN_ACCOUNT_ID,
  GODADMIN_USERNAME,
  isGodAdminAccount,
};

export function isAtLeastAdmin(role: unknown): boolean {
  return role === "admin" || role === "superadmin" || role === "godadmin";
}

export function isAtLeastSuperAdmin(role: unknown): boolean {
  return role === "superadmin" || role === "godadmin";
}

const SESSION_COOKIE_NAME = "lunaris_session";
const DEFAULT_GUILD_ID = "1313387745241989181";
const DISCORD_API_TIMEOUT_MS = 8000;
const MAX_CONSUMED_OAUTH_NONCES = 4096;
const OAUTH_FUTURE_SKEW_TOLERANCE_SECONDS = 60;
const MAX_REVOKED_SESSION_TOKENS = 8192;
const MAX_ACCOUNT_VERSION_FLOORS = 8192;
const MAX_GUILD_REVALIDATION_CACHE = 2048;
const MAX_GUILD_CACHE_TTL_MS = 15000;

let cachedDevSecret: string | null = null;

/**
 * Bounded in-memory single-use OAuth state nonce registry.
 * Complements HttpOnly cookie deletion so a captured (state, cookie) pair cannot be
 * replayed within the 15-minute state lifetime on the handling server instance.
 */
const consumedOAuthNonces = new Map<string, number>();

/**
 * Bounded in-memory per-token revocation registry (`token:<sha256>` and `jti:<jti>` -> `expiresAtSec`).
 * Ensures current-session logout immediately invalidates the logged-out token on the server
 * even if a caller replays the raw cookie value before its natural expiration, without
 * revoking other valid device sessions belonging to the same account.
 */
const revokedSessionTokens = new Map<string, number>();

/**
 * Bounded in-memory account `session_version` monotonic watermark (`id:<accountId>` / `discord:<discordId>` -> `minVersion`).
 * Updated synchronously when `revokeAllAccountSessions` is invoked so concurrent or immediate
 * subsequent requests cannot slip through with a stale `session_version` during async DB commits.
 */
const accountSessionVersionFloors = new Map<string, number>();

/**
 * Optional bounded short-lived Discord guild membership revalidation cache (`discordId` -> `{ expiresAtMs, value }`).
 */
const guildRevalidationCache = new Map<
  string,
  {
    expiresAtMs: number;
    value: Awaited<ReturnType<typeof checkDiscordGuildMembership>>;
  }
>();

const inFlightGuildRevalidations = new Map<
  string,
  Promise<Awaited<ReturnType<typeof checkDiscordGuildMembership>>>
>();

const CANONICAL_GUILD_CACHE_TTL_MS = 5 * 60 * 1000;
const canonicalGuildIdByClient = new WeakMap<
  object,
  { guildId: string; expiresAtMs: number }
>();

async function resolveCanonicalGuildIdBestEffort(db: any): Promise<string | undefined> {
  if (!db || typeof db !== "object") return undefined;
  const cached = canonicalGuildIdByClient.get(db);
  if (cached && cached.expiresAtMs > Date.now()) {
    return cached.guildId;
  }
  try {
    let query = db.from?.("guilds")?.select?.("id, name, created_at");
    if (!query) return undefined;
    if (typeof query.not === "function") {
      query = query.not("name", "ilike", "%__duplicate_%");
    }
    if (typeof query.order === "function") {
      query = query.order("created_at", { ascending: true });
    }
    if (typeof query.limit === "function") {
      query = query.limit(1);
    }
    const res = typeof query.maybeSingle === "function" ? await query.maybeSingle() : await query;
    const row = Array.isArray(res?.data) ? res.data[0] : res?.data;
    const rawId = typeof row?.id === "string" ? row.id.trim() : "";
    const rawName = typeof row?.name === "string" ? row.name : "";
    if (
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(rawId) &&
      !rawName.toLowerCase().includes("__duplicate_")
    ) {
      canonicalGuildIdByClient.set(db, {
        guildId: rawId,
        expiresAtMs: Date.now() + CANONICAL_GUILD_CACHE_TTL_MS
      });
      return rawId;
    }
    return undefined;
  } catch {
    return undefined;
  }
}

function getSessionSecret(): string {
  const secret = process.env.SESSION_SECRET_KEY;
  if (!secret) {
    if (process.env.NODE_ENV === "production") {
      throw new Error("CRITICAL SECURITY ERROR: SESSION_SECRET_KEY must be configured in production.");
    }
    if (!cachedDevSecret) {
      cachedDevSecret = crypto.randomBytes(32).toString("hex");
      console.warn("⚠️ SESSION_SECRET_KEY is not configured. Generated a temporary in-memory dev secret.");
    }
    return cachedDevSecret;
  }
  return secret;
}

export const DEFAULT_LEGACY_OFFICER_ROLE_IDS = [
  "1527203718595088434",
  "1533493352043909395",
  "1556059862348202077"
] as const;

const OFFICER_ROLE_ENV_DEFAULTS: ReadonlyArray<readonly [string, string]> = [
  ["OFFICER_ROLE_ID", "1313389172643463209"],
  ["RECRUITER_ROLE_ID", "1559808903665946634"],
  ["BOT_MODERATOR_ROLE_ID", "1559809488637268029"],
  ["JOB_CHANGE_REVIEWER_ROLE_ID", "1559808903665946634"],
  ["ROW_WARDEN_ROLE_ID", ""],
  ["ROW_OFFICER_ROLE_ID", ""]
];

function parsePositiveRoleId(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  return /^[1-9]\d*$/.test(trimmed) ? trimmed : null;
}

function parsePositiveIdCsv(rawCsv: string | undefined): string[] {
  if (!rawCsv) return [];
  const results: string[] = [];
  for (const part of rawCsv.split(",")) {
    const parsed = parsePositiveRoleId(part);
    if (parsed) {
      results.push(parsed);
    }
  }
  return results;
}

export function getOfficerRoleIds(): Set<string> {
  const isStaging = isStagingEnvironment();
  const explicitListRaw = process.env.DISCORD_OFFICER_ROLE_IDS;
  if (typeof explicitListRaw === "string" && explicitListRaw.trim().length > 0) {
    const rawIds = parsePositiveIdCsv(explicitListRaw);
    const resolved = new Set<string>(
      isStaging ? rawIds.filter((id) => !PRODUCTION_DISCORD_ROLE_IDS.has(id)) : rawIds
    );
    for (const [envName] of OFFICER_ROLE_ENV_DEFAULTS) {
      const envVal = process.env[envName];
      if (typeof envVal === "string" && envVal.trim().length > 0) {
        const parsed = parsePositiveRoleId(envVal);
        if (parsed && (!isStaging || !PRODUCTION_DISCORD_ROLE_IDS.has(parsed))) {
          resolved.add(parsed);
        }
      }
    }
    const legacyRaw = process.env.LEGACY_OFFICER_ROLE_IDS;
    if (typeof legacyRaw === "string" && legacyRaw.trim().length > 0) {
      for (const id of parsePositiveIdCsv(legacyRaw)) {
        if (!isStaging || !PRODUCTION_DISCORD_ROLE_IDS.has(id)) {
          resolved.add(id);
        }
      }
    }
    return resolved;
  }

  const resolved = new Set<string>();
  for (const [envName, defaultId] of OFFICER_ROLE_ENV_DEFAULTS) {
    const envVal = process.env[envName];
    let candidate: string | null = null;
    if (envVal === undefined || envVal.trim() === "") {
      candidate = isStaging ? null : parsePositiveRoleId(defaultId);
    } else {
      candidate = parsePositiveRoleId(envVal);
    }
    if (candidate && (!isStaging || !PRODUCTION_DISCORD_ROLE_IDS.has(candidate))) {
      resolved.add(candidate);
    }
  }

  const legacyRaw = process.env.LEGACY_OFFICER_ROLE_IDS;
  if (legacyRaw === undefined) {
    if (!isStaging) {
      for (const legacyId of DEFAULT_LEGACY_OFFICER_ROLE_IDS) {
        resolved.add(legacyId);
      }
    }
  } else if (legacyRaw.trim().length > 0) {
    for (const id of parsePositiveIdCsv(legacyRaw)) {
      if (!isStaging || !PRODUCTION_DISCORD_ROLE_IDS.has(id)) {
        resolved.add(id);
      }
    }
  }

  return resolved;
}

function getMemberRoleIds(): Set<string> {
  const isStaging = isStagingEnvironment();
  const envMemberRoles = parsePositiveIdCsv(process.env.DISCORD_MEMBER_ROLE_IDS);
  const explicitMemberRole = parsePositiveRoleId(process.env.MEMBER_ROLE_ID);
  if (isStaging) {
    const stagingRoles = new Set<string>();
    if (explicitMemberRole && !PRODUCTION_DISCORD_ROLE_IDS.has(explicitMemberRole)) {
      stagingRoles.add(explicitMemberRole);
    }
    for (const r of envMemberRoles) {
      if (!PRODUCTION_DISCORD_ROLE_IDS.has(r)) {
        stagingRoles.add(r);
      }
    }
    return stagingRoles;
  }
  return new Set([
    ...envMemberRoles,
    "1526892371487227924", // Member
    "1340143822113476650", // Member ROMC
    "1556145924244377600", // Elite
    "1556145925926428713"  // Sub
  ]);
}

export const OFFICER_ROLE_IDS = getOfficerRoleIds();
export const MEMBER_ROLE_IDS = getMemberRoleIds();

export async function hashPassword(password: string): Promise<string> {
  if (typeof password !== "string" || password.length === 0 || password.length > 128) {
    throw new TypeError("Password must be a non-empty string of at most 128 characters.");
  }
  const salt = await bcrypt.genSalt(10);
  return bcrypt.hash(password, salt);
}

export async function verifyPassword(password: string, hash: string): Promise<boolean> {
  if (typeof password !== "string" || typeof hash !== "string" || !password || !hash || password.length > 128) {
    return false;
  }
  return bcrypt.compare(password, hash);
}

export function normalizeSessionVersion(value: unknown): number {
  if (typeof value === "number" && Number.isInteger(value) && value >= 1) {
    return value;
  }
  if (typeof value === "string" && /^\d+$/.test(value.trim())) {
    const parsed = parseInt(value.trim(), 10);
    if (Number.isInteger(parsed) && parsed >= 1) {
      return parsed;
    }
  }
  return 1;
}

function pruneRevokedSessionTokens(nowSec: number): void {
  for (const [key, expiresAt] of revokedSessionTokens.entries()) {
    if (expiresAt <= nowSec) {
      revokedSessionTokens.delete(key);
    }
  }
  while (revokedSessionTokens.size >= MAX_REVOKED_SESSION_TOKENS) {
    const oldestKey = revokedSessionTokens.keys().next().value;
    if (oldestKey === undefined) break;
    revokedSessionTokens.delete(oldestKey);
  }
}

function pruneAccountVersionFloors(): void {
  while (accountSessionVersionFloors.size >= MAX_ACCOUNT_VERSION_FLOORS) {
    const oldestKey = accountSessionVersionFloors.keys().next().value;
    if (oldestKey === undefined) break;
    accountSessionVersionFloors.delete(oldestKey);
  }
}

export function recordAccountSessionVersionFloor(params: {
  accountId?: string | null;
  discordId?: string | null;
  minSessionVersion: unknown;
}): void {
  const version = normalizeSessionVersion(params.minSessionVersion);
  pruneAccountVersionFloors();

  const cleanAccountId = typeof params.accountId === "string" ? params.accountId.trim() : "";
  if (cleanAccountId) {
    const key = `id:${cleanAccountId}`;
    const existing = accountSessionVersionFloors.get(key) ?? 1;
    if (version >= existing) {
      accountSessionVersionFloors.set(key, version);
    }
  }

  const cleanDiscordId = typeof params.discordId === "string" ? params.discordId.trim() : "";
  if (cleanDiscordId) {
    const key = `discord:${cleanDiscordId}`;
    const existing = accountSessionVersionFloors.get(key) ?? 1;
    if (version >= existing) {
      accountSessionVersionFloors.set(key, version);
    }
  }
}

export function getAccountMinSessionVersion(
  accountId?: string | null,
  discordId?: string | null
): number {
  let minVersion = 1;
  const cleanAccountId = typeof accountId === "string" ? accountId.trim() : "";
  if (cleanAccountId) {
    const byId = accountSessionVersionFloors.get(`id:${cleanAccountId}`);
    if (byId !== undefined && byId > minVersion) {
      minVersion = byId;
    }
  }
  const cleanDiscordId = typeof discordId === "string" ? discordId.trim() : "";
  if (cleanDiscordId) {
    const byDiscord = accountSessionVersionFloors.get(`discord:${cleanDiscordId}`);
    if (byDiscord !== undefined && byDiscord > minVersion) {
      minVersion = byDiscord;
    }
  }
  return minVersion;
}

export function resolveEffectiveSessionVersion(
  dbVersion: unknown,
  accountId?: string | null,
  discordId?: string | null
): number {
  const effective = Math.max(
    normalizeSessionVersion(dbVersion),
    getAccountMinSessionVersion(accountId, discordId)
  );
  recordAccountSessionVersionFloor({
    accountId,
    discordId,
    minSessionVersion: effective
  });
  return effective;
}

export function revokeSessionToken(token: string | null | undefined): boolean {
  if (!token || typeof token !== "string" || !token.trim()) {
    return false;
  }
  const cleanToken = token.trim();
  const nowSec = Math.floor(Date.now() / 1000);
  pruneRevokedSessionTokens(nowSec);

  let expiresAtSec = nowSec + 14 * 24 * 60 * 60;
  let jti = "";

  const parts = cleanToken.split(".");
  if (parts.length === 2 && parts[0]) {
    try {
      const payloadStr = Buffer.from(parts[0], "base64url").toString("utf8");
      const data = JSON.parse(payloadStr);
      if (data && typeof data === "object") {
        if (typeof data.exp === "number" && Number.isFinite(data.exp)) {
          expiresAtSec = Math.max(Math.ceil(data.exp), nowSec + 60);
        }
        if (typeof data.jti === "string" && data.jti.trim()) {
          jti = data.jti.trim();
        }
      }
    } catch {
      // Ignore malformed payload during revocation hashing
    }
  }

  const tokenHash = crypto.createHash("sha256").update(cleanToken).digest("hex");
  revokedSessionTokens.set(`token:${tokenHash}`, expiresAtSec);
  if (jti) {
    revokedSessionTokens.set(`jti:${jti}`, expiresAtSec);
  }
  return true;
}

export function isSessionTokenRevoked(
  token: string | null | undefined,
  jti?: string | null
): boolean {
  const nowSec = Math.floor(Date.now() / 1000);
  pruneRevokedSessionTokens(nowSec);

  if (token && typeof token === "string" && token.trim()) {
    const tokenHash = crypto.createHash("sha256").update(token.trim()).digest("hex");
    const tokenExp = revokedSessionTokens.get(`token:${tokenHash}`);
    if (tokenExp !== undefined && tokenExp > nowSec) {
      return true;
    }
  }

  if (jti && typeof jti === "string" && jti.trim()) {
    const jtiExp = revokedSessionTokens.get(`jti:${jti.trim()}`);
    if (jtiExp !== undefined && jtiExp > nowSec) {
      return true;
    }
  }

  return false;
}

export function createSessionToken(user: AuthUser, expiresInDays = 14): string {
  const now = Math.floor(Date.now() / 1000);
  const exp = now + expiresInDays * 24 * 60 * 60;
  const sessionVersion = resolveEffectiveSessionVersion(
    user.sessionVersion,
    user.id,
    user.discordId
  );
  const jti =
    typeof user.jti === "string" && user.jti.trim()
      ? user.jti.trim()
      : crypto.randomBytes(16).toString("hex");
  const iat = typeof user.iat === "number" && Number.isFinite(user.iat) ? user.iat : now;

  const payload = JSON.stringify({
    ...user,
    sessionVersion,
    jti,
    iat,
    exp
  });
  const encodedPayload = Buffer.from(payload).toString("base64url");
  const signature = crypto
    .createHmac("sha256", getSessionSecret())
    .update(encodedPayload)
    .digest("base64url");
  return `${encodedPayload}.${signature}`;
}

export function verifySessionToken(token: string): AuthUser | null {
  if (!token || typeof token !== "string") return null;
  const cleanToken = token.trim();
  const parts = cleanToken.split(".");
  if (parts.length !== 2 || !parts[0] || !parts[1]) return null;
  const [encodedPayload, signature] = parts;

  if (!/^[A-Za-z0-9_-]+$/.test(encodedPayload) || !/^[A-Za-z0-9_-]+$/.test(signature)) {
    return null;
  }

  const expectedSignature = crypto
    .createHmac("sha256", getSessionSecret())
    .update(encodedPayload)
    .digest("base64url");

  if (!timingSafeEqualStrings(signature, expectedSignature)) return null;

  if (isSessionTokenRevoked(cleanToken)) {
    return null;
  }

  try {
    const payloadStr = Buffer.from(encodedPayload, "base64url").toString("utf8");
    const data = JSON.parse(payloadStr);
    const now = Math.floor(Date.now() / 1000);
    if (!data || typeof data !== "object") return null;
    if (typeof data.exp !== "number" || !Number.isFinite(data.exp) || data.exp < now) {
      return null;
    }

    const jti = typeof data.jti === "string" && data.jti.trim() ? data.jti.trim() : undefined;
    if (isSessionTokenRevoked(cleanToken, jti)) {
      return null;
    }

    if (
      data.sessionVersion !== undefined &&
      (typeof data.sessionVersion !== "number" ||
        !Number.isInteger(data.sessionVersion) ||
        data.sessionVersion < 1)
    ) {
      return null;
    }

    const sessionVersion = normalizeSessionVersion(data.sessionVersion);
    const minAccountVersion = getAccountMinSessionVersion(data.id, data.discordId);
    if (sessionVersion < minAccountVersion) {
      return null;
    }

    const isGodAdmin = isGodAdminAccount(data);
    const role: PortalRole =
      isGodAdmin || data.role === "superadmin" || data.role === "godadmin"
        ? "superadmin"
        : data.role === "admin"
        ? "admin"
        : "member";

    return {
      id: typeof data.id === "string" ? data.id : String(data.id ?? ""),
      username: typeof data.username === "string" ? data.username : "",
      ign: typeof data.ign === "string" ? data.ign : "",
      discordId: typeof data.discordId === "string" ? data.discordId : "",
      discordName: typeof data.discordName === "string" ? data.discordName : "",
      role,
      canManageAdmins: isGodAdmin || role === "superadmin",
      avatarUrl: typeof data.avatarUrl === "string" ? data.avatarUrl : undefined,
      mainTeamAssignment:
        typeof data.mainTeamAssignment === "string" ? data.mainTeamAssignment : undefined,
      sessionVersion,
      jti,
      iat: typeof data.iat === "number" && Number.isFinite(data.iat) ? data.iat : undefined
    };
  } catch {
    return null;
  }
}

export function createSignedOAuthState(redirectUri: string, postAuthPath = "/"): string {
  if (!isTrustedDiscordRedirectUri(redirectUri)) {
    throw new Error("Refusing to sign untrusted OAuth redirect_uri");
  }
  const safePathCheck = sanitizePostAuthRedirectPath(postAuthPath);
  if (!safePathCheck.valid) {
    throw new Error("Refusing to sign untrusted post-auth redirect destination");
  }

  const nonce = crypto.randomBytes(32).toString("hex");
  const timestamp = Math.floor(Date.now() / 1000);
  const payload = JSON.stringify({
    nonce,
    redirectUri,
    postAuthPath: safePathCheck.path,
    timestamp
  });
  const encodedPayload = Buffer.from(payload).toString("base64url");
  const signature = crypto
    .createHmac("sha256", getSessionSecret())
    .update(encodedPayload)
    .digest("base64url");
  return `${encodedPayload}.${signature}`;
}

export interface VerifiedOAuthStateResult {
  valid: boolean;
  nonce?: string;
  timestamp?: number;
  redirectUri?: string;
  postAuthPath?: string;
  reason?: string;
}

export function verifySignedOAuthState(
  state: string | null | undefined,
  options?: { expectedRedirectUri?: string }
): VerifiedOAuthStateResult {
  if (!state || typeof state !== "string") {
    return { valid: false, reason: "invalid_state_format" };
  }
  const parts = state.split(".");
  if (parts.length !== 2 || !parts[0] || !parts[1]) {
    return { valid: false, reason: "invalid_state_format" };
  }
  const [encodedPayload, signature] = parts;

  if (!/^[A-Za-z0-9_-]+$/.test(encodedPayload) || !/^[A-Za-z0-9_-]+$/.test(signature)) {
    return { valid: false, reason: "invalid_state_format" };
  }

  const expectedSignature = crypto
    .createHmac("sha256", getSessionSecret())
    .update(encodedPayload)
    .digest("base64url");

  if (!timingSafeEqualStrings(signature, expectedSignature)) {
    return { valid: false, reason: "tampered_or_invalid_signature" };
  }

  try {
    const payloadStr = Buffer.from(encodedPayload, "base64url").toString("utf8");
    const data = JSON.parse(payloadStr);
    if (!data || typeof data !== "object") {
      return { valid: false, reason: "malformed_state_payload" };
    }

    const nonce = typeof data.nonce === "string" ? data.nonce : "";
    if (!/^[0-9a-f]{32,64}$/i.test(nonce)) {
      return { valid: false, reason: "malformed_state_nonce" };
    }

    const timestamp = typeof data.timestamp === "number" ? data.timestamp : NaN;
    const now = Math.floor(Date.now() / 1000);
    if (
      !Number.isInteger(timestamp) ||
      now - timestamp > OAUTH_STATE_TTL_SECONDS ||
      timestamp - now > OAUTH_FUTURE_SKEW_TOLERANCE_SECONDS
    ) {
      return { valid: false, reason: "expired_oauth_state" };
    }

    if (!isTrustedDiscordRedirectUri(data.redirectUri, options?.expectedRedirectUri)) {
      return { valid: false, reason: "invalid_redirect_uri" };
    }

    const pathCheck = sanitizePostAuthRedirectPath(
      typeof data.postAuthPath === "string" ? data.postAuthPath : "/"
    );
    if (!pathCheck.valid) {
      return { valid: false, reason: "invalid_post_auth_redirect" };
    }

    return {
      valid: true,
      nonce: nonce.toLowerCase(),
      timestamp,
      redirectUri: data.redirectUri,
      postAuthPath: pathCheck.path
    };
  } catch {
    return { valid: false, reason: "malformed_state_payload" };
  }
}

function pruneExpiredConsumedNonces(nowSec: number): void {
  for (const [nonce, expiresAt] of consumedOAuthNonces.entries()) {
    if (expiresAt <= nowSec) {
      consumedOAuthNonces.delete(nonce);
    }
  }
  while (consumedOAuthNonces.size >= MAX_CONSUMED_OAUTH_NONCES) {
    const oldestKey = consumedOAuthNonces.keys().next().value;
    if (oldestKey === undefined) break;
    consumedOAuthNonces.delete(oldestKey);
  }
}

/**
 * Marks a verified OAuth state nonce as consumed; returns false if already replayed.
 */
export function consumeOAuthStateNonce(nonce: string, expiresAtSec: number): boolean {
  const normalized = nonce.trim().toLowerCase();
  const nowSec = Math.floor(Date.now() / 1000);
  pruneExpiredConsumedNonces(nowSec);

  const existingExpiry = consumedOAuthNonces.get(normalized);
  if (existingExpiry !== undefined && existingExpiry > nowSec) {
    return false;
  }

  consumedOAuthNonces.set(
    normalized,
    Math.max(expiresAtSec, nowSec + OAUTH_STATE_TTL_SECONDS)
  );
  return true;
}

export function resetConsumedOAuthNoncesForTests(): void {
  consumedOAuthNonces.clear();
}

/**
 * Verifies OAuth callback CSRF state by enforcing:
 * 1. Both query state and HttpOnly browser state cookie are present and non-empty.
 * 2. Constant-time byte equality between query state and browser cookie.
 * 3. Valid HMAC-SHA256 signature, bounded TTL, and trusted redirectUri.
 * 4. Single-use nonce consumption to block replay within the state validity window.
 */
export function verifyAndConsumeOAuthCallbackState(params: {
  queryState: string | null | undefined;
  cookieState: string | null | undefined;
  expectedRedirectUri: string;
}): VerifiedOAuthStateResult {
  const { queryState, cookieState, expectedRedirectUri } = params;

  if (!queryState || typeof queryState !== "string" || !cookieState || typeof cookieState !== "string") {
    return { valid: false, reason: "missing_oauth_state" };
  }

  let normalizedCookie = cookieState;
  if (cookieState.includes("%")) {
    try {
      normalizedCookie = decodeURIComponent(cookieState);
    } catch {
      return { valid: false, reason: "malformed_state_cookie" };
    }
  }

  if (!timingSafeEqualStrings(queryState, normalizedCookie)) {
    return { valid: false, reason: "mismatched_browser_state_cookie" };
  }

  const verified = verifySignedOAuthState(queryState, { expectedRedirectUri });
  if (!verified.valid || !verified.nonce || !verified.timestamp) {
    return verified;
  }

  const consumed = consumeOAuthStateNonce(
    verified.nonce,
    verified.timestamp + OAUTH_STATE_TTL_SECONDS
  );
  if (!consumed) {
    return { valid: false, reason: "replayed_oauth_state" };
  }

  return verified;
}

function parseRetryAfterHeader(rawHeader: string | null): number | undefined {
  if (!rawHeader) return undefined;
  const numeric = Number(rawHeader.trim());
  if (Number.isFinite(numeric) && numeric > 0) {
    return Math.min(Math.ceil(numeric), 300);
  }
  return undefined;
}

export async function checkDiscordGuildMembership(discordId: string): Promise<{
  status: GuildCheckStatus;
  inGuild: boolean;
  username: string;
  roles: string[];
  isAdmin: boolean;
  isMember: boolean;
  httpStatus?: number;
  retryAfterSeconds?: number;
  errorReason?: string;
}> {
  const cleanDiscordId = typeof discordId === "string" ? discordId.trim() : "";
  if (!/^\d{5,22}$/.test(cleanDiscordId)) {
    return {
      status: "not_in_guild",
      inGuild: false,
      username: "",
      roles: [],
      isAdmin: false,
      isMember: false,
      errorReason: "invalid_discord_id"
    };
  }

  const officerRoleSet = getOfficerRoleIds();
  const memberRoleSet = getMemberRoleIds();

  // Verified Guild Owner override only when GUILD_OWNER_ID is a valid real Discord snowflake
  const guildOwnerId = (process.env.GUILD_OWNER_ID || "").trim();
  if (/^[1-9]\d{16,20}$/.test(guildOwnerId) && cleanDiscordId === guildOwnerId) {
    return {
      status: "ok",
      inGuild: true,
      username: "Guild Owner",
      roles: Array.from(officerRoleSet),
      isAdmin: true,
      isMember: true
    };
  }

  const botToken = (process.env.DISCORD_BOT_TOKEN || "").trim();
  if (!botToken || botToken === "your_discord_bot_token_here") {
    return {
      status: "unavailable",
      inGuild: false,
      username: "",
      roles: [],
      isAdmin: false,
      isMember: false,
      errorReason: "missing_discord_bot_token"
    };
  }

  const isStaging = isStagingEnvironment();
  const rawGuildId = (process.env.GUILD_ID || "").trim();
  if (isStaging) {
    if (!rawGuildId || !/^[1-9]\d{16,20}$/.test(rawGuildId) || PRODUCTION_DISCORD_GUILD_IDS.has(rawGuildId)) {
      return {
        status: "unavailable",
        inGuild: false,
        username: "",
        roles: [],
        isAdmin: false,
        isMember: false,
        errorReason: "staging_unconfigured_or_production_guild"
      };
    }
  } else if (rawGuildId.length > 0 && !/^[1-9]\d{16,20}$/.test(rawGuildId)) {
    return {
      status: "unavailable",
      inGuild: false,
      username: "",
      roles: [],
      isAdmin: false,
      isMember: false,
      errorReason: "invalid_guild_configuration"
    };
  }
  const guildId = rawGuildId.length > 0 ? rawGuildId : DEFAULT_GUILD_ID;

  const rawAllowedGuilds = (process.env.ALLOWED_GUILD_IDS || "").trim();
  if (rawAllowedGuilds.length > 0) {
    const parts = rawAllowedGuilds.split(",").map((p) => p.trim());
    if (parts.some((p) => !/^[1-9]\d{16,20}$/.test(p))) {
      return {
        status: "unavailable",
        inGuild: false,
        username: "",
        roles: [],
        isAdmin: false,
        isMember: false,
        errorReason: "invalid_allowed_guilds_configuration"
      };
    }
    if (isStaging && parts.some((p) => PRODUCTION_DISCORD_GUILD_IDS.has(p))) {
      return {
        status: "unavailable",
        inGuild: false,
        username: "",
        roles: [],
        isAdmin: false,
        isMember: false,
        errorReason: "staging_allowed_guilds_contains_production"
      };
    }
    if (!parts.includes(guildId)) {
      return {
        status: "forbidden",
        inGuild: false,
        username: "",
        roles: [],
        isAdmin: false,
        isMember: false,
        httpStatus: 403,
        errorReason: "unauthorized_guild"
      };
    }
  }

  try {
    const res = await fetch(
      `https://discord.com/api/v10/guilds/${guildId}/members/${cleanDiscordId}`,
      {
        headers: {
          Authorization: `Bot ${botToken}`
        },
        cache: "no-store",
        signal: AbortSignal.timeout(DISCORD_API_TIMEOUT_MS)
      }
    );

    if (res.status === 404) {
      return {
        status: "not_in_guild",
        inGuild: false,
        username: "",
        roles: [],
        isAdmin: false,
        isMember: false,
        httpStatus: 404
      };
    }

    if (res.status === 403) {
      return {
        status: "forbidden",
        inGuild: false,
        username: "",
        roles: [],
        isAdmin: false,
        isMember: false,
        httpStatus: 403,
        errorReason: "discord_forbidden"
      };
    }

    if (res.status === 429) {
      const retryAfterSeconds = parseRetryAfterHeader(res.headers?.get?.("retry-after") ?? null);
      return {
        status: "unavailable",
        inGuild: false,
        username: "",
        roles: [],
        isAdmin: false,
        isMember: false,
        httpStatus: 429,
        retryAfterSeconds,
        errorReason: "discord_rate_limited"
      };
    }

    if (!res.ok) {
      return {
        status: "unavailable",
        inGuild: false,
        username: "",
        roles: [],
        isAdmin: false,
        isMember: false,
        httpStatus: res.status,
        errorReason: res.status >= 500 ? "discord_upstream_5xx" : "discord_api_error"
      };
    }

    const data = await res.json();
    if (!data || typeof data !== "object" || !Array.isArray(data.roles)) {
      return {
        status: "unavailable",
        inGuild: false,
        username: "",
        roles: [],
        isAdmin: false,
        isMember: false,
        httpStatus: res.status,
        errorReason: "malformed_discord_member_payload"
      };
    }

    const roles: string[] = data.roles.filter((r: unknown): r is string => typeof r === "string");
    const username: string = typeof data.user?.username === "string" ? data.user.username : "";

    const hasAdminRole = roles.some((r) => officerRoleSet.has(r));
    const hasMemberRole = hasAdminRole || roles.some((r) => memberRoleSet.has(r));

    return {
      status: "ok",
      inGuild: true,
      username,
      roles,
      isAdmin: hasAdminRole,
      isMember: hasMemberRole,
      httpStatus: res.status
    };
  } catch (err: any) {
    const errName = typeof err?.name === "string" ? err.name : "Error";
    const isTimeout = errName === "TimeoutError" || errName === "AbortError";
    console.warn(
      `Discord guild check failed for user ${cleanDiscordId} (reason=${isTimeout ? "timeout" : "network_error"})`
    );
    return {
      status: "unavailable",
      inGuild: false,
      username: "",
      roles: [],
      isAdmin: false,
      isMember: false,
      errorReason: isTimeout ? "discord_timeout" : "discord_network_error"
    };
  }
}

export function invalidateGuildRevalidationCache(discordId?: string | null): void {
  if (!discordId) {
    guildRevalidationCache.clear();
    return;
  }
  const clean = typeof discordId === "string" ? discordId.trim() : "";
  if (clean) {
    guildRevalidationCache.delete(clean);
  }
}

export function resetSessionRevocationStateForTests(): void {
  revokedSessionTokens.clear();
  accountSessionVersionFloors.clear();
  guildRevalidationCache.clear();
  inFlightGuildRevalidations.clear();
}

async function checkDiscordGuildMembershipWithCache(
  discordId: string,
  cacheTtlMs = 0
): Promise<Awaited<ReturnType<typeof checkDiscordGuildMembership>>> {
  const cleanId = typeof discordId === "string" ? discordId.trim() : "";
  const effectiveTtl = Math.min(Math.max(0, Math.floor(cacheTtlMs)), MAX_GUILD_CACHE_TTL_MS);

  if (effectiveTtl > 0 && cleanId) {
    const nowMs = Date.now();
    const cached = guildRevalidationCache.get(cleanId);
    if (cached && cached.expiresAtMs > nowMs) {
      return cached.value;
    }
  }

  if (cleanId) {
    const existingInFlight = inFlightGuildRevalidations.get(cleanId);
    if (existingInFlight) {
      return existingInFlight;
    }
  }

  const checkPromise = checkDiscordGuildMembership(cleanId);
  if (cleanId) {
    inFlightGuildRevalidations.set(cleanId, checkPromise);
  }

  let liveResult: Awaited<ReturnType<typeof checkDiscordGuildMembership>>;
  try {
    liveResult = await checkPromise;
  } finally {
    if (cleanId && inFlightGuildRevalidations.get(cleanId) === checkPromise) {
      inFlightGuildRevalidations.delete(cleanId);
    }
  }

  if (cleanId && liveResult.status !== "unavailable" && (effectiveTtl > 0 || process.env.NODE_ENV !== "test")) {
    const storeTtl = effectiveTtl > 0 ? effectiveTtl : MAX_GUILD_CACHE_TTL_MS;
    while (guildRevalidationCache.size >= MAX_GUILD_REVALIDATION_CACHE) {
      const oldestKey = guildRevalidationCache.keys().next().value;
      if (oldestKey === undefined) break;
      guildRevalidationCache.delete(oldestKey);
    }
    guildRevalidationCache.set(cleanId, {
      expiresAtMs: Date.now() + storeTtl,
      value: liveResult
    });
  }

  return liveResult;
}

async function lookupWebAccountForSession(
  supabaseClient: any,
  sessionUser: { id?: string | null; discordId?: string | null }
): Promise<{
  account: Record<string, any> | null;
  ambiguous: boolean;
  conflict: boolean;
  error: any | null;
}> {
  if (!supabaseClient || typeof supabaseClient.from !== "function") {
    return {
      account: null,
      ambiguous: false,
      conflict: false,
      error: new Error("Supabase client unavailable")
    };
  }

  const cleanAccountId = typeof sessionUser.id === "string" ? sessionUser.id.trim() : "";
  const cleanDiscordId =
    typeof sessionUser.discordId === "string" ? sessionUser.discordId.trim() : "";

  const selectColumns =
    "id, username, ign, discord_id, discord_name, member_id, role, role_override, session_version, revoked_jtis, password_hash, last_login_at";

  try {
    if (cleanAccountId) {
      const baseSelect = supabaseClient.from("web_accounts")?.select?.(selectColumns);
      if (baseSelect && typeof baseSelect.eq === "function") {
        const byId = await runSingleRowQuery(baseSelect.eq("id", cleanAccountId));
        if (byId.ambiguous) {
          return { account: null, ambiguous: true, conflict: false, error: byId.error };
        }
        if (byId.error) {
          return { account: null, ambiguous: false, conflict: false, error: byId.error };
        }
        if (byId.data) {
          if (hasConflictingDiscordId(byId.data.discord_id, cleanDiscordId)) {
            return { account: null, ambiguous: false, conflict: true, error: null };
          }
          return { account: byId.data, ambiguous: false, conflict: false, error: null };
        }
      }
    }

    if (cleanDiscordId) {
      const baseSelect = supabaseClient.from("web_accounts")?.select?.(selectColumns);
      if (baseSelect && typeof baseSelect.eq === "function") {
        const byDiscord = await runSingleRowQuery(baseSelect.eq("discord_id", cleanDiscordId));
        if (byDiscord.ambiguous) {
          return { account: null, ambiguous: true, conflict: false, error: byDiscord.error };
        }
        if (byDiscord.error) {
          return { account: null, ambiguous: false, conflict: false, error: byDiscord.error };
        }
        if (byDiscord.data) {
          const rowId = typeof byDiscord.data.id === "string" ? byDiscord.data.id.trim() : "";
          if (cleanAccountId && rowId && rowId !== cleanAccountId) {
            return { account: null, ambiguous: false, conflict: false, error: null };
          }
          return { account: byDiscord.data, ambiguous: false, conflict: false, error: null };
        }
      }
    }

    return { account: null, ambiguous: false, conflict: false, error: null };
  } catch (err) {
    return { account: null, ambiguous: false, conflict: false, error: err };
  }
}

const accountRevocationWriteLocks = new Map<string, Promise<void>>();

async function withAccountRevocationLock<T>(
  accountId: string,
  discordId: string,
  fn: () => Promise<T>
): Promise<T> {
  const lockKey = accountId ? `id:${accountId}` : discordId ? `discord:${discordId}` : "global";
  const previous = accountRevocationWriteLocks.get(lockKey) ?? Promise.resolve();
  let release!: () => void;
  const current = new Promise<void>((resolve) => {
    release = resolve;
  });
  const chained = previous.then(() => current);
  accountRevocationWriteLocks.set(lockKey, chained);

  await previous;
  try {
    return await fn();
  } finally {
    release();
    if (accountRevocationWriteLocks.get(lockKey) === chained) {
      accountRevocationWriteLocks.delete(lockKey);
    }
  }
}

function computeSessionTokenHash(token: string): string {
  return crypto.createHash("sha256").update(token.trim()).digest("hex");
}

function extractSessionTokenExpirationAndJti(
  cleanToken: string,
  explicitJti?: string | null,
  nowSec = Math.floor(Date.now() / 1000)
): { jti: string; expiresAtSec: number } {
  let expiresAtSec = nowSec + 14 * 24 * 60 * 60;
  let jti = typeof explicitJti === "string" && explicitJti.trim() ? explicitJti.trim() : "";

  const parts = cleanToken.split(".");
  if (parts.length === 2 && parts[0]) {
    try {
      const payloadStr = Buffer.from(parts[0], "base64url").toString("utf8");
      const data = JSON.parse(payloadStr);
      if (data && typeof data === "object") {
        if (typeof data.exp === "number" && Number.isFinite(data.exp)) {
          expiresAtSec = Math.ceil(data.exp);
        }
        if (!jti && typeof data.jti === "string" && data.jti.trim()) {
          jti = data.jti.trim();
        }
      }
    } catch {
      // Ignore malformed payload during revocation metadata extraction
    }
  }

  return { jti, expiresAtSec };
}

export function buildPersistedRevocationEntry(
  cleanToken: string,
  explicitJti?: string | null,
  nowSec = Math.floor(Date.now() / 1000)
): string {
  const { jti, expiresAtSec } = extractSessionTokenExpirationAndJti(
    cleanToken,
    explicitJti,
    nowSec
  );
  const tokenHash = computeSessionTokenHash(cleanToken);
  return `${jti || "-"}:${tokenHash}@${expiresAtSec}`;
}

export function pruneExpiredRevokedEntries(
  entries: unknown,
  nowSec = Math.floor(Date.now() / 1000)
): string[] {
  if (!Array.isArray(entries)) {
    return [];
  }

  const pruned: string[] = [];
  const seen = new Set<string>();

  for (const item of entries) {
    if (typeof item !== "string") continue;
    const trimmed = item.trim();
    if (!trimmed || seen.has(trimmed)) continue;

    const atIdx = trimmed.lastIndexOf("@");
    if (atIdx > 0) {
      const expStr = trimmed.slice(atIdx + 1);
      if (/^\d+$/.test(expStr)) {
        const expSec = Number(expStr);
        if (Number.isFinite(expSec) && expSec <= nowSec) {
          continue;
        }
      }
    }

    seen.add(trimmed);
    pruned.push(trimmed);
  }

  return pruned;
}

function isTokenRevokedInAccountRecord(
  accountRow: Record<string, any> | null | undefined,
  cleanToken: string,
  jti?: string | null,
  nowSec = Math.floor(Date.now() / 1000)
): boolean {
  if (!accountRow || !Array.isArray(accountRow.revoked_jtis) || accountRow.revoked_jtis.length === 0) {
    return false;
  }

  const tokenHash = computeSessionTokenHash(cleanToken);
  const cleanJti = typeof jti === "string" && jti.trim() ? jti.trim() : "";

  for (const rawEntry of accountRow.revoked_jtis) {
    if (typeof rawEntry !== "string") continue;
    const entry = rawEntry.trim();
    if (!entry) continue;

    let keyPart = entry;
    const atIdx = entry.lastIndexOf("@");
    if (atIdx > 0) {
      const expStr = entry.slice(atIdx + 1);
      if (/^\d+$/.test(expStr)) {
        const expSec = Number(expStr);
        if (Number.isFinite(expSec) && expSec <= nowSec) {
          continue;
        }
        keyPart = entry.slice(0, atIdx);
      }
    }

    if (
      keyPart === tokenHash ||
      keyPart === `token:${tokenHash}` ||
      (cleanJti && (keyPart === cleanJti || keyPart === `jti:${cleanJti}`))
    ) {
      return true;
    }

    const colonIdx = keyPart.indexOf(":");
    if (colonIdx > 0) {
      const firstPart = keyPart.slice(0, colonIdx);
      const secondPart = keyPart.slice(colonIdx + 1);
      if (secondPart === tokenHash) {
        return true;
      }
      if (cleanJti && firstPart !== "-" && firstPart !== "token" && firstPart !== "jti" && firstPart === cleanJti) {
        return true;
      }
    }
  }

  return false;
}

/**
 * Persists a single-session logout revocation in PostgreSQL (`public.web_accounts.revoked_jtis`)
 * as well as the local instance in-memory registry (`revokedSessionTokens`), ensuring that a
 * logged-out session token cannot be reused after a process restart or on another serverless
 * application instance while keeping other active device sessions for the same account valid.
 *
 * Uses a single expiration-tagged entry per session (`<jti>:<sha256>@<exp>`) and prunes only
 * expired entries (`exp <= now`), never evicting unexpired revocations via a fixed-size slice.
 */
export async function revokeCurrentAccountSession(
  supabaseClient: any,
  params: {
    accountId?: string | null;
    discordId?: string | null;
    token: string;
    jti?: string | null;
  }
): Promise<{ success: boolean; error?: any }> {
  const cleanToken = typeof params.token === "string" ? params.token.trim() : "";
  if (cleanToken) {
    revokeSessionToken(cleanToken);
  }

  if (!supabaseClient) {
    return {
      success: false,
      error: new Error("Supabase client unavailable")
    };
  }

  const cleanAccountId = typeof params.accountId === "string" ? params.accountId.trim() : "";
  const cleanDiscordId = typeof params.discordId === "string" ? params.discordId.trim() : "";
  const nowSec = Math.floor(Date.now() / 1000);
  const revocationEntry = cleanToken
    ? buildPersistedRevocationEntry(cleanToken, params.jti, nowSec)
    : "";

  return withAccountRevocationLock(cleanAccountId, cleanDiscordId, async () => {
    const isTestEnv = process.env.NODE_ENV === "test";

    // 1. Atomic PostgreSQL FOR UPDATE RPC (`public.revoke_portal_session`)
    // Mandatory in production/non-test; never falls back to read-modify-write outside unit tests.
    if (typeof supabaseClient.rpc === "function" && revocationEntry) {
      try {
        const rpcRes = await supabaseClient.rpc("revoke_portal_session", {
          p_account_id: cleanAccountId || null,
          p_discord_id: cleanDiscordId || null,
          p_revocation_entry: revocationEntry,
          p_now_epoch: nowSec
        });

        if (rpcRes && typeof rpcRes === "object" && ("data" in rpcRes || "error" in rpcRes)) {
          const rpcError = (rpcRes as any).error;
          if (!rpcError) {
            const rpcData = (rpcRes as any).data;
            const row = Array.isArray(rpcData) ? rpcData[0] : rpcData;
            if (row) {
              return { success: true };
            }
            return {
              success: false,
              error: new Error("Account not found for current-session revocation")
            };
          }

          return {
            success: false,
            error: rpcError
          };
        }

        if (!isTestEnv) {
          return {
            success: false,
            error: new Error("Required security RPC revoke_portal_session returned no response")
          };
        }
      } catch (rpcErr) {
        return {
          success: false,
          error: rpcErr
        };
      }
    } else if (!isTestEnv) {
      return {
        success: false,
        error: new Error("Required security RPC revoke_portal_session is unavailable")
      };
    }

    // 2. Test-only lock-serialized table mock fallback (ONLY when NODE_ENV === "test" and mockRpc is unconfigured)
    const lookup = await lookupWebAccountForSession(supabaseClient, {
      id: cleanAccountId,
      discordId: cleanDiscordId
    });

    if (lookup.error || lookup.ambiguous || lookup.conflict || !lookup.account) {
      return {
        success: false,
        error: lookup.error || new Error("Account not found for current-session revocation")
      };
    }

    const resolvedAccountId = String(lookup.account.id || cleanAccountId).trim();
    const resolvedDiscordId = String(lookup.account.discord_id || cleanDiscordId).trim();
    const unexpiredEntries = pruneExpiredRevokedEntries(lookup.account.revoked_jtis, nowSec);
    const merged =
      revocationEntry && !unexpiredEntries.includes(revocationEntry)
        ? [...unexpiredEntries, revocationEntry]
        : unexpiredEntries;

    try {
      const updateQuery = supabaseClient
        .from("web_accounts")
        .update({ revoked_jtis: merged });
      const updateRes = resolvedAccountId
        ? await updateQuery.eq("id", resolvedAccountId)
        : await updateQuery.eq("discord_id", resolvedDiscordId);

      if (updateRes?.error) {
        return {
          success: false,
          error: updateRes.error
        };
      }

      return { success: true };
    } catch (err) {
      return {
        success: false,
        error: err
      };
    }
  });
}

/**
 * Globally revokes all active sessions for a user account by atomically advancing the
 * authoritative `session_version` on `public.web_accounts` and synchronously updating
 * the in-process `accountSessionVersionFloors` watermark.
 */
export async function revokeAllAccountSessions(
  supabaseClient: any,
  params: {
    accountId?: string | null;
    discordId?: string | null;
    currentToken?: string | null;
    revokeCurrentToken?: boolean;
  }
): Promise<{ success: boolean; newSessionVersion: number; error?: any }> {
  const cleanAccountId = typeof params.accountId === "string" ? params.accountId.trim() : "";
  const cleanDiscordId = typeof params.discordId === "string" ? params.discordId.trim() : "";

  if (params.revokeCurrentToken !== false && params.currentToken) {
    revokeSessionToken(params.currentToken);
  }

  if (!supabaseClient) {
    return {
      success: false,
      newSessionVersion: 0,
      error: new Error("Supabase client unavailable")
    };
  }

  return withAccountRevocationLock(cleanAccountId, cleanDiscordId, async () => {
    const isTestEnv = process.env.NODE_ENV === "test";
    const currentFloor = getAccountMinSessionVersion(cleanAccountId, cleanDiscordId);

    // 1. Atomic PostgreSQL FOR UPDATE RPC (`public.revoke_all_portal_sessions`)
    // Mandatory in production/non-test; never falls back to read-modify-write outside unit tests.
    if (typeof supabaseClient.rpc === "function") {
      try {
        const rpcRes = await supabaseClient.rpc("revoke_all_portal_sessions", {
          p_account_id: cleanAccountId || null,
          p_discord_id: cleanDiscordId || null,
          p_min_version: currentFloor
        });

        if (rpcRes && typeof rpcRes === "object" && ("data" in rpcRes || "error" in rpcRes)) {
          const rpcError = (rpcRes as any).error;
          if (!rpcError) {
            const rpcData = (rpcRes as any).data;
            const row = Array.isArray(rpcData) ? rpcData[0] : rpcData;
            if (row && typeof row.session_version === "number") {
              const nextVersion = normalizeSessionVersion(row.session_version);
              recordAccountSessionVersionFloor({
                accountId: String(row.id || cleanAccountId),
                discordId: cleanDiscordId,
                minSessionVersion: nextVersion
              });
              return {
                success: true,
                newSessionVersion: nextVersion
              };
            }
            return {
              success: false,
              newSessionVersion: 0,
              error: new Error("Account not found for session revocation")
            };
          }

          return {
            success: false,
            newSessionVersion: 0,
            error: rpcError
          };
        }

        if (!isTestEnv) {
          return {
            success: false,
            newSessionVersion: 0,
            error: new Error("Required security RPC revoke_all_portal_sessions returned no response")
          };
        }
      } catch (rpcErr) {
        return {
          success: false,
          newSessionVersion: 0,
          error: rpcErr
        };
      }
    } else if (!isTestEnv) {
      return {
        success: false,
        newSessionVersion: 0,
        error: new Error("Required security RPC revoke_all_portal_sessions is unavailable")
      };
    }

    // 2. Test-only lock-serialized table mock fallback (ONLY when NODE_ENV === "test" and mockRpc is unconfigured)
    const lookup = await lookupWebAccountForSession(supabaseClient, {
      id: cleanAccountId,
      discordId: cleanDiscordId
    });

    if (lookup.error || lookup.ambiguous || lookup.conflict || !lookup.account) {
      return {
        success: false,
        newSessionVersion: 0,
        error: lookup.error || new Error("Account not found for session revocation")
      };
    }

    const resolvedAccountId = String(lookup.account.id || cleanAccountId).trim();
    const resolvedDiscordId = String(lookup.account.discord_id || cleanDiscordId).trim();
    const currentDbVersion = normalizeSessionVersion(lookup.account.session_version);
    const effectiveFloor = getAccountMinSessionVersion(resolvedAccountId, resolvedDiscordId);
    const nextSessionVersion = Math.max(currentDbVersion, effectiveFloor) + 1;

    // Synchronously advance the in-process floor BEFORE awaiting the DB update so
    // concurrent in-flight requests are rejected immediately.
    recordAccountSessionVersionFloor({
      accountId: resolvedAccountId,
      discordId: resolvedDiscordId,
      minSessionVersion: nextSessionVersion
    });

    try {
      const updateQuery = supabaseClient
        .from("web_accounts")
        .update({ session_version: nextSessionVersion, revoked_jtis: [] });
      const updateRes = resolvedAccountId
        ? await updateQuery.eq("id", resolvedAccountId)
        : await updateQuery.eq("discord_id", resolvedDiscordId);

      if (updateRes?.error) {
        return {
          success: false,
          newSessionVersion: nextSessionVersion,
          error: updateRes.error
        };
      }

      return {
        success: true,
        newSessionVersion: nextSessionVersion
      };
    } catch (err) {
      return {
        success: false,
        newSessionVersion: nextSessionVersion,
        error: err
      };
    }
  });
}

export interface ValidateServerSessionOptions {
  token?: string | null;
  supabaseClient?: any;
  requireAdmin?: boolean;
  requireSuperAdmin?: boolean;
  requireGodAdmin?: boolean;
  allowRaidLeader?: boolean;
  revalidateDiscord?: boolean;
  includeDiscordRoles?: boolean;
  cacheTtlMs?: number;
  memberSelectColumns?: string;
}

export interface ValidatedServerSessionResult {
  ok: boolean;
  status: number;
  code?: string;
  error?: string;
  retryAfterSeconds?: number;
  clearCookie?: boolean;
  user?: AuthUser;
  member?: Record<string, any> | null;
  account?: Record<string, any> | null;
  discordRoles?: string[];
  roleChanged?: boolean;
  refreshedSessionToken?: string;
  rawToken?: string;
}

async function syncCookieStoreBestEffort(params: {
  clearCookie?: boolean;
  refreshedSessionToken?: string;
  secure?: boolean;
}): Promise<void> {
  try {
    const cookieStore = await cookies();
    if (params.clearCookie) {
      cookieStore.set(SESSION_COOKIE_NAME, "", {
        httpOnly: true,
        secure: params.secure ?? process.env.NODE_ENV === "production",
        sameSite: "lax",
        path: "/",
        maxAge: 0
      });
    } else if (params.refreshedSessionToken) {
      cookieStore.set(SESSION_COOKIE_NAME, params.refreshedSessionToken, {
        httpOnly: true,
        secure: params.secure ?? process.env.NODE_ENV === "production",
        sameSite: "lax",
        path: "/",
        maxAge: 14 * 24 * 60 * 60
      });
    }
  } catch {
    // Ignore when called outside a Next.js request context
  }
}

/**
 * Centralized server-side session & authorization validator (`B01-F02`).
 * Enforces:
 * 1. Cryptographic signature, expiration, and per-token logout revocation checks.
 * 2. Authoritative `public.web_accounts` lookup and `session_version` verification.
 * 3. Authoritative `public.members` lookup by immutable `discord_id` (or escaped literal `ign`).
 * 4. Live Discord guild membership & Officer role revalidation (never trusting stale cookie or
 *    cached `web_accounts.role === "admin"` claims).
 * 5. Automatic role synchronization when an Officer is promoted or demoted, rejecting
 *    admin-only operations (`requireAdmin: true`) with `403` when Officer privileges are revoked
 *    while preserving legitimate member access on non-admin routes.
 */
export async function validateServerSession(
  options?: ValidateServerSessionOptions
): Promise<ValidatedServerSessionResult> {
  let rawToken = options?.token;
  if (rawToken === undefined) {
    try {
      const cookieStore = await cookies();
      rawToken = cookieStore.get(SESSION_COOKIE_NAME)?.value ?? null;
    } catch {
      rawToken = null;
    }
  }

  if (!rawToken || typeof rawToken !== "string" || !rawToken.trim()) {
    return {
      ok: false,
      status: 401,
      code: "unauthenticated",
      error: "Sign in to continue."
    };
  }

  const cleanToken = rawToken.trim();

  if (isSessionTokenRevoked(cleanToken)) {
    await syncCookieStoreBestEffort({ clearCookie: true });
    return {
      ok: false,
      status: 401,
      code: "session_revoked",
      error: "Your session has been logged out or revoked. Please sign in again.",
      clearCookie: true,
      rawToken: cleanToken
    };
  }

  const tokenUser = verifySessionToken(cleanToken);
  if (!tokenUser) {
    await syncCookieStoreBestEffort({ clearCookie: true });
    return {
      ok: false,
      status: 401,
      code: "invalid_or_expired_session",
      error: "Your session has expired. Please sign in again.",
      clearCookie: true,
      rawToken: cleanToken
    };
  }

  let db = options?.supabaseClient;
  if (db === undefined) {
    const supabaseMod = await import("@/src/lib/supabase");
    db = supabaseMod.supabase;
  }

  if (!db) {
    return {
      ok: false,
      status: 503,
      code: "database_unavailable",
      error: "Authentication verification is temporarily unavailable. Please try again.",
      rawToken: cleanToken
    };
  }

  // 1. Verify authoritative account state & session_version in public.web_accounts
  const accountLookup = await lookupWebAccountForSession(db, tokenUser);
  if (accountLookup.error) {
    return {
      ok: false,
      status: 503,
      code: "database_unavailable",
      error: "Account verification is temporarily unavailable. Please try again.",
      rawToken: cleanToken
    };
  }

  if (accountLookup.ambiguous || accountLookup.conflict) {
    await syncCookieStoreBestEffort({ clearCookie: true });
    return {
      ok: false,
      status: 403,
      code: "invalid_roster_data",
      error: "Access Denied: Your session identity conflicts with the account record.",
      clearCookie: true,
      rawToken: cleanToken
    };
  }

  const accountRow = accountLookup.account;
  if (!accountRow) {
    await syncCookieStoreBestEffort({ clearCookie: true });
    return {
      ok: false,
      status: 401,
      code: "account_not_found",
      error: "Unauthorized: Account no longer exists. Please sign in again.",
      clearCookie: true,
      rawToken: cleanToken
    };
  }

  const resolvedAccountId = String(accountRow.id || tokenUser.id).trim();
  const effectiveDiscordId =
    (typeof accountRow.discord_id === "string" && accountRow.discord_id.trim()) ||
    (typeof tokenUser.discordId === "string" && tokenUser.discordId.trim()) ||
    "";
  const effectiveIgn =
    (typeof accountRow.ign === "string" && accountRow.ign.trim()) ||
    (typeof tokenUser.ign === "string" && tokenUser.ign.trim()) ||
    "";

  // 1b. Check durable PostgreSQL per-session revocation list (`public.web_accounts.revoked_jtis`)
  if (isTokenRevokedInAccountRecord(accountRow, cleanToken, tokenUser.jti)) {
    revokeSessionToken(cleanToken);
    await syncCookieStoreBestEffort({ clearCookie: true });
    return {
      ok: false,
      status: 401,
      code: "session_revoked",
      error: "Your session has been logged out or revoked. Please sign in again.",
      clearCookie: true,
      rawToken: cleanToken
    };
  }

  if (
    accountRow.session_version !== undefined &&
    accountRow.session_version !== null &&
    (typeof accountRow.session_version !== "number" ||
      !Number.isInteger(accountRow.session_version) ||
      accountRow.session_version < 1)
  ) {
    await syncCookieStoreBestEffort({ clearCookie: true });
    return {
      ok: false,
      status: 401,
      code: "session_version_mismatch",
      error: "Unauthorized: Invalid account session version state. Please sign in again.",
      clearCookie: true,
      rawToken: cleanToken
    };
  }

  const tokenSessionVersion = normalizeSessionVersion(tokenUser.sessionVersion);
  const authoritativeSessionVersion = resolveEffectiveSessionVersion(
    accountRow.session_version,
    resolvedAccountId,
    effectiveDiscordId
  );

  if (tokenSessionVersion !== authoritativeSessionVersion) {
    await syncCookieStoreBestEffort({ clearCookie: true });
    return {
      ok: false,
      status: 401,
      code: "session_version_mismatch",
      error: "Unauthorized: Your session was invalidated by an account security update. Please sign in again.",
      clearCookie: true,
      rawToken: cleanToken
    };
  }

  if (!effectiveDiscordId) {
    await syncCookieStoreBestEffort({ clearCookie: true });
    return {
      ok: false,
      status: 403,
      code: "invalid_roster_data",
      error: "Access Denied: Your account is not linked to a verified Discord profile.",
      clearCookie: true,
      rawToken: cleanToken
    };
  }

  // 2 & 3. Resolve authoritative guild roster member record AND revalidate live Discord guild membership in parallel
  const isTestEnv = process.env.NODE_ENV === "test";
  const mustCheckLiveUncached =
    Boolean(options?.requireAdmin) ||
    options?.revalidateDiscord === true ||
    tokenUser.role === "admin" ||
    accountRow.role === "admin";
  const defaultCacheTtlMs = isTestEnv ? 0 : MAX_GUILD_CACHE_TTL_MS;
  const effectiveCacheTtlMs = mustCheckLiveUncached ? 0 : options?.cacheTtlMs ?? defaultCacheTtlMs;

  const lastLoginMs =
    typeof accountRow.last_login_at === "string" && accountRow.last_login_at
      ? Date.parse(accountRow.last_login_at)
      : NaN;
  const isFreshMemberLogin =
    !isTestEnv &&
    !mustCheckLiveUncached &&
    options?.includeDiscordRoles !== true &&
    accountRow.role === "member" &&
    tokenUser.role === "member" &&
    Number.isFinite(lastLoginMs) &&
    Date.now() - lastLoginMs >= 0 &&
    Date.now() - lastLoginMs < 30_000;

  const [memberLookup, guildCheck] = await Promise.all([
    resolveAuthenticatedMemberRecord({
      supabaseClient: db,
      selectColumns:
        options?.memberSelectColumns ||
        "id, guild_id, ign, discord_id, discord_name, main_class, secondary_class, rank, status, main_team_assignment, previous_igns",
      sessionUser: {
        discordId: effectiveDiscordId,
        ign: effectiveIgn
      }
    }),
    isFreshMemberLogin
      ? Promise.resolve({
          status: "ok" as const,
          inGuild: true,
          username: String(accountRow.discord_name || tokenUser.discordName || ""),
          roles: [] as string[],
          isAdmin: false,
          isMember: true,
          httpStatus: 200
        })
      : checkDiscordGuildMembershipWithCache(
          effectiveDiscordId,
          effectiveCacheTtlMs
        )
  ]);

  if (memberLookup.error) {
    return {
      ok: false,
      status: 503,
      code: "roster_unavailable",
      error: "Roster verification is temporarily unavailable. Please try again.",
      rawToken: cleanToken
    };
  }

  if (memberLookup.conflict || memberLookup.ambiguous) {
    await syncCookieStoreBestEffort({ clearCookie: true });
    return {
      ok: false,
      status: 403,
      code: "invalid_roster_data",
      error: "Access Denied: Your session identity conflicts with the guild roster record.",
      clearCookie: true,
      rawToken: cleanToken
    };
  }

  // 4. Evaluate admission & derive live effective role (honoring explicit web role_override while never trusting stale cached role)
  const admission = evaluatePortalAdmission({
    guildCheck,
    member: memberLookup.member,
    fallbackOfficerIgn: effectiveIgn || accountRow.username || tokenUser.username,
    serverVerifiedRole: accountRow.role,
    roleOverride: accountRow.role_override
  });

  if (!admission.allowed) {
    const shouldClearCookie = !admission.isTemporaryFailure;
    if (shouldClearCookie) {
      await syncCookieStoreBestEffort({ clearCookie: true });
    }
    return {
      ok: false,
      status: admission.httpStatus,
      code: admission.code,
      error: admission.publicMessage,
      retryAfterSeconds: admission.retryAfterSeconds,
      clearCookie: shouldClearCookie,
      rawToken: cleanToken
    };
  }

  // 5. Re-check concurrent revocation & version floor before finalizing
  if (
    isSessionTokenRevoked(cleanToken, tokenUser.jti) ||
    tokenSessionVersion < getAccountMinSessionVersion(resolvedAccountId, effectiveDiscordId)
  ) {
    await syncCookieStoreBestEffort({ clearCookie: true });
    return {
      ok: false,
      status: 401,
      code: "session_revoked",
      error: "Unauthorized: Your session was revoked during request processing. Please sign in again.",
      clearCookie: true,
      rawToken: cleanToken
    };
  }

  const isGodAdmin = isGodAdminAccount(accountRow);
  const { effectiveRole } = resolveEffectivePortalRole({
    isGodAdmin,
    dbRole: accountRow.role,
    roleOverride: accountRow.role_override,
    admissionRole: admission.role,
    isOfficerException: admission.isOfficerException
  });

  const roleChanged =
    tokenUser.role !== effectiveRole ||
    (typeof accountRow.role === "string" && !isGodAdmin && accountRow.role !== effectiveRole);

  // Best-effort sync of derived role & IGN in public.web_accounts when changed (never overwrite GodAdmin)
  if (!isGodAdmin && (accountRow.role !== effectiveRole || accountRow.ign !== admission.resolvedIgn)) {
    try {
      const updateBuilder = db.from("web_accounts")?.update?.({
        role: effectiveRole,
        ign: admission.resolvedIgn
      });
      if (updateBuilder && typeof updateBuilder.eq === "function") {
        await updateBuilder.eq("id", resolvedAccountId);
      }
    } catch {
      // Non-fatal if test mock does not implement update on web_accounts
    }
  }

  const directMemberGuildId =
    memberLookup.member && typeof memberLookup.member.guild_id === "string" && memberLookup.member.guild_id.trim()
      ? memberLookup.member.guild_id.trim()
      : undefined;
  const resolvedGuildId =
    directMemberGuildId ||
    (memberLookup.member === null && (isGodAdmin || isAtLeastAdmin(effectiveRole))
      ? await resolveCanonicalGuildIdBestEffort(db)
      : undefined);

  const verifiedUser: AuthUser = {
    id: resolvedAccountId,
    username: String(accountRow.username || tokenUser.username || admission.resolvedIgn),
    ign: admission.resolvedIgn,
    discordId: effectiveDiscordId,
    discordName:
      (memberLookup.member &&
        typeof memberLookup.member.discord_name === "string" &&
        memberLookup.member.discord_name.trim()) ||
      (typeof accountRow.discord_name === "string" && accountRow.discord_name.trim()) ||
      guildCheck?.username ||
      tokenUser.discordName ||
      "",
    role: effectiveRole,
    ...(resolvedGuildId ? { guildId: resolvedGuildId } : {}),
    canManageAdmins: isGodAdmin || effectiveRole === "superadmin",
    avatarUrl: tokenUser.avatarUrl,
    mainTeamAssignment: admission.mainTeamAssignment,
    sessionVersion: authoritativeSessionVersion,
    jti: tokenUser.jti,
    iat: tokenUser.iat
  };

  let refreshedSessionToken: string | undefined;
  if (
    tokenUser.role !== verifiedUser.role ||
    tokenUser.ign !== verifiedUser.ign ||
    tokenUser.mainTeamAssignment !== verifiedUser.mainTeamAssignment
  ) {
    refreshedSessionToken = createSessionToken(
      {
        ...verifiedUser,
        jti: undefined
      },
      14
    );
    await syncCookieStoreBestEffort({ refreshedSessionToken });
  }

  // 6. Enforce live Officer / Admin authorization for admin-only operations
  const isRaidLeaderAllowed = Boolean(
    options?.allowRaidLeader && memberLookup.member?.is_raid_leader === true
  );
  if (options?.requireAdmin && !isAtLeastAdmin(verifiedUser.role) && !isRaidLeaderAllowed) {
    const wasPreviouslyAdmin = isAtLeastAdmin(tokenUser.role) || isAtLeastAdmin(accountRow.role);
    return {
      ok: false,
      status: 403,
      code: wasPreviouslyAdmin ? "officer_role_revoked" : "forbidden_admin_only",
      error: wasPreviouslyAdmin
        ? "Your officer privileges are no longer active. Officer access is required."
        : "Officer access is required.",
      clearCookie: false,
      user: verifiedUser,
      member: memberLookup.member,
      account: accountRow,
      roleChanged,
      refreshedSessionToken,
      rawToken: cleanToken
    };
  }

  if (options?.requireSuperAdmin && !isAtLeastSuperAdmin(verifiedUser.role)) {
    return {
      ok: false,
      status: 403,
      code: "forbidden_superadmin_only",
      error: "SuperAdmin access is required.",
      clearCookie: false,
      user: verifiedUser,
      member: memberLookup.member,
      account: accountRow,
      roleChanged,
      refreshedSessionToken,
      rawToken: cleanToken
    };
  }

  if (options?.requireGodAdmin && !isGodAdmin) {
    return {
      ok: false,
      status: 403,
      code: "forbidden_owner_only",
      error: "Access Denied: Only the system owner can perform this operation.",
      clearCookie: false,
      user: verifiedUser,
      member: memberLookup.member,
      account: accountRow,
      roleChanged,
      refreshedSessionToken,
      rawToken: cleanToken
    };
  }

  return {
    ok: true,
    status: 200,
    user: verifiedUser,
    member: memberLookup.member,
    account: accountRow,
    discordRoles: Array.isArray(guildCheck?.roles) ? guildCheck.roles : [],
    roleChanged,
    refreshedSessionToken,
    rawToken: cleanToken
  };
}

export function applySessionValidationCookies<T extends NextResponse>(
  response: T,
  result: Pick<
    ValidatedServerSessionResult,
    "clearCookie" | "refreshedSessionToken" | "retryAfterSeconds"
  >,
  req?: Request | { url?: string; headers?: { get(name: string): string | null } } | null
): T {
  const secure = isSecureCookieRequest((req ?? undefined) as Request | undefined);
  if (result.clearCookie) {
    response.cookies.set(SESSION_COOKIE_NAME, "", {
      httpOnly: true,
      secure,
      sameSite: "lax",
      path: "/",
      maxAge: 0
    });
  } else if (result.refreshedSessionToken) {
    response.cookies.set(SESSION_COOKIE_NAME, result.refreshedSessionToken, {
      httpOnly: true,
      secure,
      sameSite: "lax",
      path: "/",
      maxAge: 14 * 24 * 60 * 60
    });
  }
  if (result.retryAfterSeconds) {
    response.headers.set("Retry-After", String(result.retryAfterSeconds));
  }
  return response;
}

export function buildSessionFailureResponse(
  result: ValidatedServerSessionResult,
  req?: Request | { url?: string; headers?: { get(name: string): string | null } } | null
): NextResponse {
  const response = NextResponse.json(
    {
      success: false,
      code: result.code,
      error: result.error || "Unauthorized"
    },
    { status: result.status }
  );
  return applySessionValidationCookies(response, result, req);
}

export {
  SESSION_COOKIE_NAME,
  DISCORD_CALLBACK_PATH,
  OAUTH_STATE_COOKIE_NAME,
  OAUTH_STATE_TTL_SECONDS,
  buildOAuthStateCookieOptions,
  canBindDiscordIdentityToMember,
  escapeIlikePattern,
  evaluatePortalAdmission,
  getTrustedAppOrigins,
  hasConflictingDiscordId,
  isAuthoritativeRosterOfficerRank,
  isExactCaseInsensitiveMatch,
  isSecureCookieRequest,
  isSecureOrigin,
  isStagingEnvironment,
  isTrustedDiscordRedirectUri,
  normalizeIdentityValue,
  normalizeRoleOverride,
  resolveAuthenticatedMemberRecord,
  resolveEffectivePortalRole,
  resolveTrustedAppOrigin,
  resolveTrustedDiscordRedirectUri,
  runSingleRowQuery,
  sanitizePostAuthRedirectPath,
  sanitizePostgrestFilterLiteral,
  timingSafeEqualStrings
};
export type {
  GuildCheckStatus,
  GuildMembershipSnapshot,
  RosterMemberSnapshot,
  AdmissionDenialCode,
  PortalAdmissionDecision,
  PortalRoleSource,
  ResolvedMemberLookupResult
};
