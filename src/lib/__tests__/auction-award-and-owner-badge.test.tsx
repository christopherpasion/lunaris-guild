import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { POST as postAuctionAward } from "@/app/api/auction/award/route";
import { AdministratorManagementView } from "@/src/features/admin/AdministratorManagementView";

// Mocks for /api/auction/award
vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    from: vi.fn(),
    rpc: vi.fn()
  }
}));

vi.mock("@/src/lib/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/src/lib/auth")>();
  return {
    ...actual,
    validateServerSession: vi.fn(),
    buildSessionFailureResponse: vi.fn((validatedSession: any) => {
      const { NextResponse } = require("next/server");
      return NextResponse.json(
        { success: false, error: validatedSession.error || "Authentication required." },
        { status: validatedSession.status || 401 }
      );
    })
  };
});

describe("TASK 1 — Auction Loot Award Permissions Hierarchy", () => {
  const mockGuildId = "00000000-0000-0000-0000-000000000001";
  let mockSupabase: any;
  let mockValidateServerSession: any;

  beforeEach(async () => {
    vi.clearAllMocks();
    const supabaseMod = await import("@/src/lib/supabase");
    mockSupabase = supabaseMod.supabase;
    const authMod = await import("@/src/lib/auth");
    mockValidateServerSession = authMod.validateServerSession;

    // Default mock for auction_requests query
    mockSupabase.from.mockImplementation((table: string) => {
      if (table === "auction_requests") {
        return {
          select: vi.fn().mockReturnThis(),
          eq: vi.fn().mockReturnThis(),
          ilike: vi.fn().mockReturnThis(),
          order: vi.fn().mockReturnThis(),
          limit: vi.fn().mockResolvedValue({
            data: [
              {
                request_id: "req-award-101",
                user_id: "549440672382582784",
                ign: "FishTea吉",
                canonical_item: "Ghostring Card",
                category: "Card"
              }
            ],
            error: null
          })
        };
      }
      return {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        ilike: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null })
      };
    });

    // Default mock for atomic award RPC
    mockSupabase.rpc.mockResolvedValue({
      data: {
        success: true,
        awarded_request_id: "req-award-101",
        awarded_ign: "FishTea吉",
        canonical_item: "Ghostring Card",
        remaining_units: 0
      },
      error: null
    });
  });

  const createAwardRequest = (overrides?: Record<string, unknown>) =>
    new Request("http://localhost:3000/api/auction/award", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        itemName: "Ghostring Card",
        ign: "FishTea吉",
        category: "Card",
        requestId: "req-award-101",
        ...overrides
      })
    });

  it("1. GodAdmin (role: superadmin, canManageAdmins: true) CAN successfully execute loot award", async () => {
    mockValidateServerSession.mockResolvedValueOnce({
      ok: true,
      user: {
        id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
        username: "meowi",
        ign: "meowi",
        role: "superadmin",
        canManageAdmins: true,
        discordId: "233825012019232768",
        guildId: mockGuildId
      },
      member: {
        id: "mem-godadmin",
        ign: "meowi",
        guild_id: mockGuildId
      }
    });

    const res = await postAuctionAward(createAwardRequest());
    const json = await res.json();

    expect(res.status).toBe(200);
    expect(json.success).toBe(true);
    expect(mockSupabase.rpc).toHaveBeenCalledWith(
      "award_auction_request_atomic",
      expect.objectContaining({
        p_guild_id: mockGuildId,
        p_request_id: "req-award-101",
        p_actor_ign: "meowi",
        p_actor_role: "superadmin"
      })
    );
  });

  it("2. SuperAdmin (role: superadmin) CAN successfully execute loot award", async () => {
    mockValidateServerSession.mockResolvedValueOnce({
      ok: true,
      user: {
        id: "acc-superadmin-1",
        username: "super_officer",
        ign: "SuperOfficer",
        role: "superadmin",
        canManageAdmins: false,
        discordId: "123456789012345678",
        guildId: mockGuildId
      },
      member: {
        id: "mem-superadmin-1",
        ign: "SuperOfficer",
        guild_id: mockGuildId
      }
    });

    const res = await postAuctionAward(createAwardRequest());
    const json = await res.json();

    expect(res.status).toBe(200);
    expect(json.success).toBe(true);
    expect(mockSupabase.rpc).toHaveBeenCalledWith(
      "award_auction_request_atomic",
      expect.objectContaining({
        p_actor_ign: "SuperOfficer",
        p_actor_role: "superadmin"
      })
    );
  });

  it("3. Admin (role: admin) CAN successfully execute loot award", async () => {
    mockValidateServerSession.mockResolvedValueOnce({
      ok: true,
      user: {
        id: "acc-admin-1",
        username: "raid_officer",
        ign: "RaidOfficer",
        role: "admin",
        discordId: "234567890123456789",
        guildId: mockGuildId
      },
      member: {
        id: "mem-admin-1",
        ign: "RaidOfficer",
        guild_id: mockGuildId
      }
    });

    const res = await postAuctionAward(createAwardRequest());
    const json = await res.json();

    expect(res.status).toBe(200);
    expect(json.success).toBe(true);
    expect(mockSupabase.rpc).toHaveBeenCalledWith(
      "award_auction_request_atomic",
      expect.objectContaining({
        p_actor_ign: "RaidOfficer",
        p_actor_role: "admin"
      })
    );
  });

  it("4. Raid Leader alone (role: member) is FORBIDDEN with exact required error message", async () => {
    mockValidateServerSession.mockResolvedValueOnce({
      ok: true,
      user: {
        id: "acc-member-rl",
        username: "raid_leader_user",
        ign: "RaidLeaderIGN",
        role: "member", // Not an admin
        discordId: "345678901234567890",
        guildId: mockGuildId
      },
      member: {
        id: "mem-rl-1",
        ign: "RaidLeaderIGN",
        guild_id: mockGuildId,
        is_raid_leader: true
      }
    });

    const res = await postAuctionAward(createAwardRequest());
    const json = await res.json();

    expect(res.status).toBe(403);
    expect(json.success).toBe(false);
    expect(json.error).toBe("Forbidden: Only Admins and SuperAdmins can execute loot awards.");
    expect(mockSupabase.rpc).not.toHaveBeenCalled();
  });

  it("5. Discord Officer alone without website admin role (role: member) is FORBIDDEN", async () => {
    mockValidateServerSession.mockResolvedValueOnce({
      ok: true,
      user: {
        id: "acc-officer-discord-only",
        username: "discord_officer",
        ign: "DiscordOfficer",
        role: "member",
        discordId: "456789012345678901",
        guildId: mockGuildId
      },
      member: {
        id: "mem-officer-1",
        ign: "DiscordOfficer",
        guild_id: mockGuildId
      }
    });

    const res = await postAuctionAward(createAwardRequest());
    const json = await res.json();

    expect(res.status).toBe(403);
    expect(json.success).toBe(false);
    expect(json.error).toBe("Forbidden: Only Admins and SuperAdmins can execute loot awards.");
    expect(mockSupabase.rpc).not.toHaveBeenCalled();
  });

  it("6. Normal Member (role: member) is FORBIDDEN", async () => {
    mockValidateServerSession.mockResolvedValueOnce({
      ok: true,
      user: {
        id: "acc-normal-member",
        username: "guild_member",
        ign: "GuildMember",
        role: "member",
        discordId: "567890123456789012",
        guildId: mockGuildId
      },
      member: {
        id: "mem-member-1",
        ign: "GuildMember",
        guild_id: mockGuildId
      }
    });

    const res = await postAuctionAward(createAwardRequest());
    const json = await res.json();

    expect(res.status).toBe(403);
    expect(json.success).toBe(false);
    expect(json.error).toBe("Forbidden: Only Admins and SuperAdmins can execute loot awards.");
    expect(mockSupabase.rpc).not.toHaveBeenCalled();
  });

  it("7. Unauthenticated user is rejected with 401", async () => {
    mockValidateServerSession.mockResolvedValueOnce({
      ok: false,
      status: 401,
      error: "Sign in to continue."
    });

    const res = await postAuctionAward(createAwardRequest());
    const json = await res.json();

    expect(res.status).toBe(401);
    expect(json.success).toBe(false);
    expect(mockSupabase.rpc).not.toHaveBeenCalled();
  });

  it("8. Forged client-side role in body payload cannot bypass server session authorization", async () => {
    mockValidateServerSession.mockResolvedValueOnce({
      ok: true,
      user: {
        id: "acc-attacker",
        username: "attacker",
        ign: "Attacker",
        role: "member", // Authoritative server role is member
        discordId: "678901234567890123",
        guildId: mockGuildId
      }
    });

    const forgedReq = createAwardRequest({
      role: "superadmin", // Forged role
      actorRole: "godadmin"
    });

    const res = await postAuctionAward(forgedReq);
    const json = await res.json();

    expect(res.status).toBe(403);
    expect(json.success).toBe(false);
    expect(json.error).toBe("Forbidden: Only Admins and SuperAdmins can execute loot awards.");
    expect(mockSupabase.rpc).not.toHaveBeenCalled();
  });
});

describe("TASK 2 — Owner Badge Removal from Admins Page", () => {
  const mockAuthUser = {
    id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a",
    username: "meowi",
    ign: "meowi",
    role: "superadmin" as const,
    canManageAdmins: true,
    discordId: "233825012019232768",
    discordName: "meowi"
  };

  it("renders Admins page with Owner badge completely removed and GodAdmin shown as SuperAdmin", () => {
    const html = renderToStaticMarkup(
      <AdministratorManagementView authUser={mockAuthUser} />
    );

    // Verify Owner badges and labels are completely removed from presentation
    expect(html).not.toContain("SuperAdmin (Owner)");
    expect(html).not.toContain("Protected System Owner");

    // Must not contain standalone Owner badge
    // Check that no element renders text 'Owner' as a badge or title
    expect(html).not.toMatch(/>\s*Owner\s*</);

    // Verify standard SuperAdmin, Admin, and Member filter buttons and badges remain visible
    expect(html).toContain("SuperAdmin");
    expect(html).toContain("Admin");
    expect(html).toContain("Member");
  });
});
