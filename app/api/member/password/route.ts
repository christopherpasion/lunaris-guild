import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import {
  SESSION_COOKIE_NAME,
  buildSessionFailureResponse,
  createSessionToken,
  getAccountMinSessionVersion,
  hashPassword,
  normalizeSessionVersion,
  recordAccountSessionVersionFloor,
  revokeSessionToken,
  validateServerSession,
  verifyPassword
} from "@/src/lib/auth";
import { isSecureCookieRequest } from "@/src/lib/auth-policy";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { parseJsonObjectBody } from "@/src/lib/request-validation";
import { supabase } from "@/src/lib/supabase";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

export async function POST(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: false,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const sessionUser = validatedSession.user;

    const parsedBody = await parseJsonObjectBody(req, { maxBytes: 16384 });
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;

    const { currentPassword, newPassword } = body;

    if (
      !newPassword ||
      typeof newPassword !== "string" ||
      newPassword.trim().length < 6 ||
      newPassword.length > 128
    ) {
      return NextResponse.json(
        { success: false, error: "New password must be between 6 and 128 characters." },
        { status: 400 }
      );
    }

    if (
      currentPassword !== undefined &&
      currentPassword !== null &&
      (typeof currentPassword !== "string" || currentPassword.length > 128)
    ) {
      return NextResponse.json(
        { success: false, error: "Invalid current password format." },
        { status: 400 }
      );
    }

    const account = validatedSession.account;
    if (!account || !account.id) {
      return NextResponse.json({ success: false, error: "Account record not found" }, { status: 404 });
    }

    // Distributed Rate-Limiting Check (B01-F06 — per account + per client source)
    const clientSource = resolveRateLimitClientSource(req);
    const rateLimit = await enforceAuthRateLimit(supabase, [
      {
        scope: "member_password_account",
        discriminator: String(account.id || sessionUser.id || sessionUser.discordId),
        maxAttempts: 5,
        windowSeconds: 900,
        blockSeconds: 900
      },
      {
        scope: "member_password_src",
        discriminator: clientSource.sourceId,
        maxAttempts: 10,
        windowSeconds: 900,
        blockSeconds: 900
      }
    ]);
    if (!rateLimit.ok) {
      return buildRateLimitFailureResponse(rateLimit);
    }

    // If an existing password hash exists, require valid current password verification
    if (account.password_hash) {
      if (!currentPassword || typeof currentPassword !== "string") {
        return NextResponse.json({ success: false, error: "Current password is required." }, { status: 400 });
      }
      const valid = await verifyPassword(currentPassword, account.password_hash);
      if (!valid) {
        return NextResponse.json({ success: false, error: "Incorrect current password." }, { status: 400 });
      }
    }

    // Increment session_version to revoke all other active sessions for this account (B01-F02)
    const nextSessionVersion =
      Math.max(
        normalizeSessionVersion(account.session_version),
        getAccountMinSessionVersion(account.id, account.discord_id || sessionUser.discordId)
      ) + 1;

    // Hash and update password + session_version atomically on web_accounts
    const newHash = await hashPassword(newPassword.trim());
    const { error: updateErr } = await supabase
      .from("web_accounts")
      .update({
        password_hash: newHash,
        session_version: nextSessionVersion,
        revoked_jtis: [],
        updated_at: new Date().toISOString()
      })
      .eq("id", account.id);

    if (updateErr) {
      return NextResponse.json(
        { success: false, error: "Failed to update password." },
        { status: 500 }
      );
    }

    // Advance in-memory session_version floor and revoke old token string
    recordAccountSessionVersionFloor({
      accountId: account.id,
      discordId: account.discord_id || sessionUser.discordId,
      minSessionVersion: nextSessionVersion
    });
    if (validatedSession.rawToken) {
      revokeSessionToken(validatedSession.rawToken);
    }

    // Issue rotated session token bound to the new session_version for the current device
    const rotatedToken = createSessionToken(
      {
        ...sessionUser,
        sessionVersion: nextSessionVersion,
        jti: undefined
      },
      14
    );
    const secure = isSecureCookieRequest(req);
    const cookieStore = await cookies();
    cookieStore.set(SESSION_COOKIE_NAME, rotatedToken, {
      httpOnly: true,
      secure,
      sameSite: "lax",
      maxAge: 14 * 24 * 60 * 60,
      path: "/"
    });

    const response = NextResponse.json({
      success: true,
      sessionVersion: nextSessionVersion,
      message: account.password_hash
        ? "Password updated successfully. All other active sessions have been signed out."
        : "Initial password set successfully."
    });
    response.cookies.set(SESSION_COOKIE_NAME, rotatedToken, {
      httpOnly: true,
      secure,
      sameSite: "lax",
      maxAge: 14 * 24 * 60 * 60,
      path: "/"
    });
    return response;
  } catch (err: any) {
    console.error("Password update error:", err);
    return NextResponse.json({ success: false, error: "Failed to update password." }, { status: 500 });
  }
}
