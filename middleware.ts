import { NextResponse } from "next/server";
import type { NextRequest } from "next/server";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

/**
 * Server-to-server or external webhook endpoints exempt from browser Origin checks.
 */
const EXEMPT_PATHS = [
  "/api/admin/maintenance/storage-retention",
  "/api/auth/discord/callback",
];

/**
 * Edge Middleware for Lunaris Web Portal.
 * Enforces global CSRF origin validation across all modifying API routes.
 */
export function middleware(request: NextRequest) {
  const { pathname } = request.nextUrl;

  // Only apply checks to /api/* routes
  if (pathname.startsWith("/api")) {
    const isExempt = EXEMPT_PATHS.some((exempt) => pathname.startsWith(exempt));
    const isModifying = ["POST", "PUT", "DELETE", "PATCH"].includes(request.method.toUpperCase());

    if (isModifying && !isExempt) {
      const originCheck = validateRequestOrigin(request);
      if (!originCheck.ok && originCheck.response) {
        return originCheck.response;
      }
    }
  }

  return NextResponse.next();
}

export const config = {
  matcher: ["/api/:path*"],
};
