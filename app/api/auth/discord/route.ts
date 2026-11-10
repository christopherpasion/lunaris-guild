import { NextRequest, NextResponse } from "next/server";
import { createSignedOAuthState } from "@/src/lib/auth";
import {
  OAUTH_STATE_COOKIE_NAME,
  OAUTH_STATE_TTL_SECONDS,
  PRODUCTION_DISCORD_CLIENT_IDS,
  buildOAuthStateCookieOptions,
  isSecureOrigin,
  isStagingEnvironment,
  resolveTrustedAppOrigin,
  resolveTrustedDiscordRedirectUri,
  sanitizePostAuthRedirectPath,
  validateStagingWebConfig
} from "@/src/lib/auth-policy";

export const dynamic = "force-dynamic";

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

export async function GET(req: NextRequest) {
  if (isStagingEnvironment()) {
    const stagingCheck = validateStagingWebConfig();
    if (!stagingCheck.valid) {
      console.error("Staging configuration validation failed in OAuth route:", stagingCheck.errors);
      return NextResponse.json(
        { success: false, error: "Staging authentication misconfigured: fail-closed." },
        { status: 500 }
      );
    }
  }
  let appOrigin: string;
  let redirectUri: string;
  try {
    appOrigin = resolveTrustedAppOrigin(req);
    redirectUri = resolveTrustedDiscordRedirectUri(req);
  } catch (err) {
    console.error("OAuth configuration error resolving trusted origin:", err);
    return NextResponse.json(
      { success: false, error: "Authentication service misconfigured" },
      { status: 500 }
    );
  }

  const secureCookie = isSecureOrigin(appOrigin);

  // Reject untrusted or external post-login redirect destinations (open-redirect prevention)
  const rawNext =
    req.nextUrl.searchParams.get("redirect") ?? req.nextUrl.searchParams.get("next");
  const nextPathCheck = sanitizePostAuthRedirectPath(rawNext);
  if (!nextPathCheck.valid) {
    const rejectResponse = NextResponse.redirect(
      `${appOrigin}/?error=invalid_redirect_uri`,
      302
    );
    rejectResponse.cookies.set(
      OAUTH_STATE_COOKIE_NAME,
      "",
      buildOAuthStateCookieOptions(secureCookie, 0)
    );
    return rejectResponse;
  }

  const clientId = resolveDiscordClientId();
  if (!clientId) {
    const misconfigResponse = NextResponse.redirect(
      `${appOrigin}/?error=discord_unavailable`,
      302
    );
    misconfigResponse.cookies.set(
      OAUTH_STATE_COOKIE_NAME,
      "",
      buildOAuthStateCookieOptions(secureCookie, 0)
    );
    return misconfigResponse;
  }

  // Cryptographically signed, browser-bound state (256-bit CSPRNG nonce + HMAC-SHA256)
  const signedState = createSignedOAuthState(redirectUri, nextPathCheck.path);

  const discordAuthUrl = new URL("https://discord.com/oauth2/authorize");
  discordAuthUrl.searchParams.set("client_id", clientId);
  discordAuthUrl.searchParams.set("response_type", "code");
  discordAuthUrl.searchParams.set("scope", "identify guilds.members.read");
  discordAuthUrl.searchParams.set("redirect_uri", redirectUri);
  discordAuthUrl.searchParams.set("state", signedState);
  discordAuthUrl.searchParams.set("prompt", "consent");

  const response = NextResponse.redirect(discordAuthUrl.toString(), 302);
  response.cookies.set(
    OAUTH_STATE_COOKIE_NAME,
    signedState,
    buildOAuthStateCookieOptions(secureCookie, OAUTH_STATE_TTL_SECONDS)
  );

  return response;
}
