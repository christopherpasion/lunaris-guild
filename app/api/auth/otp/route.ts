import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import { supabase } from "@/src/lib/supabase";
import {
  checkDiscordGuildMembership,
  createSessionToken,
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

    // Read ONLY code (and optional ign/identifier) — never trust client-submitted role/officer/status claims
    const { code, ign, identifier } = body;

    if (!code || typeof code !== "string" || !/^\d{6}$/.test(code.trim())) {
      return NextResponse.json(
        { success: false, error: "Please enter a valid 6-digit PIN code." },
        { status: 400 }
      );
    }

    const rawSubject = ign !== undefined ? ign : identifier;
    if (
      rawSubject !== undefined &&
      rawSubject !== null &&
      (typeof rawSubject !== "string" || rawSubject.trim().length > 64)
    ) {
      return NextResponse.json(
        { success: false, error: "Invalid account identifier format." },
        { status: 400 }
      );
    }
    const cleanSubjectIgn = typeof rawSubject === "string" ? rawSubject.trim() : "";

    const cleanCode = code.trim();

    // 0. Distributed Rate-Limiting Check (B01-F06 — scoped per client source and optional subject;
    //    no shared global bucket that anonymous traffic could exhaust to DoS legitimate users)
    const clientSource = resolveRateLimitClientSource(request);
    const rateLimitBuckets = [
      {
        scope: "auth_otp_src",
        discriminator: clientSource.sourceId,
        maxAttempts: 8,
        windowSeconds: 900,
        blockSeconds: 900
      }
    ];
    if (cleanSubjectIgn) {
      rateLimitBuckets.push({
        scope: "auth_otp_ign",
        discriminator: cleanSubjectIgn.toLowerCase(),
        maxAttempts: 5,
        windowSeconds: 900,
        blockSeconds: 900
      });
    }
    const rateLimit = await enforceAuthRateLimit(supabase, rateLimitBuckets);
    if (!rateLimit.ok) {
      return buildRateLimitFailureResponse(rateLimit);
    }

    // 1. Pre-validate unused and unexpired OTP code without consuming before admission checks
    const verifyParams: Record<string, unknown> = {
      p_code: cleanCode,
      p_consume: false
    };
    if (cleanSubjectIgn) {
      verifyParams.p_ign = cleanSubjectIgn;
    }
    const { data: otps, error: otpErr } = await supabase.rpc("verify_portal_otp", verifyParams);
    const otp = otps && otps.length > 0 ? otps[0] : null;

    if (otpErr || !otp) {
      return NextResponse.json(
        {
          success: false,
          error: "Invalid or expired PIN code. Please generate a fresh code in Discord #member-portal."
        },
        { status: 401 }
      );
    }

    // 2. Fetch member row via secure RPC
    const { data: memberRows, error: memberErr } = await supabase.rpc("get_portal_member", {
      p_discord_id: otp.discord_id || null,
      p_ign: otp.ign || null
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

    const member = memberRows && memberRows.length > 0 ? memberRows[0] : null;
    const resolvedDiscordId = String(otp.discord_id || member?.discord_id || "").trim();
    if (!resolvedDiscordId) {
      return NextResponse.json(
        {
          success: false,
          code: "invalid_roster_data",
          error: "Access Denied: No Discord account is linked to this roster profile."
        },
        { status: 403 }
      );
    }

    // 3. Centralized Guild & Roster Admission Check (B01-F04 — preserves OTP on 503 Discord failure)
    let priorAccount: any = null;
    try {
      if (typeof (supabase as any)?.from === "function") {
        const { data: priorRows } = await supabase
          .from("web_accounts")
          .select("id, username, role, role_override")
          .eq("discord_id", resolvedDiscordId)
          .limit(1);
        if (Array.isArray(priorRows) && priorRows.length > 0) {
          priorAccount = priorRows[0];
        }
      }
    } catch {}

    const discordCheck = await checkDiscordGuildMembership(resolvedDiscordId);
    const admission = evaluatePortalAdmission({
      guildCheck: discordCheck,
      member,
      fallbackOfficerIgn: typeof otp.ign === "string" ? otp.ign : null,
      serverVerifiedRole: priorAccount?.role,
      roleOverride: priorAccount?.role_override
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

    // 4. Atomically consume OTP and upsert web_accounts in a single DB transaction (B01-F07)
    const resolvedDiscordName =
      (member && typeof member.discord_name === "string" && member.discord_name.trim()) ||
      discordCheck.username ||
      admission.resolvedIgn;

    const { data: redeemedRows, error: redeemErr } = await supabase.rpc("redeem_portal_otp_for_account", {
      p_otp_id: otp.id,
      p_discord_id: resolvedDiscordId,
      p_ign: admission.resolvedIgn,
      p_discord_name: resolvedDiscordName,
      p_role: admission.role,
      p_mode: "login",
      p_password_hash: null,
      p_allow_passwordless_activation: false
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
            error: "Invalid or expired PIN code. Please generate a fresh code in Discord #member-portal."
          },
          { status: 401 }
        );
      }
      console.error("Atomic OTP login redemption failed:", redeemErr?.code || "empty_result");
      return NextResponse.json(
        { success: false, error: "Failed to authenticate PIN" },
        { status: 500 }
      );
    }

    // 5. Issue Session Token & Set Cookie with SuperAdmin, GodAdmin & role_override Preservation
    const isGodAdmin = isGodAdminAccount({
      id: redeemedAccount.account_id,
      username: redeemedAccount.username
    });

    const { effectiveRole } = resolveEffectivePortalRole({
      isGodAdmin,
      dbRole: priorAccount?.role === "superadmin" ? "superadmin" : redeemedAccount.role,
      roleOverride: priorAccount?.role_override,
      admissionRole: admission.role,
      isOfficerException: admission.isOfficerException
    });

    if (effectiveRole !== redeemedAccount.role && typeof (supabase as any)?.from === "function") {
      try {
        await supabase
          .from("web_accounts")
          .update({ role: effectiveRole })
          .eq("id", redeemedAccount.account_id);
      } catch (roleRestoreErr) {
        console.error("Failed to sync effectiveRole in web_accounts during OTP login:", roleRestoreErr);
      }
    }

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
      discordName: redeemedAccount.discord_name || resolvedDiscordName,
      role: effectiveRole,
      canManageAdmins: isGodAdmin || effectiveRole === "superadmin",
      mainTeamAssignment: admission.mainTeamAssignment,
      sessionVersion: accountSessionVersion
    };

    const sessionToken = createSessionToken(authUser, 14);
    const cookieStore = await cookies();
    cookieStore.set(SESSION_COOKIE_NAME, sessionToken, {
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
    console.error("OTP authentication error:", err?.name || "Error");
    return NextResponse.json(
      { success: false, error: "Failed to authenticate PIN" },
      { status: 500 }
    );
  }
}
