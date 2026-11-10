import { describe, it, expect } from "vitest";
import { POST as postLogin } from "@/app/api/auth/login/route";
import { POST as postLogout, GET as getLogout } from "@/app/api/auth/logout/route";
import { POST as postOtp } from "@/app/api/auth/otp/route";
import { POST as postRegister } from "@/app/api/auth/register/route";
import { POST as postToken } from "@/app/api/auth/token/route";

describe("Authentication CSRF Origin Lockdown (Batch 7 — CWE-352)", () => {
  const maliciousOrigin = "https://evil-attacker.com";
  const trustedOrigin = "https://lunaris-guild.online";

  it("POST /api/auth/login rejects cross-origin attacker requests with 403 Forbidden", async () => {
    const req = new Request("https://lunaris-guild.online/api/auth/login", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        origin: maliciousOrigin
      },
      body: JSON.stringify({ identifier: "SomeUser", password: "SomePassword123!" })
    });
    const res = await postLogin(req);
    expect(res.status).toBe(403);
    const body = await res.json();
    expect(body.code).toBe("invalid_origin");
  });

  it("POST /api/auth/logout rejects cross-origin logout requests with 403 Forbidden", async () => {
    const req = new Request("https://lunaris-guild.online/api/auth/logout", {
      method: "POST",
      headers: {
        origin: maliciousOrigin
      }
    });
    const res = await postLogout(req);
    expect(res.status).toBe(403);
    const body = await res.json();
    expect(body.code).toBe("invalid_origin");
  });

  it("GET /api/auth/logout rejects cross-origin image or link tags via Referer with 403 Forbidden", async () => {
    const req = new Request("https://lunaris-guild.online/api/auth/logout", {
      method: "GET",
      headers: {
        referer: "https://evil-attacker.com/malicious-page.html"
      }
    });
    const res = await getLogout(req);
    expect(res.status).toBe(403);
    const body = await res.json();
    expect(body.code).toBe("invalid_origin");
  });

  it("POST /api/auth/otp rejects cross-origin PIN submission with 403 Forbidden", async () => {
    const req = new Request("https://lunaris-guild.online/api/auth/otp", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        origin: maliciousOrigin
      },
      body: JSON.stringify({ code: "123456" })
    });
    const res = await postOtp(req);
    expect(res.status).toBe(403);
    const body = await res.json();
    expect(body.code).toBe("invalid_origin");
  });

  it("POST /api/auth/register rejects cross-origin account activation with 403 Forbidden", async () => {
    const req = new Request("https://lunaris-guild.online/api/auth/register", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        origin: maliciousOrigin
      },
      body: JSON.stringify({ ign: "TargetUser", password: "Pass", confirmPassword: "Pass", code: "123456" })
    });
    const res = await postRegister(req);
    expect(res.status).toBe(403);
    const body = await res.json();
    expect(body.code).toBe("invalid_origin");
  });

  it("POST /api/auth/token rejects cross-origin magic link redemption with 403 Forbidden", async () => {
    const req = new Request("https://lunaris-guild.online/api/auth/token", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        origin: maliciousOrigin
      },
      body: JSON.stringify({ token: "test-token" })
    });
    const res = await postToken(req);
    expect(res.status).toBe(403);
    const body = await res.json();
    expect(body.code).toBe("invalid_origin");
  });

  it("permits legitimate same-origin requests from https://lunaris-guild.online", async () => {
    // Calling with empty or invalid payload should proceed past origin check to route logic (e.g. 400 or 503) rather than 403
    const req = new Request("https://lunaris-guild.online/api/auth/login", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        origin: trustedOrigin
      },
      body: JSON.stringify({})
    });
    const res = await postLogin(req);
    expect(res.status).not.toBe(403);
  });
});
