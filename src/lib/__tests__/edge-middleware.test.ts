import { describe, it, expect } from "vitest";
import { NextRequest } from "next/server";
import { middleware } from "@/middleware";

describe("Edge Middleware Global CSRF / Origin Validation", () => {
  it("allows safe GET requests to /api/members without origin headers", () => {
    const req = new NextRequest("http://localhost:3000/api/members", {
      method: "GET",
    });
    const res = middleware(req);
    expect(res.status).toBe(200);
  });

  it("blocks modifying POST request with malicious origin", async () => {
    const req = new NextRequest("http://localhost:3000/api/member/absence", {
      method: "POST",
      headers: {
        origin: "https://evil-attacker.com",
      },
    });
    const res = middleware(req);
    expect(res.status).toBe(403);
    const data = await res.json();
    expect(data.error).toContain("Cross-origin request rejected.");
  });

  it("allows modifying POST request with legitimate origin", () => {
    const req = new NextRequest("http://localhost:3000/api/member/absence", {
      method: "POST",
      headers: {
        origin: "https://lunaris-guild.online",
      },
    });
    const res = middleware(req);
    expect(res.status).toBe(200);
  });

  it("allows exempt cron endpoint POST without origin headers", () => {
    const req = new NextRequest("http://localhost:3000/api/admin/maintenance/storage-retention", {
      method: "POST",
    });
    const res = middleware(req);
    expect(res.status).toBe(200);
  });
});
