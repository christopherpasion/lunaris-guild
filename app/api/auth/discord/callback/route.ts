import { NextRequest, NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import {
  SESSION_COOKIE_NAME,
  checkDiscordGuildMembership,
  createSessionToken,
  isGodAdminAccount,
  resolveEffectiveSessionVersion,
  verifyAndConsumeOAuthCallbackState,
  AuthUser,
  PortalRole
} from "@/src/lib/auth";
import {
  OAUTH_STATE_COOKIE_NAME,
  PRODUCTION_DISCORD_CLIENT_IDS,
  buildOAuthStateCookieOptions,
  canBindDiscordIdentityToMember,
  evaluatePortalAdmission,
  hasConflictingDiscordId,
  isSecureOrigin,
  isStagingEnvironment,
  resolveEffectivePortalRole,
  resolveTrustedAppOrigin,
  resolveTrustedDiscordRedirectUri,
  sanitizePostAuthRedirectPath,
  validateStagingWebConfig
} from "@/src/lib/auth-policy";

export const dynamic = "force-dynamic";

const DISCORD_OAUTH_TIMEOUT_MS = 8000;

function resolveDiscordClientId(): string {
  const isStaging = isStagingEnvironment();
  const raw = (process.env.DISCORD_CLIENT_ID || (isStaging ? "" : "1556140913510711296"))
    .trim()
    .replace(/^["']|["']$/g, "");
  if (!raw || raw.toLowerCase().includes("your_discord") || (isStaging && PRODUCTION_DISCORD_CLIENT_IDS.has(raw))) {
    return "";
  }
  return raw;
}

function resolveDiscordClientSecret(): string {
  const raw = (process.env.DISCORD_CLIENT_SECRET || "")
    .trim()
    .replace(/^["']|["']$/g, "");
  if (!raw || raw.toLowerCase().includes("your_discord")) {
    return "";
  }
  return raw;
}

export async function GET(req: NextRequest) {
  if (isStagingEnvironment()) {
    const stagingCheck = validateStagingWebConfig();
    if (!stagingCheck.valid) {
      console.error("Staging configuration validation failed in OAuth callback route:", stagingCheck.errors);
      const safeOrigin = resolveTrustedAppOrigin(req);
      const safeTarget = new URL("/?error=discord_unavailable", safeOrigin);
      const response = NextResponse.redirect(safeTarget.toString(), 302);
      response.cookies.set(
        OAUTH_STATE_COOKIE_NAME,
        "",
        buildOAuthStateCookieOptions(isSecureOrigin(safeOrigin), 0)
      );
      return response;
    }
  }
  let baseUrl: string;
  let expectedRedirectUri: string;
  try {
    baseUrl = resolveTrustedAppOrigin(req);
    expectedRedirectUri = resolveTrustedDiscordRedirectUri(req);
  } catch (err) {
    console.error("OAuth callback configuration error resolving trusted origin:", err);
    return NextResponse.json(
      { success: false, error: "Authentication service misconfigured" },
      { status: 500 }
    );
  }

  const secureCookie = isSecureOrigin(baseUrl);

  const redirectWithClearedState = (relativePath: string): NextResponse => {
    const safeCheck = sanitizePostAuthRedirectPath(relativePath);
    const targetUrl = new URL(safeCheck.valid ? safeCheck.path : "/", baseUrl);
    const response = NextResponse.redirect(targetUrl.toString(), 302);
    response.cookies.set(
      OAUTH_STATE_COOKIE_NAME,
      "",
      buildOAuthStateCookieOptions(secureCookie, 0)
    );
    return response;
  };

  const url = req.nextUrl;
  const code = url.searchParams.get("code");
  const state = url.searchParams.get("state");
  const providerError = url.searchParams.get("error");

  if (providerError || !code || !code.trim()) {
    const safeErrorCode = providerError === "access_denied" ? "access_denied" : "cancelled";
    console.warn(`Discord OAuth callback cancelled or missing code (reason=${safeErrorCode})`);
    return redirectWithClearedState(`/?error=${safeErrorCode}`);
  }

  // 1. Verify mandatory CSRF State cookie binding + HMAC integrity + TTL + single-use nonce (B01-F01)
  const stateCookie = req.cookies.get(OAUTH_STATE_COOKIE_NAME)?.value;
  const stateVerification = verifyAndConsumeOAuthCallbackState({
    queryState: state,
    cookieState: stateCookie,
    expectedRedirectUri
  });

  if (!stateVerification.valid || !stateVerification.redirectUri) {
    console.warn(
      `OAuth callback state rejected (reason=${stateVerification.reason || "invalid_state"})`
    );
    return redirectWithClearedState("/?error=state_mismatch");
  }

  // 2. Fail-fast if Discord OAuth credentials are missing in server environment
  const clientId = resolveDiscordClientId();
  const clientSecret = resolveDiscordClientSecret();
  if (!clientId || !clientSecret) {
    console.error("Missing DISCORD_CLIENT_ID or DISCORD_CLIENT_SECRET in server environment!");
    return redirectWithClearedState("/?error=discord_unavailable");
  }

  try {
    // 3. Exchange authorization code for access_token
    let tokenRes: Response;
    try {
      tokenRes = await fetch("https://discord.com/api/v10/oauth2/token", {
        method: "POST",
        headers: {
          "Content-Type": "application/x-www-form-urlencoded"
        },
        body: new URLSearchParams({
          client_id: clientId,
          client_secret: clientSecret,
          grant_type: "authorization_code",
          code: code.trim(),
          redirect_uri: stateVerification.redirectUri
        }).toString(),
        cache: "no-store",
        signal: AbortSignal.timeout(DISCORD_OAUTH_TIMEOUT_MS)
      });
    } catch (fetchErr: any) {
      console.warn(
        `Discord token exchange network/timeout failure (reason=${fetchErr?.name || "NetworkError"})`
      );
      return redirectWithClearedState("/?error=discord_unavailable");
    }

    if (tokenRes.status === 429 || tokenRes.status >= 500) {
      console.warn(`Discord token endpoint temporary failure (status=${tokenRes.status})`);
      return redirectWithClearedState("/?error=discord_unavailable");
    }

    if (!tokenRes.ok) {
      console.warn(`Discord token exchange rejected (status=${tokenRes.status})`);
      return redirectWithClearedState("/?error=token_exchange_failed");
    }

    const tokenData = await tokenRes.json();
    const accessToken =
      typeof tokenData?.access_token === "string" ? tokenData.access_token.trim() : "";
    if (!accessToken) {
      console.warn("Discord token exchange returned empty access_token");
      return redirectWithClearedState("/?error=token_exchange_failed");
    }

    // 4. Fetch Discord User Profile (@me)
    let userRes: Response;
    try {
      userRes = await fetch("https://discord.com/api/v10/users/@me", {
        headers: {
          Authorization: `Bearer ${accessToken}`
        },
        cache: "no-store",
        signal: AbortSignal.timeout(DISCORD_OAUTH_TIMEOUT_MS)
      });
    } catch (fetchErr: any) {
      console.warn(
        `Discord @me profile fetch network/timeout failure (reason=${fetchErr?.name || "NetworkError"})`
      );
      return redirectWithClearedState("/?error=discord_unavailable");
    }

    if (userRes.status === 429 || userRes.status >= 500) {
      console.warn(`Discord @me endpoint temporary failure (status=${userRes.status})`);
      return redirectWithClearedState("/?error=discord_unavailable");
    }

    if (!userRes.ok) {
      console.warn(`Discord @me profile fetch failed (status=${userRes.status})`);
      return redirectWithClearedState("/?error=failed_to_fetch_user");
    }

    const discordUser = await userRes.json();
    const discordId = typeof discordUser?.id === "string" ? discordUser.id.trim() : "";
    if (!/^\d{5,22}$/.test(discordId)) {
      console.warn("Discord @me returned invalid user snowflake");
      return redirectWithClearedState("/?error=failed_to_fetch_user");
    }

    const discordUsername =
      typeof discordUser.username === "string" ? discordUser.username.trim().toLowerCase() : "";
    const globalName =
      typeof discordUser.global_name === "string" && discordUser.global_name.trim()
        ? discordUser.global_name.trim()
        : discordUsername;

    // 5. Verify Live Guild Membership & Roles (distinguishing 404 non-member vs 429/5xx/timeout)
    const guildCheck = await checkDiscordGuildMembership(discordId);
    if (guildCheck.status === "unavailable") {
      return redirectWithClearedState("/?error=discord_unavailable");
    }
    if (!guildCheck.inGuild) {
      console.warn(`Discord user ${discordId} attempted OAuth login while not in guild.`);
      return redirectWithClearedState("/?error=not_in_guild");
    }

    if (!supabase) {
      console.error("Supabase client is null (missing credentials)");
      return redirectWithClearedState("/?error=database_unavailable");
    }

    // 6. Look up Member in public.members strictly by immutable discord_id (B01-F05)
    // Never fall back to mutable discord_name or overwrite an existing member's discord_id.
    let matchedMember = null;
    const { data: byId, error: byIdErr } = await supabase
      .from("members")
      .select("id, ign, main_team_assignment, main_class, discord_id, discord_name, rank, status")
      .eq("discord_id", discordId)
      .limit(2)
      .maybeSingle();

    if (byIdErr) {
      if (byIdErr.code === "PGRST116") {
        console.warn("Ambiguous roster rows bound to the same discord_id during OAuth callback.");
        return redirectWithClearedState("/?error=invalid_roster_data");
      }
      console.error("Supabase roster lookup error during OAuth callback:", byIdErr.code || "db_error");
      return redirectWithClearedState("/?error=database_unavailable");
    }

    if (byId) {
      if (hasConflictingDiscordId(byId.discord_id, discordId)) {
        console.warn("Conflicting discord_id detected on roster row during OAuth callback.");
        return redirectWithClearedState("/?error=invalid_roster_data");
      }
      matchedMember = byId;
    }

    // 7. Pre-check existing web_account when unlisted on roster or inactive (honoring non-roster Owner/SuperAdmin & revocations)
    let preCheckedAccount: any = null;
    const needsPreAccountLookup =
      !matchedMember ||
      (typeof matchedMember.status === "string" && matchedMember.status.trim().toLowerCase() !== "active");

    if (needsPreAccountLookup) {
      try {
        const { data: preRows, error: preErr } = await supabase
          .from("web_accounts")
          .select("id, username, ign, role, role_override, discord_id, session_version")
          .eq("discord_id", discordId)
          .limit(2);
        if (preErr) {
          console.error("Failed to pre-query web_accounts during OAuth:", preErr.code || "db_error");
          return redirectWithClearedState("/?error=account_creation_failed");
        }
        if (preRows && preRows.length > 1) {
          console.warn("Ambiguous web_accounts rows bound to the same discord_id during OAuth.");
          return redirectWithClearedState("/?error=account_creation_failed");
        }
        preCheckedAccount = preRows && preRows.length > 0 ? preRows[0] : null;
      } catch {
        preCheckedAccount = null;
      }
    }

    // 7b. Centralized Guild & Roster Admission Evaluation (B01-F04)
    const admission = evaluatePortalAdmission({
      guildCheck,
      member: matchedMember,
      fallbackOfficerIgn:
        (preCheckedAccount?.ign && String(preCheckedAccount.ign).trim()) || globalName || discordUsername,
      serverVerifiedRole: preCheckedAccount?.role,
      roleOverride: preCheckedAccount?.role_override
    });

    if (!admission.allowed) {
      console.warn(
        `OAuth admission denied for Discord user ${discordId} (code=${admission.code})`
      );
      return redirectWithClearedState(`/?error=${encodeURIComponent(admission.redirectErrorCode)}`);
    }

    const ign = admission.resolvedIgn;
    const role = admission.role;
    const mainTeamAssignment = admission.mainTeamAssignment;

    // Sync mutable discord_name ONLY when the roster row is authoritatively bound to this discordId
    if (
      matchedMember?.id &&
      !hasConflictingDiscordId(matchedMember.discord_id, discordId) &&
      canBindDiscordIdentityToMember(
        matchedMember.discord_id !== undefined ? matchedMember : { discord_id: discordId },
        discordId
      )
    ) {
      const { error: memberSyncErr } = await supabase
        .from("members")
        .update({ discord_name: discordUsername })
        .eq("id", matchedMember.id);
      if (memberSyncErr) {
        console.warn("Non-fatal roster discord_name sync warning:", memberSyncErr.code || "sync_err");
      }
    }

    // 8. Upsert into public.web_accounts with checked persistence
    let existingAccount = preCheckedAccount;
    if (!needsPreAccountLookup) {
      const { data: accountRows, error: accountLookupErr } = await supabase
        .from("web_accounts")
        .select("id, username, ign, role, role_override, discord_id, session_version")
        .eq("discord_id", discordId)
        .limit(2);

      if (accountLookupErr) {
        console.error("Failed to query web_accounts during OAuth:", accountLookupErr.code || "db_error");
        return redirectWithClearedState("/?error=account_creation_failed");
      }

      if (accountRows && accountRows.length > 1) {
        console.warn("Ambiguous web_accounts rows bound to the same discord_id during OAuth.");
        return redirectWithClearedState("/?error=account_creation_failed");
      }

      existingAccount = accountRows && accountRows.length > 0 ? accountRows[0] : null;
    }

    let accountId = "";
    let accountUsername = "";
    let rawSessionVersion: unknown = 1;

    let effectiveRole: PortalRole = role;
    if (existingAccount) {
      accountId = existingAccount.id;
      accountUsername = existingAccount.username;
      rawSessionVersion = existingAccount.session_version;
      const isGodAdmin = isGodAdminAccount(existingAccount);
      effectiveRole = resolveEffectivePortalRole({
        isGodAdmin,
        dbRole: existingAccount.role,
        roleOverride: existingAccount.role_override,
        admissionRole: role,
        isOfficerException: admission.isOfficerException
      }).effectiveRole;
      const { error: updateErr } = await supabase
        .from("web_accounts")
        .update({
          discord_name: discordUsername,
          ign,
          role: effectiveRole,
          ...(matchedMember?.id ? { member_id: matchedMember.id } : {}),
          last_login_at: new Date().toISOString()
        })
        .eq("id", accountId);

      if (updateErr) {
        console.error("Failed to update web_account during OAuth:", updateErr.code || "db_error");
        return redirectWithClearedState("/?error=account_creation_failed");
      }
    } else {
      const baseUsername =
        (ign || discordUsername).toLowerCase().replace(/[^a-z0-9_]/g, "") ||
        `user_${discordId.slice(-4)}`;
      accountUsername = baseUsername;

      const { data: collidingRow } = await supabase
        .from("web_accounts")
        .select("id")
        .eq("username", accountUsername)
        .limit(1)
        .maybeSingle();

      if (collidingRow) {
        accountUsername = `${baseUsername}_${discordId.slice(-6)}`;
      }

      const { data: newAcc, error: insertErr } = await supabase
        .from("web_accounts")
        .insert({
          username: accountUsername,
          discord_id: discordId,
          discord_name: discordUsername,
          ign,
          role: effectiveRole,
          ...(matchedMember?.id ? { member_id: matchedMember.id } : {}),
          last_login_at: new Date().toISOString()
        })
        .select("id, username, session_version")
        .single();

      if (insertErr || !newAcc) {
        console.error("Failed to insert web_account during OAuth:", insertErr?.code || "db_error");
        return redirectWithClearedState("/?error=account_creation_failed");
      }
      accountId = newAcc.id;
      accountUsername = newAcc.username || accountUsername;
      rawSessionVersion = newAcc.session_version;
    }

    const accountSessionVersion = resolveEffectiveSessionVersion(
      rawSessionVersion,
      accountId,
      discordId
    );

    // 9. Issue Session Token & Clear Temporary OAuth State Cookie
    const authUser: AuthUser = {
      id: accountId,
      username: accountUsername,
      ign,
      discordId,
      discordName: discordUsername,
      role: effectiveRole,
      canManageAdmins: isGodAdminAccount({ id: accountId, username: accountUsername }) || effectiveRole === "superadmin",
      avatarUrl:
        typeof discordUser.avatar === "string" && /^[A-Za-z0-9_]+$/.test(discordUser.avatar)
          ? `https://cdn.discordapp.com/avatars/${discordId}/${discordUser.avatar}.png`
          : undefined,
      mainTeamAssignment,
      sessionVersion: accountSessionVersion
    };

    const sessionToken = createSessionToken(authUser, 14);
    const postAuthCheck = sanitizePostAuthRedirectPath(stateVerification.postAuthPath || "/");
    const destinationUrl = new URL(postAuthCheck.valid ? postAuthCheck.path : "/", baseUrl);

    const response = NextResponse.redirect(destinationUrl.toString(), 302);
    response.cookies.set(SESSION_COOKIE_NAME, sessionToken, {
      httpOnly: true,
      secure: secureCookie,
      sameSite: "lax",
      path: "/",
      maxAge: 14 * 24 * 3600
    });
    response.cookies.set(
      OAUTH_STATE_COOKIE_NAME,
      "",
      buildOAuthStateCookieOptions(secureCookie, 0)
    );

    return response;
  } catch (err: any) {
    console.error("OAuth callback exception:", err?.name || "Error");
    return redirectWithClearedState("/?error=server_error");
  }
}
