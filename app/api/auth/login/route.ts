import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import {
  verifyPassword,
  createSessionToken,
  checkDiscordGuildMembership,
  resolveEffectiveSessionVersion,
  isGodAdminAccount,
  SESSION_COOKIE_NAME,
  AuthUser,
  PortalRole
} from "@/src/lib/auth";
import {
  escapeIlikePattern,
  evaluatePortalAdmission,
  isExactCaseInsensitiveMatch,
  isSecureCookieRequest,
  resolveEffectivePortalRole,
  sanitizePostgrestFilterLiteral
} from "@/src/lib/auth-policy";
import { supabase } from "@/src/lib/supabase";
import { logAuditEvent } from "@/src/lib/audit";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { parseJsonObjectBody } from "@/src/lib/request-validation";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

// Precomputed bcrypt cost-10 dummy hash used to equalize response timing when an unknown identifier is submitted
const DUMMY_PASSWORD_BCRYPT_HASH =
  "$2b$10$N9qo8uLOickgx2ZMRZoMyeIjZAgcfl7p92ldGxad68LJZdL17lhWy";

export async function POST(request: Request) {
  const originCheck = validateRequestOrigin(request);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "The service is unavailable. Try again later." }, { status: 503 });
    }

    const parsedBody = await parseJsonObjectBody(request, { maxBytes: 16384 });
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;

    // Read ONLY identifier & password — never trust client-submitted role/officer/status claims
    const { identifier, password } = body;

    if (typeof identifier !== "string" || typeof password !== "string" || !identifier.trim() || !password) {
      return NextResponse.json(
        { success: false, error: "Please enter your Username / IGN and Password." },
        { status: 400 }
      );
    }

    const cleanIdentifier = identifier.trim();
    if (cleanIdentifier.length > 128 || password.length > 128) {
      return NextResponse.json(
        { success: false, error: "Invalid Username / IGN or Password length." },
        { status: 400 }
      );
    }
    const safeIdentifier = sanitizePostgrestFilterLiteral(cleanIdentifier);
    if (!safeIdentifier || !/[a-zA-Z0-9]/.test(cleanIdentifier)) {
      return NextResponse.json(
        { success: false, error: "Please enter a valid Username or IGN." },
        { status: 400 }
      );
    }

    // 0. Distributed Rate-Limiting Check (B01-F06 — evaluated BEFORE account lookup to prevent enumeration)
    const clientSource = resolveRateLimitClientSource(request);
    const rateLimit = await enforceAuthRateLimit(supabase, [
      {
        scope: "auth_login_id",
        discriminator: cleanIdentifier.toLowerCase(),
        maxAttempts: 5,
        windowSeconds: 900,
        blockSeconds: 900
      },
      {
        scope: "auth_login_src",
        discriminator: clientSource.sourceId,
        maxAttempts: 15,
        windowSeconds: 900,
        blockSeconds: 900
      }
    ]);
    if (!rateLimit.ok) {
      return buildRateLimitFailureResponse(rateLimit);
    }

    // 1. Find account in public.web_accounts by authoritative username or ign (never mutable discord_name)
    const { data: rawAccounts, error: findErr } = await supabase
      .from("web_accounts")
      .select("*")
      .or(`username.ilike.${safeIdentifier},ign.ilike.${safeIdentifier}`)
      .limit(2);

    if (findErr) {
      console.error("Login web_accounts lookup error:", findErr.code || "db_error");
      return NextResponse.json(
        { success: false, error: "Authentication service is temporarily unavailable. Please try again." },
        { status: 503 }
      );
    }

    const accounts = Array.isArray(rawAccounts)
      ? rawAccounts.filter(
          (acc) =>
            isExactCaseInsensitiveMatch(acc?.username, cleanIdentifier) ||
            isExactCaseInsensitiveMatch(acc?.ign, cleanIdentifier)
        )
      : [];

    if (accounts.length > 1) {
      console.warn("Ambiguous web_accounts match rejected during password login.");
      return NextResponse.json(
        {
          success: false,
          code: "invalid_roster_data",
          error: "Access Denied: Multiple accounts matched this identifier. Please sign in with Discord."
        },
        { status: 403 }
      );
    }

    if (accounts.length === 0) {
      await verifyPassword(password, DUMMY_PASSWORD_BCRYPT_HASH);

      await logAuditEvent({
        category: "SECURITY",
        action: "LOGIN_FAILED_UNKNOWN_USER",
        actorIgn: cleanIdentifier,
        actorRole: "unknown",
        targetName: cleanIdentifier,
        details: { reason: "User not found in web_accounts" },
        request
      });

      return NextResponse.json(
        { success: false, error: "Invalid credentials. Verify your IGN and password." },
        { status: 401 }
      );
    }

    const account = accounts[0];

    if (!account.password_hash) {
      await verifyPassword(password, DUMMY_PASSWORD_BCRYPT_HASH);

      await logAuditEvent({
        category: "SECURITY",
        action: "LOGIN_FAILED_UNACTIVATED",
        actorIgn: account.ign,
        actorRole: "member",
        targetName: account.ign,
        details: { username: account.username, reason: "Account has not set a password yet" },
        request
      });

      return NextResponse.json(
        { success: false, error: "Invalid credentials. Verify your IGN and password." },
        { status: 401 }
      );
    }

    // 2. Verify password
    const passwordMatch = await verifyPassword(password, account.password_hash);
    if (!passwordMatch) {
      await logAuditEvent({
        category: "SECURITY",
        action: "LOGIN_FAILED_BAD_PASSWORD",
        actorIgn: account.ign,
        actorRole: "member",
        targetName: account.ign,
        details: { username: account.username, reason: "Incorrect password entered" },
        request
      });

      return NextResponse.json(
        { success: false, error: "Invalid credentials. Verify your IGN and password." },
        { status: 401 }
      );
    }

    const linkedDiscordId = typeof account.discord_id === "string" ? account.discord_id.trim() : "";
    if (!linkedDiscordId) {
      return NextResponse.json(
        {
          success: false,
          code: "invalid_roster_data",
          error: "Access Denied: Your web account is not linked to a verified Discord profile."
        },
        { status: 403 }
      );
    }

    // 3 & 4. Live Discord Guild Gatekeeper Check + Authoritative Roster Lookup in parallel
    const [discordCheck, rpcResult] = await Promise.all([
      checkDiscordGuildMembership(linkedDiscordId),
      supabase.rpc("get_portal_member", {
        p_discord_id: linkedDiscordId,
        p_ign: typeof account.ign === "string" ? account.ign.trim() : null
      })
    ]);

    let memberRow = null;
    if (discordCheck.status !== "unavailable" && discordCheck.inGuild) {
      const { data: rpcRows, error: rpcErr } = rpcResult || {};

      if (rpcErr) {
        if (rpcErr.code === "42883") {
          const { data: fallbackMember, error: fallbackErr } = await supabase
            .from("members")
            .select("id, ign, discord_id, discord_name, main_class, rank, status, main_team_assignment")
            .eq("discord_id", linkedDiscordId)
            .limit(1)
            .maybeSingle();

          if (fallbackErr) {
            return NextResponse.json(
              {
                success: false,
                code: "roster_unavailable",
                error: "Roster verification is temporarily unavailable. Please try again."
              },
              { status: 503 }
            );
          }
          memberRow = fallbackMember;
        } else {
          return NextResponse.json(
            {
              success: false,
              code: "roster_unavailable",
              error: "Roster verification is temporarily unavailable. Please try again."
            },
            { status: 503 }
          );
        }
      } else {
        memberRow = Array.isArray(rpcRows) && rpcRows.length > 0 ? rpcRows[0] : null;
      }
    }

    // 5. Centralized Guild & Roster Admission Evaluation (B01-F04)
    const admission = evaluatePortalAdmission({
      guildCheck: discordCheck,
      member: memberRow,
      fallbackOfficerIgn: typeof account.ign === "string" ? account.ign : null,
      serverVerifiedRole: account.role,
      roleOverride: account.role_override
    });

    if (!admission.allowed) {
      if (admission.isTemporaryFailure) {
        const headers: Record<string, string> = {};
        if (admission.retryAfterSeconds) {
          headers["Retry-After"] = String(admission.retryAfterSeconds);
        }
        return NextResponse.json(
          {
            success: false,
            code: admission.code,
            error: admission.publicMessage
          },
          { status: admission.httpStatus, headers }
        );
      }

      await logAuditEvent({
        category: "SECURITY",
        action: admission.code === "not_in_guild" ? "LOGIN_BLOCKED_DISCORD" : "LOGIN_BLOCKED_INACTIVE",
        actorIgn: account.ign,
        actorRole: "member",
        targetName: account.ign,
        details: { code: admission.code },
        request
      });

      return NextResponse.json(
        {
          success: false,
          code: admission.code,
          error: admission.publicMessage
        },
        { status: admission.httpStatus }
      );
    }

    const isGodAdmin = isGodAdminAccount(account);
    const { effectiveRole } = resolveEffectivePortalRole({
      isGodAdmin,
      dbRole: account.role,
      roleOverride: account.role_override,
      admissionRole: admission.role,
      isOfficerException: admission.isOfficerException
    });

    // 6. Update last login & verified server-derived role in database
    const { error: updateErr } = await supabase
      .from("web_accounts")
      .update({
        ign: admission.resolvedIgn,
        role: effectiveRole,
        last_login_at: new Date().toISOString()
      })
      .eq("id", account.id);

    if (updateErr) {
      console.error("Failed to update web_accounts on password login:", updateErr.code || "db_error");
      return NextResponse.json(
        { success: false, error: "Sign in failed. Please try again." },
        { status: 500 }
      );
    }

    const accountSessionVersion = resolveEffectiveSessionVersion(
      account.session_version,
      account.id,
      linkedDiscordId
    );

    const authUser: AuthUser = {
      id: account.id,
      username: account.username,
      ign: admission.resolvedIgn,
      discordId: linkedDiscordId,
      discordName: account.discord_name || discordCheck.username || "",
      role: effectiveRole,
      canManageAdmins: isGodAdmin || effectiveRole === "superadmin",
      mainTeamAssignment: admission.mainTeamAssignment,
      sessionVersion: accountSessionVersion
    };

    // 7. Create session token and set cookie
    const token = createSessionToken(authUser, 14);
    const cookieStore = await cookies();
    cookieStore.set(SESSION_COOKIE_NAME, token, {
      httpOnly: true,
      secure: isSecureCookieRequest(request),
      sameSite: "lax",
      maxAge: 14 * 24 * 60 * 60,
      path: "/"
    });

    await logAuditEvent({
      category: "AUTH",
      action: "LOGIN_SUCCESS",
      actorIgn: admission.resolvedIgn,
      actorRole: effectiveRole,
      targetName: admission.resolvedIgn,
      mandatory: true,
      details: {
        username: account.username,
        role: effectiveRole,
        team: admission.mainTeamAssignment
      },
      request
    });

    return NextResponse.json({
      success: true,
      user: authUser
    });
  } catch (err: any) {
    console.error("Login route error:", err?.name || "Error");
    return NextResponse.json(
      { success: false, error: "Sign in failed. Please try again." },
      { status: 500 }
    );
  }
}
