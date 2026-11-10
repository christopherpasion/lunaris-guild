import { NextRequest, NextResponse } from "next/server";
import crypto from "crypto";
import { supabase } from "@/src/lib/supabase";
import {
  checkDiscordGuildMembership,
  createSessionToken,
  resolveEffectiveSessionVersion,
  verifySessionToken,
  SESSION_COOKIE_NAME,
  AuthUser
} from "@/src/lib/auth";
import { isGodAdminAccount } from "@/src/lib/godadmin";
import {
  evaluatePortalAdmission,
  isSecureOrigin,
  resolveEffectivePortalRole,
  resolveTrustedAppOrigin
} from "@/src/lib/auth-policy";
import {
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

function escapeHtml(str: string): string {
  return str
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

export async function HEAD() {
  return new NextResponse(null, {
    status: 200,
    headers: {
      "Cache-Control": "no-store, no-cache, must-revalidate",
    },
  });
}

/**
 * Step 1: GET /api/auth/token?token=...
 * Safe & Idempotent Pre-Validation:
 * - Does NOT consume or invalidate the one-time magic-link token.
 * - Shields against Discordbot and link-unfurl crawlers.
 * - Validates roster status and guild admission.
 * - Renders a secure, user-initiated confirmation page with POST form.
 */
export async function GET(req: NextRequest) {
  let baseUrl: string;
  try {
    baseUrl = resolveTrustedAppOrigin(req);
  } catch (err) {
    console.error("Token auth configuration error resolving trusted origin:", err);
    return NextResponse.json(
      { success: false, error: "Authentication service misconfigured" },
      { status: 500 }
    );
  }

  // 1. Defense against Crawlers, Link Unfurlers & Bots (B01-F09 / TASK-MAGIC-LINK)
  const userAgent = (req.headers.get("user-agent") || "").toLowerCase();
  const isCrawler =
    userAgent.includes("discordbot") ||
    userAgent.includes("slackbot") ||
    userAgent.includes("twitterbot") ||
    userAgent.includes("facebookexternalhit") ||
    userAgent.includes("whatsapp") ||
    userAgent.includes("telegrambot") ||
    userAgent.includes("applebot") ||
    userAgent.includes("googlebot") ||
    userAgent.includes("bingbot") ||
    userAgent.includes("preview");

  const isPrefetch =
    req.headers.get("purpose") === "prefetch" ||
    req.headers.get("sec-purpose") === "prefetch" ||
    req.headers.get("x-purpose") === "preview" ||
    req.headers.get("x-moz") === "prefetch";

  if (isCrawler || isPrefetch || req.method === "HEAD") {
    return new NextResponse(
      `<!DOCTYPE html><html><head><title>LUNARIS Member Portal</title><meta property="og:title" content="LUNARIS Member Portal"><meta property="og:description" content="LUNARIS Guild Portal 1-Click Login"></head><body>Sign-in preview</body></html>`,
      {
        status: 200,
        headers: {
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "no-store, no-cache, must-revalidate",
        },
      }
    );
  }

  // 2. Passthrough for already-authenticated sessions (prevents error display on double-clicks or refreshes)
  const existingSessionCookie = req.cookies.get(SESSION_COOKIE_NAME)?.value;
  let activeSessionUser: AuthUser | null = null;
  if (existingSessionCookie) {
    try {
      activeSessionUser = verifySessionToken(existingSessionCookie);
    } catch {
      activeSessionUser = null;
    }
  }

  const token = req.nextUrl.searchParams.get("token");

  if (!token) {
    if (activeSessionUser) {
      return NextResponse.redirect(`${baseUrl}/`, 302);
    }
    return NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("missing_portal_token")}`);
  }

  if (!supabase) {
    if (activeSessionUser) {
      return NextResponse.redirect(`${baseUrl}/`, 302);
    }
    return NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("database_unconfigured")}`);
  }

  try {
    // 3. Distributed Rate-Limiting Check (B01-F06)
    const clientSource = resolveRateLimitClientSource(req);
    const rateLimit = await enforceAuthRateLimit(supabase, [
      {
        scope: "auth_token_src",
        discriminator: clientSource.sourceId,
        maxAttempts: 10,
        windowSeconds: 900,
        blockSeconds: 900
      }
    ]);
    if (!rateLimit.ok) {
      const errParam =
        rateLimit.status === 429 ? "too_many_requests" : "auth_service_unavailable";
      return NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent(errParam)}`);
    }

    // 4. Pre-validate unused and unexpired token without consuming (p_consume: false)
    const { data: otps, error: otpErr } = await supabase.rpc("verify_portal_token", {
      p_token: token.trim(),
      p_consume: false
    });
    const otp = otps && otps.length > 0 ? otps[0] : null;

    if (otpErr) {
      console.error("Token auth database error executing verify_portal_token:", otpErr.code || "unknown");
      if (activeSessionUser) {
        return NextResponse.redirect(`${baseUrl}/`, 302);
      }
      return NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("database_unavailable")}`);
    }

    if (!otp) {
      if (activeSessionUser) {
        return NextResponse.redirect(`${baseUrl}/`, 302);
      }

      let alreadyConsumed = false;
      try {
        if (typeof (supabase as any).from === "function") {
          const tokenHash = crypto.createHash("sha256").update(token.trim()).digest("hex");
          const { data: matchedRows } = await supabase
            .from("portal_otps")
            .select("id, used")
            .eq("token_hash", tokenHash)
            .order("created_at", { ascending: false })
            .limit(1);

          if (matchedRows && matchedRows.length > 0 && matchedRows[0].used) {
            alreadyConsumed = true;
          }
        }
      } catch {}

      if (alreadyConsumed) {
        console.warn("Invalid or expired 1-click token attempted (reason=already_consumed)");
        return NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("already_consumed")}`);
      }

      console.warn("Invalid or expired 1-click token attempted (reason=not_found_or_expired)");
      return NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("expired_or_invalid_magic_link")}`);
    }

    // 5. Fetch member row via secure RPC
    const { data: memberRows, error: memberErr } = await supabase.rpc("get_portal_member", {
      p_discord_id: otp.discord_id || null,
      p_ign: otp.ign || null
    });

    if (memberErr) {
      if (activeSessionUser) {
        return NextResponse.redirect(`${baseUrl}/`, 302);
      }
      return NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("roster_unavailable")}`);
    }

    const member = memberRows && memberRows.length > 0 ? memberRows[0] : null;
    const resolvedDiscordId = String(otp.discord_id || member?.discord_id || "").trim();
    if (!resolvedDiscordId) {
      return NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("access_denied_not_on_roster")}`);
    }

    // 6. Centralized Guild & Roster Admission Check
    const discordCheck = await checkDiscordGuildMembership(resolvedDiscordId);
    const admission = evaluatePortalAdmission({
      guildCheck: discordCheck,
      member,
      fallbackOfficerIgn: typeof otp.ign === "string" ? otp.ign : null
    });

    if (!admission.allowed) {
      return NextResponse.redirect(
        `${baseUrl}/?error=${encodeURIComponent(admission.redirectErrorCode)}`
      );
    }

    // 7. Render Safe, User-Initiated Confirmation Page (Zero token consumption on GET)
    const safeIgn = escapeHtml(admission.resolvedIgn);
    const safeTeam = escapeHtml(admission.mainTeamAssignment || "Member");
    const safeToken = escapeHtml(token.trim());

    const confirmationHtml = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>LUNARIS Portal — 1-Click Verification</title>
  <meta name="robots" content="noindex, nofollow" />
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      background-color: #020617;
      color: #f8fafc;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      min-height: 100vh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 1rem;
    }
    .card {
      background-color: #0f172a;
      border: 1px solid #1e293b;
      border-radius: 1rem;
      padding: 2.25rem 2rem;
      max-width: 440px;
      width: 100%;
      text-align: center;
      box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.5);
    }
    .shield-badge {
      width: 64px;
      height: 64px;
      border-radius: 50%;
      background: linear-gradient(135deg, rgba(59, 130, 246, 0.2) 0%, rgba(99, 102, 241, 0.2) 100%);
      border: 1px solid rgba(99, 102, 241, 0.4);
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 2rem;
      margin: 0 auto 1.25rem;
    }
    h1 {
      font-size: 1.5rem;
      font-weight: 700;
      color: #ffffff;
      letter-spacing: -0.025em;
      margin-bottom: 0.5rem;
    }
    .verified-box {
      background-color: #1e293b;
      border: 1px solid #334155;
      border-radius: 0.75rem;
      padding: 0.875rem 1rem;
      margin: 1.25rem 0 1.5rem;
    }
    .verified-label {
      font-size: 0.75rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: #94a3b8;
      margin-bottom: 0.25rem;
    }
    .verified-name {
      font-size: 1.125rem;
      font-weight: 600;
      color: #60a5fa;
    }
    .verified-team {
      font-size: 0.8125rem;
      color: #cbd5e1;
      margin-top: 0.125rem;
    }
    .btn-submit {
      width: 100%;
      background: linear-gradient(135deg, #2563eb 0%, #4f46e5 100%);
      color: #ffffff;
      border: none;
      border-radius: 0.75rem;
      padding: 0.875rem 1.5rem;
      font-size: 1rem;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.15s ease-in-out;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 0.5rem;
    }
    .btn-submit:hover {
      background: linear-gradient(135deg, #1d4ed8 0%, #4338ca 100%);
      transform: translateY(-1px);
    }
    .btn-submit:disabled {
      opacity: 0.6;
      cursor: not-allowed;
      transform: none;
    }
    .footer-note {
      font-size: 0.75rem;
      color: #64748b;
      margin-top: 1.25rem;
      line-height: 1.4;
    }
  </style>
</head>
<body>
  <div class="card">
    <div class="shield-badge">🛡️</div>
    <h1>LUNARIS Guild Portal</h1>
    <p style="color: #94a3b8; font-size: 0.875rem;">1-Click Direct Sign-In</p>
    
    <div class="verified-box">
      <div class="verified-label">Identity Confirmed</div>
      <div class="verified-name">${safeIgn}</div>
      <div class="verified-team">${safeTeam}</div>
    </div>

    <form method="POST" action="${baseUrl}/api/auth/token">
      <input type="hidden" name="token" value="${safeToken}" />
      <button type="submit" id="btn-submit" class="btn-submit">
        <span>🛡️ Complete 1-Click Sign-In</span>
      </button>
    </form>

    <p class="footer-note">
      Single-use security link. Valid for 15 minutes.<br />
      Clicking above completes sign-in to the member portal.
    </p>
  </div>
  <script>
    var form = document.querySelector('form');
    var btn = document.getElementById('btn-submit');
    if (form && btn) {
      form.addEventListener('submit', function() {
        btn.disabled = true;
        btn.innerHTML = '<span>Signing In...</span>';
      });
    }
  </script>
</body>
</html>`;

    return new NextResponse(confirmationHtml, {
      status: 200,
      headers: {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "X-Frame-Options": "DENY",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "strict-origin-when-cross-origin",
      },
    });
  } catch (err: any) {
    console.error("Token authentication route error:", err?.name || "Error");
    return NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("token_auth_exception")}`);
  }
}

/**
 * Step 2: POST /api/auth/token
 * User-Initiated State-Changing Redemption:
 * - Accepts token via form submission or JSON body.
 * - Atomically consumes token via redeem_portal_otp_for_account.
 * - Preserves SuperAdmin and GodAdmin roles.
 * - Issues authenticated session cookie and redirects to /.
 */
export async function POST(req: NextRequest | Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  const nextReq = req as NextRequest;
  let baseUrl: string;
  try {
    baseUrl = resolveTrustedAppOrigin(nextReq);
  } catch (err) {
    console.error("Token auth configuration error resolving trusted origin:", err);
    return NextResponse.json(
      { success: false, error: "Authentication service misconfigured" },
      { status: 500 }
    );
  }

  // 1. Crawler Defense on POST
  const userAgent = (nextReq.headers.get("user-agent") || "").toLowerCase();
  const isCrawler =
    userAgent.includes("discordbot") ||
    userAgent.includes("slackbot") ||
    userAgent.includes("twitterbot") ||
    userAgent.includes("facebookexternalhit") ||
    userAgent.includes("whatsapp") ||
    userAgent.includes("telegrambot") ||
    userAgent.includes("applebot") ||
    userAgent.includes("googlebot") ||
    userAgent.includes("bingbot") ||
    userAgent.includes("preview");

  if (isCrawler) {
    return new NextResponse(null, { status: 403 });
  }

  // 2. Active Session Passthrough
  const existingSessionCookie = nextReq.cookies?.get?.(SESSION_COOKIE_NAME)?.value;
  let activeSessionUser: AuthUser | null = null;
  if (existingSessionCookie) {
    try {
      activeSessionUser = verifySessionToken(existingSessionCookie);
    } catch {
      activeSessionUser = null;
    }
  }

  // 3. Extract Token from Request Body (JSON or Form Data) or Query String
  let token: string | null = null;
  let isJsonRequest = false;
  const contentType = (nextReq.headers.get("content-type") || "").toLowerCase();

  if (contentType.includes("application/json")) {
    isJsonRequest = true;
    try {
      const body = await nextReq.json();
      token = typeof body.token === "string" ? body.token.trim() : null;
    } catch {
      token = null;
    }
  } else if (
    contentType.includes("application/x-www-form-urlencoded") ||
    contentType.includes("multipart/form-data")
  ) {
    try {
      const formData = await nextReq.formData();
      const rawToken = formData.get("token");
      token = typeof rawToken === "string" ? rawToken.trim() : null;
    } catch {
      token = null;
    }
  }

  if (!token && nextReq.nextUrl) {
    token = nextReq.nextUrl.searchParams.get("token");
    if (token) token = token.trim();
  }

  if (!token) {
    if (activeSessionUser) {
      return isJsonRequest
        ? NextResponse.json({ success: true, redirectUrl: "/" })
        : NextResponse.redirect(`${baseUrl}/`, 303);
    }
    return isJsonRequest
      ? NextResponse.json({ success: false, error: "Missing authentication token" }, { status: 400 })
      : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("missing_portal_token")}`);
  }

  if (!supabase) {
    if (activeSessionUser) {
      return isJsonRequest
        ? NextResponse.json({ success: true, redirectUrl: "/" })
        : NextResponse.redirect(`${baseUrl}/`, 303);
    }
    return isJsonRequest
      ? NextResponse.json({ success: false, error: "Database service unconfigured" }, { status: 503 })
      : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("database_unconfigured")}`);
  }

  try {
    // 4. Rate Limiting Check
    const clientSource = resolveRateLimitClientSource(nextReq);
    const rateLimit = await enforceAuthRateLimit(supabase, [
      {
        scope: "auth_token_src",
        discriminator: clientSource.sourceId,
        maxAttempts: 10,
        windowSeconds: 900,
        blockSeconds: 900
      }
    ]);
    if (!rateLimit.ok) {
      const errParam = rateLimit.status === 429 ? "too_many_requests" : "auth_service_unavailable";
      return isJsonRequest
        ? NextResponse.json({ success: false, error: "Too many authentication requests" }, { status: rateLimit.status || 429 })
        : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent(errParam)}`);
    }

    // 5. Pre-validate token is unexpired and unconsumed
    const { data: otps, error: otpErr } = await supabase.rpc("verify_portal_token", {
      p_token: token.trim(),
      p_consume: false
    });
    const otp = otps && otps.length > 0 ? otps[0] : null;

    if (otpErr) {
      console.error("Token auth database error executing verify_portal_token:", otpErr.code || "unknown");
      if (activeSessionUser) {
        return isJsonRequest
          ? NextResponse.json({ success: true, redirectUrl: "/" })
          : NextResponse.redirect(`${baseUrl}/`, 303);
      }
      return isJsonRequest
        ? NextResponse.json({ success: false, error: "Database error during token verification" }, { status: 500 })
        : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("database_unavailable")}`);
    }

    if (!otp) {
      if (activeSessionUser) {
        return isJsonRequest
          ? NextResponse.json({ success: true, redirectUrl: "/" })
          : NextResponse.redirect(`${baseUrl}/`, 303);
      }

      let alreadyConsumed = false;
      try {
        if (typeof (supabase as any).from === "function") {
          const tokenHash = crypto.createHash("sha256").update(token.trim()).digest("hex");
          const { data: matchedRows } = await supabase
            .from("portal_otps")
            .select("id, used")
            .eq("token_hash", tokenHash)
            .order("created_at", { ascending: false })
            .limit(1);

          if (matchedRows && matchedRows.length > 0 && matchedRows[0].used) {
            alreadyConsumed = true;
          }
        }
      } catch {}

      if (alreadyConsumed) {
        console.warn("Invalid or expired 1-click token attempted (reason=already_consumed)");
        return isJsonRequest
          ? NextResponse.json({ success: false, error: "This magic link has already been used" }, { status: 401 })
          : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("already_consumed")}`);
      }

      console.warn("Invalid or expired 1-click token attempted (reason=not_found_or_expired)");
      return isJsonRequest
        ? NextResponse.json({ success: false, error: "Invalid or expired magic link" }, { status: 401 })
        : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("expired_or_invalid_magic_link")}`);
    }

    // 6. Fetch member row
    const { data: memberRows, error: memberErr } = await supabase.rpc("get_portal_member", {
      p_discord_id: otp.discord_id || null,
      p_ign: otp.ign || null
    });

    if (memberErr) {
      if (activeSessionUser) {
        return isJsonRequest
          ? NextResponse.json({ success: true, redirectUrl: "/" })
          : NextResponse.redirect(`${baseUrl}/`, 303);
      }
      return isJsonRequest
        ? NextResponse.json({ success: false, error: "Member roster record unavailable" }, { status: 503 })
        : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("roster_unavailable")}`);
    }

    const member = memberRows && memberRows.length > 0 ? memberRows[0] : null;
    const resolvedDiscordId = String(otp.discord_id || member?.discord_id || "").trim();
    if (!resolvedDiscordId) {
      return isJsonRequest
        ? NextResponse.json({ success: false, error: "User not found on roster" }, { status: 403 })
        : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("access_denied_not_on_roster")}`);
    }

    // 7. Centralized Guild & Roster Admission Check
    let priorAccount: any = null;
    try {
      if (typeof (supabase as any).from === "function") {
        const { data: priorAccounts } = await supabase
          .from("web_accounts")
          .select("id, username, role, role_override")
          .eq("discord_id", resolvedDiscordId)
          .limit(1);

        if (priorAccounts && priorAccounts.length > 0) {
          priorAccount = priorAccounts[0];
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
      return isJsonRequest
        ? NextResponse.json({ success: false, error: admission.publicMessage, code: admission.code }, { status: admission.httpStatus })
        : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent(admission.redirectErrorCode)}`);
    }

    // 8. Atomically consume token and upsert web_account in a single DB transaction
    const resolvedDiscordName =
      (member && typeof member.discord_name === "string" && member.discord_name.trim()) ||
      discordCheck.username ||
      admission.resolvedIgn;

    const isPriorSuperAdmin = Boolean(
      priorAccount &&
        (priorAccount.role === "superadmin" ||
          (Boolean(priorAccount.username) && String(priorAccount.username).toLowerCase() === "meowi") ||
          (Boolean(priorAccount.id) && priorAccount.id === "09a2b017-d15b-46e9-8a8f-e247c4b98a9a"))
    );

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
        console.warn("Invalid or expired 1-click token attempted (reason=already_consumed)");
        if (activeSessionUser) {
          return isJsonRequest
            ? NextResponse.json({ success: true, redirectUrl: "/" })
            : NextResponse.redirect(`${baseUrl}/`, 303);
        }
        return isJsonRequest
          ? NextResponse.json({ success: false, error: "This magic link has already been used" }, { status: 401 })
          : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("already_consumed")}`);
      }
      console.error("Failed to redeem magic token for web_account:", redeemErr?.code || "empty_result");
      return isJsonRequest
        ? NextResponse.json({ success: false, error: "Account creation failed" }, { status: 500 })
        : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("account_creation_failed")}`);
    }

    // 9. Issue Session Token & Set Cookie with SuperAdmin, GodAdmin & role_override Preservation
    const isGodAdmin = isGodAdminAccount({
      id: redeemedAccount.account_id,
      username: redeemedAccount.username
    });

    const { effectiveRole } = resolveEffectivePortalRole({
      isGodAdmin,
      dbRole: isPriorSuperAdmin ? "superadmin" : redeemedAccount.role,
      roleOverride: priorAccount?.role_override,
      admissionRole: admission.role,
      isOfficerException: admission.isOfficerException
    });

    if (effectiveRole !== redeemedAccount.role && typeof (supabase as any).from === "function") {
      try {
        await supabase
          .from("web_accounts")
          .update({ role: effectiveRole })
          .eq("id", redeemedAccount.account_id);
      } catch (roleRestoreErr) {
        console.error("Failed to sync effectiveRole in web_accounts:", roleRestoreErr);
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

    if (isJsonRequest) {
      const response = NextResponse.json({ success: true, user: authUser, redirectUrl: "/" });
      response.cookies.set(SESSION_COOKIE_NAME, sessionToken, {
        httpOnly: true,
        secure: isSecureOrigin(baseUrl),
        sameSite: "lax",
        path: "/",
        maxAge: 14 * 24 * 3600
      });
      return response;
    }

    const response = NextResponse.redirect(`${baseUrl}/`, 303);
    response.cookies.set(SESSION_COOKIE_NAME, sessionToken, {
      httpOnly: true,
      secure: isSecureOrigin(baseUrl),
      sameSite: "lax",
      path: "/",
      maxAge: 14 * 24 * 3600
    });

    return response;
  } catch (err: any) {
    console.error("Token authentication route error:", err?.name || "Error");
    return isJsonRequest
      ? NextResponse.json({ success: false, error: "Internal authentication error" }, { status: 500 })
      : NextResponse.redirect(`${baseUrl}/?error=${encodeURIComponent("token_auth_exception")}`);
  }
}

