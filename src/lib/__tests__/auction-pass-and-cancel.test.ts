import { beforeEach, describe, expect, it, vi } from "vitest";

const { mockValidateServerSession, mockRpc, mockFrom } = vi.hoisted(() => ({
  mockValidateServerSession: vi.fn(),
  mockRpc: vi.fn(),
  mockFrom: vi.fn()
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    rpc: mockRpc,
    from: mockFrom
  }
}));

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: mockValidateServerSession,
  isAtLeastAdmin: (role?: string) => ["admin", "superadmin", "godadmin"].includes(String(role || "").toLowerCase()),
  buildSessionFailureResponse: () =>
    new Response(JSON.stringify({ success: false, error: "Unauthorized" }), { status: 401 })
}));

vi.mock("@/src/lib/origin-validation", () => ({
  validateRequestOrigin: () => ({ ok: true })
}));

vi.mock("@/src/lib/discord-rest", () => ({
  postDiscordChannelMessage: vi.fn().mockResolvedValue({ ok: true })
}));

import { POST as passPost } from "@/app/api/auction/pass/route";
import { POST as cancelPost } from "@/app/api/auction/cancel/route";

const GUILD_ID = "11111111-1111-4111-8111-111111111111";

const adminSession = {
  ok: true,
  user: { ign: "OfficerOne", role: "admin", guildId: GUILD_ID },
  member: { id: "member-1", guild_id: GUILD_ID }
};

const memberSession = {
  ok: true,
  user: { ign: "RegularMember", role: "member", guildId: GUILD_ID },
  member: { id: "member-2", guild_id: GUILD_ID }
};

describe("Officer Auction Pass & Cancel APIs", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("POST /api/auction/pass rejects non-admin callers with 403", async () => {
    mockValidateServerSession.mockResolvedValue(memberSession);
    const req = new Request("https://www.lunaris-guild.online/api/auction/pass", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        itemName: "Ymir's Radiant Orange Chest",
        ign: "Alice",
        category: "Chest",
        requestId: "req-1"
      })
    });
    const res = await passPost(req);
    expect(res.status).toBe(403);
    expect(mockRpc).not.toHaveBeenCalled();
  });

  it("POST /api/auction/pass invokes pass_auction_request_atomic and returns rotated count", async () => {
    mockValidateServerSession.mockResolvedValue(adminSession);
    mockRpc.mockResolvedValue({
      data: {
        success: true,
        requestId: "req-1",
        ign: "Alice",
        itemName: "Ymir's Radiant Orange Chest",
        category: "Chest",
        passedAt: "2026-12-15T00:00:00Z",
        rotatedCount: 4,
        removedFromPriority: true
      },
      error: null
    });

    const req = new Request("https://www.lunaris-guild.online/api/auction/pass", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        itemName: "Ymir's Radiant Orange Chest",
        ign: "Alice",
        category: "Chest",
        requestId: "req-1",
        removeFromPriority: true
      })
    });
    const res = await passPost(req);
    const json = await res.json();
    expect(res.status).toBe(200);
    expect(json.success).toBe(true);
    expect(json.passed.rotatedCount).toBe(4);
    expect(json.passed.removedFromPriority).toBe(true);
    expect(mockRpc).toHaveBeenCalledWith(
      "pass_auction_request_atomic",
      expect.objectContaining({
        p_guild_id: GUILD_ID,
        p_request_id: "req-1",
        p_expected_ign: "Alice",
        p_remove_from_priority: true
      })
    );
  });

  it("POST /api/auction/cancel rejects non-admin callers with 403", async () => {
    mockValidateServerSession.mockResolvedValue(memberSession);
    const req = new Request("https://www.lunaris-guild.online/api/auction/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        itemName: "Ymir Crystal",
        ign: "Bob",
        category: "Material",
        requestId: "req-2"
      })
    });
    const res = await cancelPost(req);
    expect(res.status).toBe(403);
    expect(mockRpc).not.toHaveBeenCalled();
  });

  it("POST /api/auction/cancel invokes cancel_auction_request_atomic with cancelAll flag", async () => {
    mockValidateServerSession.mockResolvedValue(adminSession);
    mockRpc.mockResolvedValue({
      data: {
        success: true,
        requestId: "req-2",
        ign: "Bob",
        itemName: "Ymir Crystal",
        category: "Material",
        cancelledAt: "2026-12-15T00:00:00Z",
        cancelledCount: 3,
        cancelAll: true
      },
      error: null
    });

    const req = new Request("https://www.lunaris-guild.online/api/auction/cancel", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        itemName: "Ymir Crystal",
        ign: "Bob",
        category: "Material",
        requestId: "req-2",
        cancelAll: true
      })
    });
    const res = await cancelPost(req);
    const json = await res.json();
    expect(res.status).toBe(200);
    expect(json.success).toBe(true);
    expect(json.cancelled.cancelledCount).toBe(3);
    expect(json.cancelled.cancelAll).toBe(true);
    expect(mockRpc).toHaveBeenCalledWith(
      "cancel_auction_request_atomic",
      expect.objectContaining({
        p_guild_id: GUILD_ID,
        p_request_id: "req-2",
        p_expected_ign: "Bob",
        p_cancel_all: true
      })
    );
  });
});
