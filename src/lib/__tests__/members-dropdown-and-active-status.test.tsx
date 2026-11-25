import fs from "node:fs";
import path from "node:path";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { normalizeMemberRow } from "@/src/lib/members";
import type { Member } from "@/src/types";

const { mockSupabase } = vi.hoisted(() => ({
  mockSupabase: {
    from: vi.fn(),
    rpc: vi.fn(),
  },
}));

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: vi.fn(),
  invalidateGuildRevalidationCache: vi.fn(),
  buildSessionFailureResponse: vi.fn((validated: any) =>
    new Response(JSON.stringify({ success: false, error: validated.error || "Unauthorized" }), {
      status: validated.status || 401,
      headers: { "Content-Type": "application/json" },
    })
  ),
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase,
  supabaseAdmin: mockSupabase,
}));

vi.mock("@/src/lib/member-discord-roles", () => ({
  syncMemberReactivationRoles: vi.fn(async () => ({
    attempted: false,
    synced: false,
    rolesAdded: [],
    rolesRemoved: [],
  })),
  syncMemberDeactivationRoles: vi.fn(async () => ({
    attempted: false,
    synced: false,
    rolesAdded: [],
    rolesRemoved: [],
  })),
}));

import { validateServerSession } from "@/src/lib/auth";
import { POST as updateMemberRoute } from "@/app/api/admin/member/update/route";
import { MembersView } from "@/src/features/members/MembersView";

describe("Change Class Portal Dropdown & Authoritative Active Member Status", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("1. normalizeMemberRow keeps status = 'Active' even when historical notes contain 'Archived - Replaced by ...'", () => {
    const aisSan = normalizeMemberRow({
      id: "62baee37-9484-4bac-bec3-5775ec313f96",
      ign: "Ais-san",
      main_class: "High Priest",
      status: "Active",
      notes: "Archived - Replaced by Soraka (2026-11-24 17:02:40.636253+00)",
    });
    expect(aisSan.status).toBe("Active");

    // Legacy mock fixtures with empty/missing status still fall back to Inactive if notes indicate archived
    const legacyArchived = normalizeMemberRow({
      id: "legacy-1",
      ign: "LegacyEx",
      main_class: "Sniper",
      status: "",
      notes: "Left Guild",
    });
    expect(legacyArchived.status).toBe("Inactive");
  });

  it("2. POST /api/admin/member/update clears stale 'Archived / Left Guild' notes on reactivation while preserving genuine officer notes", async () => {
    const memberId = "62baee37-9484-4bac-bec3-5775ec313f96";
    vi.mocked(validateServerSession).mockResolvedValue({
      ok: true,
      user: {
        id: "admin-1",
        ign: "OfficerAdmin",
        username: "officer",
        role: "admin",
        discordId: "999888777666555444",
        discordName: "officer",
      },
      member: { id: "m-admin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
    } as any);

    // Case A: Stale archival note -> p_notes cleared to ""
    mockSupabase.from.mockImplementationOnce(() => ({
      select: vi.fn().mockReturnThis(),
      eq: vi.fn().mockReturnThis(),
      maybeSingle: vi.fn().mockResolvedValue({
        data: {
          id: memberId,
          ign: "Ais-san",
          main_class: "High Priest",
          status: "Inactive",
          guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
          notes: "Archived - Replaced by Soraka (2026-11-24)",
        },
        error: null,
      }),
    }));
    mockSupabase.rpc.mockResolvedValueOnce({
      data: {
        success: true,
        member: {
          id: memberId,
          ign: "Ais-san",
          main_class: "High Priest",
          status: "Active",
          guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
          notes: "",
        },
      },
      error: null,
    });

    const reqA = new Request("https://www.lunaris-guild.online/api/admin/member/update", {
      method: "POST",
      headers: { "Content-Type": "application/json", Origin: "https://www.lunaris-guild.online" },
      body: JSON.stringify({ memberId, status: "Active" }),
    });
    const resA = await updateMemberRoute(reqA);
    expect(resA.status).toBe(200);
    expect(mockSupabase.rpc).toHaveBeenLastCalledWith(
      "update_member_atomic",
      expect.objectContaining({ p_status: "Active", p_notes: "" })
    );

    // Case B: Genuine officer note -> p_notes remains null (not overwritten)
    mockSupabase.from.mockImplementationOnce(() => ({
      select: vi.fn().mockReturnThis(),
      eq: vi.fn().mockReturnThis(),
      maybeSingle: vi.fn().mockResolvedValue({
        data: {
          id: memberId,
          ign: "Ais-san",
          main_class: "High Priest",
          status: "Inactive",
          guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
          notes: "Main WoE Healer squad lead",
        },
        error: null,
      }),
    }));
    mockSupabase.rpc.mockResolvedValueOnce({
      data: {
        success: true,
        member: {
          id: memberId,
          ign: "Ais-san",
          main_class: "High Priest",
          status: "Active",
          guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0",
          notes: "Main WoE Healer squad lead",
        },
      },
      error: null,
    });

    const reqB = new Request("https://www.lunaris-guild.online/api/admin/member/update", {
      method: "POST",
      headers: { "Content-Type": "application/json", Origin: "https://www.lunaris-guild.online" },
      body: JSON.stringify({ memberId, status: "Active" }),
    });
    const resB = await updateMemberRoute(reqB);
    expect(resB.status).toBe(200);
    expect(mockSupabase.rpc).toHaveBeenLastCalledWith(
      "update_member_atomic",
      expect.objectContaining({ p_status: "Active", p_notes: null })
    );
  });

  it("3. MembersView renders Change Class portal triggers on desktop & mobile and escapes table overflow clipping via createPortal", () => {
    const husky: Member = normalizeMemberRow({
      id: "11111111-1111-4111-8111-111111111111",
      ign: "Husky",
      discord_name: "deck1119",
      discord_id: "111222333444555666",
      main_class: "Bard",
      build_type: "Song Support",
      status: "Active",
      notes: "",
    });
    const aisSan: Member = normalizeMemberRow({
      id: "62baee37-9484-4bac-bec3-5775ec313f96",
      ign: "Ais-san",
      main_class: "High Priest",
      status: "Active",
      notes: "Archived - Replaced by Soraka (2026-11-24)",
    });
    const inactiveEx: Member = normalizeMemberRow({
      id: "22222222-2222-4222-8222-222222222222",
      ign: "DepartedEx",
      main_class: "Sniper",
      status: "Inactive",
      notes: "Archived",
    });

    const html = renderToStaticMarkup(
      <MembersView
        guildMembers={[husky, aisSan, inactiveEx]}
        classBenchmarks={[]}
        setGuildMembers={vi.fn()}
        onDeleteMember={vi.fn()}
        onVacateRosterMember={vi.fn()}
        membersLastSavedAt={null}
      />
    );

    // Both Husky and Ais-san count as Active (Active Only (2), 1 hidden)
    expect(html).toContain("Active Only (2)");
    expect(html).toContain("1 hidden");
    expect(html).toContain("Ais-san");
    // Both desktop table and mobile card triggers exist
    expect(html).toContain('title="Click to directly change class"');
    expect(html).toContain('title="Tap to directly change class"');

    // Verify portal implementation in MembersView.tsx escapes overflow-hidden table clipping
    const source = fs.readFileSync(
      path.resolve(process.cwd(), "src/features/members/MembersView.tsx"),
      "utf8"
    );
    expect(source).toContain('import { createPortal } from "react-dom";');
    expect(source).toContain("quick-class-dropdown-portal");
    expect(source).toContain("document.body");
    expect(source).toContain('position: "fixed"');
    expect(source).toContain("openUpward");
    expect(source).not.toContain(
      'className="absolute left-0 top-full mt-1.5 z-50 w-52 max-h-64 overflow-y-auto rounded-lg border border-slate-700 bg-slate-950 p-1.5 shadow-2xl"'
    );
  });
});
