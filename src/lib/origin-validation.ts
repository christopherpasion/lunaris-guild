import { NextResponse } from "next/server";

export interface OriginValidationOptions {
  allowLocalhost?: boolean;
  requireHeaderInProduction?: boolean;
}

const DEFAULT_ALLOWED_ORIGINS = [
  "https://lunaris-guild.online",
  "https://www.lunaris-guild.online",
  "https://lunaris-olive.vercel.app"
];

function getNormalizedAllowedOrigins(options?: OriginValidationOptions): Set<string> {
  const allowed = new Set<string>();

  for (const origin of DEFAULT_ALLOWED_ORIGINS) {
    allowed.add(origin.toLowerCase());
  }

  const customOrigins = (process.env.ALLOWED_ORIGINS || "")
    .split(",")
    .map((o) => o.trim().toLowerCase())
    .filter(Boolean);

  for (const custom of customOrigins) {
    allowed.add(custom);
  }

  const allowLocal =
    options?.allowLocalhost ??
    (process.env.NODE_ENV !== "production" || process.env.ALLOW_LOCALHOST_ORIGIN === "1");

  if (allowLocal) {
    allowed.add("http://localhost:3000");
    allowed.add("http://127.0.0.1:3000");
  }

  return allowed;
}

/**
 * Validates incoming state-changing HTTP requests (POST, PUT, DELETE, PATCH)
 * against a strict origin allowlist to defend against Cross-Site Request Forgery (CSRF).
 */
export function validateRequestOrigin(
  request: Request,
  options?: OriginValidationOptions
): { ok: boolean; response?: NextResponse } {
  const isTestEnv = process.env.NODE_ENV === "test";
  const originHeader = request.headers.get("origin");
  const refererHeader = request.headers.get("referer");

  let candidateOrigin: string | null = null;

  if (originHeader) {
    try {
      const parsed = new URL(originHeader);
      candidateOrigin = parsed.origin.toLowerCase();
    } catch {
      return {
        ok: false,
        response: NextResponse.json(
          { success: false, code: "invalid_origin", error: "Malformed Origin header." },
          { status: 403 }
        )
      };
    }
  } else if (refererHeader) {
    try {
      const parsed = new URL(refererHeader);
      candidateOrigin = parsed.origin.toLowerCase();
    } catch {
      return {
        ok: false,
        response: NextResponse.json(
          { success: false, code: "invalid_origin", error: "Malformed Referer header." },
          { status: 403 }
        )
      };
    }
  }

  if (!candidateOrigin) {
    // In test environment or same-origin direct tool calls without headers, allow unless required
    const requireHeader =
      options?.requireHeaderInProduction ?? (process.env.ENFORCE_STRICT_ORIGIN === "1");
    if (requireHeader && process.env.ALLOW_MISSING_ORIGIN !== "1") {
      return {
        ok: false,
        response: NextResponse.json(
          { success: false, code: "missing_origin", error: "Origin or Referer header required for state-changing requests." },
          { status: 403 }
        )
      };
    }
    return { ok: true };
  }

  const allowedOrigins = getNormalizedAllowedOrigins(options);

  if (!allowedOrigins.has(candidateOrigin)) {
    return {
      ok: false,
      response: NextResponse.json(
        { success: false, code: "invalid_origin", error: "Cross-origin request rejected." },
        { status: 403 }
      )
    };
  }

  return { ok: true };
}
