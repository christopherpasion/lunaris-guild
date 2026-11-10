import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import {
  hashPassword,
  createSessionToken,
  checkDiscordGuildMembership,
  resolveEffectiveSessionVersion,
  SESSION_COOKIE_NAME,
  AuthUser
} from "@/src/lib/auth";
import { isGodAdminAccount } from "@/src/lib/godadmin";
import {
  evaluatePortalAdmission,
  isSecureCookieRequest,
  resolveEffectivePortalRole
} from "@/src/lib/auth-policy";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { parseJsonObjectBody } from "@/src/lib/request-validation";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import { supabase } from "@/src/lib/supabase";

export const dynamic = "force-dynamic";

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

    // Read ONLY ign, password, confirmPassword, code — never trust client-submitted role/status claims
    const { ign, password, confirmPassword, code } = body;

    if (
      typeof ign !== "string" ||
      typeof password !== "string" ||
      typeof code !== "string" ||
      !ign.trim() ||
      !password ||
      !code.trim()
    ) {
      return NextResponse.json(
        { success: false, error: "Please provide your in-game name (IGN), password, and 6-digit PIN code." },
        { status: 400 }
      );
    }

    const cleanIgn = ign.trim();
    if (cleanIgn.length > 64) {
      return NextResponse.json(
        { success: false, error: "In-game name (IGN) must not exceed 64 characters." },
        { status: 400 }
      );
    }

    const cleanCode = code.trim();
    if (cleanCode.length !== 6 || !/^\d{6}$/.test(cleanCode)) {
      return NextResponse.json(
        { success: false, error: "A valid 6-digit PIN code generated in Discord #member-portal is required." },
        { status: 400 }
      );
    }

    if (password.length < 6 || password.length > 128) {
      return NextResponse.json(
        { success: false, error: "Password must be between 6 and 128 characters long." },
        { status: 400 }
      );
    }

    if (
      confirmPassword !== undefined &&
      confirmPassword !== null &&
      (typeof confirmPassword !== "string" || password !== confirmPassword)
    ) {
      return NextResponse.json(
        { success: false, error: "Passwords do not match." },
        { status: 400 }
      );
    }

    // 0. Distributed Rate-Limiting Check (B01-F06 — evaluated BEFORE roster/OTP lookup to prevent enumeration)
    const clientSource = resolveRateLimitClientSource(request);
    const rateLimit = await enforceAuthRateLimit(supabase, [
      {
        scope: "auth_register_ign",
        discriminator: cleanIgn.toLowerCase(),
        maxAttempts: 8,
        windowSeconds: 900,
        blockSeconds: 900
      },
      {
        scope: "auth_register_src",
        discriminator: clientSource.sourceId,
        maxAttempts: 12,
        windowSeconds: 900,
        blockSeconds: 900
      }
    ]);
    if (!rateLimit.ok) {
      return buildRateLimitFailureResponse(rateLimit);
    }

    // 1. Verify IGN exists on the official guild roster via secure RPC
    const { data: memberRows, error: memberErr } = await supabase.rpc("get_portal_member", {
      p_discord_id: null,
      p_ign: cleanIgn
    });

    if (memberErr) {
      return NextResponse.json(
        {
          success: false,
          code: "roster_unavailable",
          error: "Roster verification is temporarily unavailable. Please try again."
        },
        { status: 503 }
      );
    }

    if (Array.isArray(memberRows) && memberRows.length > 1) {
      return NextResponse.json(
        {
          success: false,
          code: "invalid_roster_data",
          error: "Access Denied: Multiple roster records matched this IGN. Please contact an Officer."
        },
        { status: 403 }
      );
    }

    const member = memberRows && memberRows.length > 0 ? memberRows[0] : null;
    if (!member) {
      return NextResponse.json(
        {
          success: false,
          error: `IGN "${cleanIgn}" is not registered on the Lunaris guild roster. Please check your spelling or contact Officers on Discord.`
        },
        { status: 404 }
      );
    }

    const memberDiscordId = typeof member.discord_id === "string" ? member.discord_id.trim() : "";
    if (!memberDiscordId) {
      return NextResponse.json(
        {
          success: false,
          error: `No Discord ID is linked to IGN "${cleanIgn}". Please ask an Officer to update your Discord profile in the roster.`
        },
        { status: 400 }
      );
    }

    const memberIgn = typeof member.ign === "string" ? member.ign.trim() : "";
    if (!memberIgn || memberIgn.toLowerCase() !== cleanIgn.toLowerCase()) {
      return NextResponse.json(
        {
          success: false,
          code: "invalid_roster_data",
          error: "Access Denied: Your guild roster record is incomplete or invalid. Please contact an Officer."
        },
        { status: 403 }
      );
    }

    // 2. Validate Ownership via subject-bound 6-Digit OTP RPC (p_consume: false preserves PIN on temporary outage)
    const { data: otps, error: otpErr } = await supabase.rpc("verify_portal_otp", {
      p_code: cleanCode,
      p_consume: false,
      p_discord_id: memberDiscordId,
      p_ign: memberIgn
    });
    const otpRecord = otps && otps.length > 0 ? otps[0] : null;

    if (otpErr || !otpRecord) {
      return NextResponse.json(
        {
          success: false,
          error: "Invalid or expired PIN code. Please generate a fresh code in Discord #member-portal."
        },
        { status: 401 }
      );
    }

    // Bind activation strictly to the verified immutable Discord identity (never IGN/username fallback)
    const otpDiscordId = typeof otpRecord.discord_id === "string" ? otpRecord.discord_id.trim() : "";
    const otpMatchesMember = Boolean(otpDiscordId) && otpDiscordId === memberDiscordId;

    if (!otpMatchesMember) {
      return NextResponse.json(
        {
          success: false,
          error: "Access Denied: The provided PIN code does not belong to this account."
        },
        { status: 403 }
      );
    }

    // 3. Fast pre-check if already activated with a password (passwordless accounts with password_hash IS NULL are permitted — B01-F03)
    const { data: existingAccount, error: existingAccErr } = await supabase
      .from("web_accounts")
      .select("id, username, discord_id, ign, role, role_override, password_hash")
      .eq("discord_id", memberDiscordId)
      .limit(1)
      .maybeSingle();

    if (existingAccErr) {
      return NextResponse.json(
        {
          success: false,
          code: "database_unavailable",
          error: "Account verification is temporarily unavailable. Please try again."
        },
        { status: 503 }
      );
    }

    if (existingAccount) {
      const existingAccDiscordId =
        typeof existingAccount.discord_id === "string" ? existingAccount.discord_id.trim() : "";
      if (!existingAccDiscordId || existingAccDiscordId !== memberDiscordId) {
        return NextResponse.json(
          {
            success: false,
            code: "account_ownership_conflict",
            error: "Access Denied: Account identity conflict detected. Please contact an Officer."
          },
          { status: 403 }
        );
      }

      const hasExistingPassword =
        typeof existingAccount.password_hash === "string" &&
        existingAccount.password_hash.trim().length > 0;
      if (hasExistingPassword) {
        return NextResponse.json(
          {
            success: false,
            error: `Account for ${cleanIgn} is already activated! Please log in using your password.`
          },
          { status: 400 }
        );
      }
    }

    // 4. Centralized Guild & Roster Admission Check (B01-F04 — blocks Inactive/Retired/non-guild; preserves OTP on 503)
    const discordCheck = await checkDiscordGuildMembership(memberDiscordId);
    const admission = evaluatePortalAdmission({
      guildCheck: discordCheck,
      member
    });

    if (!admission.allowed) {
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

    // 5. Atomically consume OTP and create or activate passwordless web_accounts row in a single DB transaction (B01-F07 / B01-F03)
    const hashedPassword = await hashPassword(password);

    const { data: redeemedRows, error: redeemErr } = await supabase.rpc("redeem_portal_otp_for_account", {
      p_otp_id: otpRecord.id,
      p_discord_id: memberDiscordId,
      p_ign: admission.resolvedIgn,
      p_discord_name: member.discord_name || discordCheck.username || admission.resolvedIgn,
      p_role: admission.role,
      p_mode: "register",
      p_password_hash: hashedPassword,
      p_allow_passwordless_activation: true
    });

    const redeemedAccount = Array.isArray(redeemedRows)
      ? redeemedRows[0]
      : redeemedRows ?? null;

    if (redeemErr || !redeemedAccount) {
      const errCodeMsg = String(redeemErr?.message || "");
      if (errCodeMsg.includes("OTP_INVALID_OR_CONSUMED")) {
        return NextResponse.json(
          {
            success: false,
            error: "Invalid, expired, or already-used PIN code. Please generate a fresh code in Discord #member-portal."
          },
          { status: 401 }
        );
      }
      if (errCodeMsg.includes("ACCOUNT_ALREADY_ACTIVATED")) {
        return NextResponse.json(
          {
            success: false,
            error: `Account for ${cleanIgn} is already activated! Please log in using your password.`
          },
          { status: 400 }
        );
      }
      if (errCodeMsg.includes("ACCOUNT_OWNERSHIP_CONFLICT")) {
        return NextResponse.json(
          {
            success: false,
            code: "account_ownership_conflict",
            error: "Access Denied: Account identity conflict detected. Please contact an Officer."
          },
          { status: 403 }
        );
      }
      console.error("Atomic OTP registration redemption failed:", redeemErr?.code || "empty_result");
      return NextResponse.json(
        { success: false, error: "Failed to activate account. Please try again." },
        { status: 500 }
      );
    }

    const isGodAdmin = isGodAdminAccount({
      id: redeemedAccount.account_id,
      username: redeemedAccount.username
    });
    const { effectiveRole: resolvedRole } = resolveEffectivePortalRole({
      isGodAdmin,
      dbRole: existingAccount?.role === "superadmin" ? "superadmin" : redeemedAccount.role,
      roleOverride: existingAccount?.role_override,
      admissionRole: admission.role,
      isOfficerException: admission.isOfficerException
    });
    const accountSessionVersion = resolveEffectiveSessionVersion(
      redeemedAccount.session_version,
      redeemedAccount.account_id,
      redeemedAccount.discord_id
    );
    const authUser: AuthUser = {
      id: redeemedAccount.account_id,
      username: redeemedAccount.username,
      ign: redeemedAccount.ign,
      discordId: redeemedAccount.discord_id,
      discordName: redeemedAccount.discord_name || "",
      role: resolvedRole,
      canManageAdmins: isGodAdmin || resolvedRole === "superadmin",
      mainTeamAssignment: admission.mainTeamAssignment,
      sessionVersion: accountSessionVersion
    };

    // 6. Issue session cookie
    const token = createSessionToken(authUser, 14);
    const cookieStore = await cookies();
    cookieStore.set(SESSION_COOKIE_NAME, token, {
      httpOnly: true,
      secure: isSecureCookieRequest(request),
      sameSite: "lax",
      maxAge: 14 * 24 * 60 * 60,
      path: "/"
    });

    return NextResponse.json({
      success: true,
      user: authUser
    });
  } catch (err: any) {
    console.error("Register activation error:", err?.name || "Error");
    return NextResponse.json(
      { success: false, error: "Failed to activate account" },
      { status: 500 }
    );
  }
}
