import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

describe("src/lib/origin-validation.ts", () => {
  const originalEnv = { ...process.env };

  beforeEach(() => {
    process.env = { ...originalEnv };
  });

  afterEach(() => {
    process.env = originalEnv;
  });

  it("allows requests from production domain via Origin header", () => {
    const req = new Request("https://www.lunaris-guild.online/api/member/stats", {
      method: "POST",
      headers: { origin: "https://www.lunaris-guild.online" }
    });
    const res = validateRequestOrigin(req);
    expect(res.ok).toBe(true);
  });

  it("allows requests from apex production domain via Origin header", () => {
    const req = new Request("https://lunaris-guild.online/api/member/stats", {
      method: "POST",
      headers: { origin: "https://lunaris-guild.online" }
    });
    const res = validateRequestOrigin(req);
    expect(res.ok).toBe(true);
  });

  it("allows requests from Vercel deployment domain", () => {
    const req = new Request("https://lunaris-olive.vercel.app/api/cz/cancel", {
      method: "POST",
      headers: { origin: "https://lunaris-olive.vercel.app" }
    });
    const res = validateRequestOrigin(req);
    expect(res.ok).toBe(true);
  });

  it("allows localhost in non-production", () => {
    vi.stubEnv("NODE_ENV", "development");
    const req = new Request("http://localhost:3000/api/member/stats", {
      method: "POST",
      headers: { origin: "http://localhost:3000" }
    });
    const res = validateRequestOrigin(req);
    expect(res.ok).toBe(true);
  });

  it("extracts origin from Referer header when Origin is absent", () => {
    const req = new Request("https://www.lunaris-guild.online/api/member/stats", {
      method: "POST",
      headers: { referer: "https://www.lunaris-guild.online/portal?tab=stats" }
    });
    const res = validateRequestOrigin(req);
    expect(res.ok).toBe(true);
  });

  it("rejects unauthorized cross-origin mutation requests with 403", async () => {
    const req = new Request("https://www.lunaris-guild.online/api/member/stats", {
      method: "POST",
      headers: { origin: "https://evil-attacker-site.com" }
    });
    const res = validateRequestOrigin(req);
    expect(res.ok).toBe(false);
    expect(res.response?.status).toBe(403);
    const json = await res.response?.json();
    expect(json.code).toBe("invalid_origin");
  });

  it("rejects malformed Origin header with 403", async () => {
    const req = new Request("https://www.lunaris-guild.online/api/member/stats", {
      method: "POST",
      headers: { origin: "not-a-valid-url" }
    });
    const res = validateRequestOrigin(req);
    expect(res.ok).toBe(false);
    expect(res.response?.status).toBe(403);
  });

  it("rejects missing origin when ENFORCE_STRICT_ORIGIN is enabled", async () => {
    vi.stubEnv("ENFORCE_STRICT_ORIGIN", "1");
    const req = new Request("https://www.lunaris-guild.online/api/member/stats", {
      method: "POST"
    });
    const res = validateRequestOrigin(req);
    expect(res.ok).toBe(false);
    expect(res.response?.status).toBe(403);
    const json = await res.response?.json();
    expect(json.code).toBe("missing_origin");
  });

  it("rejects missing origin when requireHeaderInProduction option is explicitly true", async () => {
    const req = new Request("https://www.lunaris-guild.online/api/member/stats", {
      method: "POST"
    });
    const res = validateRequestOrigin(req, { requireHeaderInProduction: true });
    expect(res.ok).toBe(false);
    expect(res.response?.status).toBe(403);
    const json = await res.response?.json();
    expect(json.code).toBe("missing_origin");
  });
});
