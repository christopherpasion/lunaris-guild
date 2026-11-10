import { describe, it, expect, vi, beforeEach } from "vitest";
import { NextRequest } from "next/server";

const mockRpc = vi.fn();
vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    rpc: (...args: any[]) => mockRpc(...args),
  },
}));

vi.mock("@/src/lib/auth", () => ({
  checkDiscordGuildMembership: vi.fn(),
  createSessionToken: vi.fn(),
  SESSION_COOKIE_NAME: "lunaris_session",
}));

describe("GET /api/auth/token log redaction (TASK-P0-02 Step 2C — B01-F08)", () => {
  beforeEach(() => {
    mockRpc.mockReset();
  });

  it("never logs raw magic-link bearer tokens when token verification fails or expires", async () => {
    const { GET } = await import("@/app/api/auth/token/route");
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});

    try {
      const secretBearerToken = "synthetic_magic_token_secret_998877665544332211";
      mockRpc.mockImplementation(async (fnName: string) => {
        if (fnName === "verify_portal_token") {
          return { data: [], error: null };
        }
        return undefined;
      });

      const req = new NextRequest(
        `http://localhost:3000/api/auth/token?token=${encodeURIComponent(secretBearerToken)}`
      );
      const res = await GET(req);

      expect(res.status).toBe(307);
      expect(res.headers.get("location")).toContain("expired_or_invalid_magic_link");
      expect(warnSpy).toHaveBeenCalledTimes(1);

      const loggedText = warnSpy.mock.calls.flat().map(String).join(" ");
      expect(loggedText).toContain("Invalid or expired 1-click token attempted");
      expect(loggedText).toContain("reason=not_found_or_expired");
      expect(loggedText).not.toContain(secretBearerToken);
      expect(loggedText).not.toContain(secretBearerToken.slice(0, 10));
    } finally {
      warnSpy.mockRestore();
    }
  });
});
