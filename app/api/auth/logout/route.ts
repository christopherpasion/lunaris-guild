import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import {
  SESSION_COOKIE_NAME,
  revokeAllAccountSessions,
  revokeCurrentAccountSession,
  revokeSessionToken,
  verifySessionToken
} from "@/src/lib/auth";
import { isSecureCookieRequest, isSecureOrigin, resolveTrustedAppOrigin } from "@/src/lib/auth-policy";
import { supabase } from "@/src/lib/supabase";
import { logAuditEvent } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

function clearSessionCookieOnResponse(response: NextResponse, secure: boolean): NextResponse {
  response.cookies.set(SESSION_COOKIE_NAME, "", {
    httpOnly: true,
    secure,
    sameSite: "lax",
    path: "/",
    maxAge: 0
  });
  return response;
}

async function shouldRevokeAllSessions(request: Request): Promise<boolean> {
  try {
    const url = new URL(request.url);
    const scopeParam = (url.searchParams.get("scope") || "").trim().toLowerCase();
    const revokeAllParam = (url.searchParams.get("revokeAll") || "").trim().toLowerCase();
    if (scopeParam === "all" || revokeAllParam === "true" || revokeAllParam === "1") {
      return true;
    }
  } catch {
    // Ignore URL parse error
  }

  if (request.method === "POST") {
    try {
      const cloned = request.clone();
      const body = await cloned.json();
      if (
        body &&
        typeof body === "object" &&
        (body.revokeAll === true ||
          (typeof body.scope === "string" && body.scope.trim().toLowerCase() === "all"))
      ) {
        return true;
      }
    } catch {
      // Optional JSON body omitted on standard logout POST
    }
  }

  return false;
}

export async function POST(request: Request) {
  const originCheck = validateRequestOrigin(request);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    const cookieStore = await cookies();
    const token = cookieStore.get(SESSION_COOKIE_NAME)?.value;
    const revokeAll = await shouldRevokeAllSessions(request);
    const secure = isSecureCookieRequest(request);

    let revokedSessionVersion: number | undefined;

    if (token) {
      const user = verifySessionToken(token);
      // Immediately revoke the current session token on the server
      revokeSessionToken(token);

      if (user) {
        if (revokeAll) {
          const globalRevoke = await revokeAllAccountSessions(supabase, {
            accountId: user.id,
            discordId: user.discordId,
            currentToken: token,
            revokeCurrentToken: true
          });

          if (!globalRevoke.success) {
            cookieStore.delete(SESSION_COOKIE_NAME);
            return clearSessionCookieOnResponse(
              NextResponse.json(
                {
                  success: false,
                  code: "global_revocation_failed",
                  error:
                    "Current session logged out, but global session revocation could not be persisted."
                },
                { status: 503 }
              ),
              secure
            );
          }
          revokedSessionVersion = globalRevoke.newSessionVersion;
        } else {
          const currentRevoke = await revokeCurrentAccountSession(supabase, {
            accountId: user.id,
            discordId: user.discordId,
            token,
            jti: user.jti
          });

          if (!currentRevoke.success) {
            cookieStore.delete(SESSION_COOKIE_NAME);
            return clearSessionCookieOnResponse(
              NextResponse.json(
                {
                  success: false,
                  code: "session_revocation_persistence_failed",
                  error:
                    "Current session cleared locally, but persistent server-side revocation could not be saved."
                },
                { status: 503 }
              ),
              secure
            );
          }
        }

        await logAuditEvent({
          category: "AUTH",
          action: revokeAll ? "LOGOUT_ALL_SESSIONS" : "LOGOUT",
          actorIgn: user.ign,
          actorRole: user.role,
          targetName: user.ign,
          details: {
            username: user.username,
            scope: revokeAll ? "all" : "current",
            ...(revokedSessionVersion !== undefined
              ? { newSessionVersion: revokedSessionVersion }
              : {})
          },
          request
        });
      }
    }

    cookieStore.delete(SESSION_COOKIE_NAME);
    const response = NextResponse.json({
      success: true,
      scope: revokeAll ? "all" : "current",
      ...(revokedSessionVersion !== undefined ? { sessionVersion: revokedSessionVersion } : {}),
      message: revokeAll
        ? "Logged out of all active sessions successfully"
        : "Logged out successfully"
    });
    return clearSessionCookieOnResponse(response, secure);
  } catch {
    return NextResponse.json({ success: false, error: "Failed to logout" }, { status: 500 });
  }
}

export async function GET(request: Request) {
  const originCheck = validateRequestOrigin(request);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    const cookieStore = await cookies();
    const token = cookieStore.get(SESSION_COOKIE_NAME)?.value;
    const revokeAll = await shouldRevokeAllSessions(request);

    if (token) {
      const user = verifySessionToken(token);
      revokeSessionToken(token);

      if (user) {
        if (revokeAll && supabase) {
          await revokeAllAccountSessions(supabase, {
            accountId: user.id,
            discordId: user.discordId,
            currentToken: token,
            revokeCurrentToken: true
          });
        } else if (supabase) {
          await revokeCurrentAccountSession(supabase, {
            accountId: user.id,
            discordId: user.discordId,
            token,
            jti: user.jti
          });
        }

        await logAuditEvent({
          category: "AUTH",
          action: revokeAll ? "LOGOUT_ALL_SESSIONS" : "LOGOUT",
          actorIgn: user.ign,
          actorRole: user.role,
          targetName: user.ign,
          details: {
            username: user.username,
            scope: revokeAll ? "all" : "current"
          },
          request
        });
      }
    }

    cookieStore.delete(SESSION_COOKIE_NAME);
    const trustedOrigin = resolveTrustedAppOrigin(request);
    const response = NextResponse.redirect(`${trustedOrigin}/`, 302);
    return clearSessionCookieOnResponse(response, isSecureOrigin(trustedOrigin));
  } catch {
    return NextResponse.json({ success: false, error: "Failed to logout" }, { status: 500 });
  }
}
