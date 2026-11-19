import { describe, it, expect, vi, beforeEach } from "vitest";

// Hoisted mocks for auth and database
const { mockSupabase } = vi.hoisted(() => {
  return {
    mockSupabase: {
      from: vi.fn(),
      rpc: vi.fn()
    }
  };
});

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: vi.fn(),
  buildSessionFailureResponse: vi.fn((validated: any) => {
    return new Response(JSON.stringify({ success: false, error: validated.error || "Unauthorized" }), {
      status: validated.status || 401,
      headers: { "Content-Type": "application/json" }
    });
  }),
  SESSION_COOKIE_NAME: "lunaris_session"
}));

vi.mock("@/src/lib/supabase", () => ({
  supabase: mockSupabase
}));

vi.mock("@/src/lib/audit", () => ({
  logAuditEvent: vi.fn().mockResolvedValue(undefined),
  extractClientIp: vi.fn().mockReturnValue("127.0.0.1")
}));

import { validateServerSession } from "@/src/lib/auth";
import { GET as getAdminJobChanges } from "@/app/api/admin/job-change/route";
import { POST as deleteMember } from "@/app/api/admin/member/delete/route";
import { POST as updateMember } from "@/app/api/admin/member/update/route";
import { GET as getAdminLogs } from "@/app/api/admin/logs/route";

describe("TASK-P1-12 Step 1.12A — Admin API Route Security, Validation & Atomicity", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  // ===========================================================================
  // 1. B13-F01 — Protect GET /api/admin/job-change
  // ===========================================================================
  describe("B13-F01: GET /api/admin/job-change Authorization Gate", () => {
    it("rejects unauthenticated requests with 401", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        status: 401,
        error: "Authentication required"
      });

      const req = new Request("http://localhost:3000/api/admin/job-change", { method: "GET" });
      const res = await getAdminJobChanges(req);
      const json = await res.json();

      expect(res.status).toBe(401);
      expect(json.success).toBe(false);
      expect(vi.mocked(validateServerSession)).toHaveBeenCalledWith(
        expect.objectContaining({ requireAdmin: true })
      );
      expect(mockSupabase.from).not.toHaveBeenCalled();
    });

    it("rejects authenticated non-admin members with 403", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        status: 403,
        error: "Officer privileges required"
      });

      const req = new Request("http://localhost:3000/api/admin/job-change", { method: "GET" });
      const res = await getAdminJobChanges(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(mockSupabase.from).not.toHaveBeenCalled();
    });

    it("allows verified officers/admins and returns pending requests", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminUser", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      const mockQuery = {
        select: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        limit: vi.fn().mockResolvedValueOnce({
          data: [{ id: "req-1", ign: "Player1", current_class: "Sniper", requested_class: "Ranger", status: "pending" }],
          error: null
        })
      };
      mockSupabase.from.mockReturnValueOnce(mockQuery);

      const req = new Request("http://localhost:3000/api/admin/job-change", { method: "GET" });
      const res = await getAdminJobChanges(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.requests).toHaveLength(1);
      expect(json.requests[0].ign).toBe("Player1");
      expect(mockSupabase.from).toHaveBeenCalledWith("job_change_requests");
    });
  });

  // ===========================================================================
  // 2. B13-F02 & B13-F06 — Atomic Member Deletion & Actor Audit Attribution
  // ===========================================================================
  describe("B13-F02 & B13-F06: Atomic Member Deletion via RPC & Actor Audit", () => {
    it("rejects unauthenticated deletion requests with 401", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        status: 401,
        error: "Authentication required"
      });

      const req = new Request("http://localhost:3000/api/admin/member/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memberId: "11111111-1111-1111-1111-111111111111" })
      });
      const res = await deleteMember(req);
      const json = await res.json();

      expect(res.status).toBe(401);
      expect(json.success).toBe(false);
      expect(mockSupabase.rpc).not.toHaveBeenCalled();
    });

    it("rejects non-admin members with 403", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        status: 403,
        error: "Officer privileges required"
      });

      const req = new Request("http://localhost:3000/api/admin/member/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memberId: "11111111-1111-1111-1111-111111111111" })
      });
      const res = await deleteMember(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(mockSupabase.rpc).not.toHaveBeenCalled();
    });

    it("returns 404 when target member does not exist in database", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminUser", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      const findQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };
      mockSupabase.from.mockReturnValueOnce(findQuery);

      const req = new Request("http://localhost:3000/api/admin/member/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memberId: "22222222-2222-2222-2222-222222222222" })
      });
      const res = await deleteMember(req);
      const json = await res.json();

      expect(res.status).toBe(404);
      expect(json.success).toBe(false);
      expect(mockSupabase.rpc).not.toHaveBeenCalled();
    });

    it("executes atomic deletion via delete_member_atomic RPC with complete actor attribution", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminOfficer", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      const memberRecord = {
        id: "33333333-3333-3333-3333-333333333333",
        ign: "TargetUser",
        main_class: "Sniper",
        rank: "Member",
        guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0"
      };

      const findQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: memberRecord, error: null })
      };
      mockSupabase.from.mockReturnValueOnce(findQuery);

      mockSupabase.rpc.mockResolvedValueOnce({
        data: {
          success: true,
          deletedMemberId: memberRecord.id,
          deletedIgn: memberRecord.ign,
          clearedSlotsCount: 2
        },
        error: null
      });

      const req = new Request("http://localhost:3000/api/admin/member/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json", "User-Agent": "AdminClient/1.0" },
        body: JSON.stringify({ memberId: memberRecord.id })
      });
      const res = await deleteMember(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.deletedMemberId).toBe(memberRecord.id);
      expect(json.deletedIgn).toBe("TargetUser");
      expect(json.clearedSlotsCount).toBe(2);

      // Verify RPC invocation parameters (B13-F02, B13-F06)
      expect(mockSupabase.rpc).toHaveBeenCalledWith("delete_member_atomic", {
        p_member_id: memberRecord.id,
        p_guild_id: memberRecord.guild_id,
        p_actor_ign: "AdminOfficer",
        p_actor_role: "admin",
        p_client_ip: "127.0.0.1",
        p_user_agent: "AdminClient/1.0"
      });
    });

    it("fails closed without partial updates if the RPC returns an error", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminOfficer", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      const memberRecord = {
        id: "33333333-3333-3333-3333-333333333333",
        ign: "TargetUser",
        main_class: "Sniper",
        rank: "Member",
        guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0"
      };

      const findQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: memberRecord, error: null })
      };
      mockSupabase.from.mockReturnValueOnce(findQuery);

      // Injected database transaction failure
      mockSupabase.rpc.mockResolvedValueOnce({
        data: null,
        error: { message: "deadlock detected or connection closed" }
      });

      const req = new Request("http://localhost:3000/api/admin/member/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memberId: memberRecord.id })
      });
      const res = await deleteMember(req);
      const json = await res.json();

      expect(res.status).toBe(500);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Atomic member deletion failed");
    });
  });

  // ===========================================================================
  // 3. B13-F03 — Strict Member Update vs Creation Separation
  // ===========================================================================
  describe("B13-F03: Strict Update vs Creation & No Rogue Inserts on UUID Miss", () => {
    it("returns 404 when target UUID is not found, never inserting a new row", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminOfficer", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      const findQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null })
      };
      mockSupabase.from.mockReturnValueOnce(findQuery);

      const req = new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: "44444444-4444-4444-4444-444444444444",
          ign: "BrandNewIgn",
          mainClass: "High Priest"
        })
      });
      const res = await updateMember(req);
      const json = await res.json();

      expect(res.status).toBe(404);
      expect(json.success).toBe(false);
      expect(json.error).toContain("not found for update");
      // Must NOT have called insert
      expect(mockSupabase.from).toHaveBeenCalledTimes(1); // Only the select query
    });

    it("rejects duplicate IGN rename when another member already has that IGN with 409", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminOfficer", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      const existingMember = {
        id: "55555555-5555-5555-5555-555555555555",
        ign: "OldIgn",
        main_class: "Sniper",
        build_type: "ADL",
        role: "DPS",
        status: "Active",
        rank: "Member"
      };

      const findQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: existingMember, error: null })
      };
      // Duplicate check query
      const dupQuery = {
        select: vi.fn().mockReturnThis(),
        ilike: vi.fn().mockReturnThis(),
        neq: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: { id: "other-member", ign: "CollidingIgn" }, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(findQuery)
        .mockReturnValueOnce(dupQuery);

      const req = new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: existingMember.id,
          ign: "CollidingIgn",
          mainClass: "Sniper"
        })
      });
      const res = await updateMember(req);
      const json = await res.json();

      expect(res.status).toBe(409);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Another member already has the IGN");
    });

    it("successfully updates existing member and records audit log without inserting", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminOfficer", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      const existingMember = {
        id: "55555555-5555-5555-5555-555555555555",
        ign: "CurrentIgn",
        main_class: "Sniper",
        build_type: "ADL",
        role: "DPS",
        status: "Active",
        rank: "Member"
      };

      const findQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: existingMember, error: null })
      };

      const updatedRecord = { ...existingMember, main_class: "High Priest", role: "Healer" };

      mockSupabase.from
        .mockReturnValueOnce(findQuery);

      mockSupabase.rpc.mockResolvedValueOnce({
        data: { success: true, member: updatedRecord },
        error: null
      });

      const req = new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: existingMember.id,
          ign: "CurrentIgn",
          mainClass: "High Priest"
        })
      });
      const res = await updateMember(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.member.main_class).toBe("High Priest");
      expect(json.member.role).toBe("Healer");
    });

    it("rejects non-numeric Discord user ID format on /api/admin/member/update with 400", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminOfficer", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      const req = new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: "55555555-5555-5555-5555-555555555555",
          discordId: "@invalid-handle"
        })
      });
      const res = await updateMember(req);
      const json = await res.json();

      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Invalid Discord user ID format");
    });

    it("returns 409 conflict when uq_members_active_discord_id is violated during update", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminOfficer", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      const existingMember = {
        id: "55555555-5555-5555-5555-555555555555",
        ign: "Heiz666",
        main_class: "High Wizard",
        build_type: "Meteor",
        role: "DPS",
        status: "Active",
        rank: "Member",
        discord_id: "1082889557600632913"
      };

      const findQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: existingMember, error: null })
      };

      mockSupabase.from.mockReturnValueOnce(findQuery);
      mockSupabase.rpc.mockResolvedValueOnce({
        data: null,
        error: {
          code: "23505",
          message: 'duplicate key value violates unique constraint "uq_members_active_discord_id"'
        }
      });

      const req = new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: existingMember.id,
          discordId: "1552618751713878090"
        })
      });
      const res = await updateMember(req);
      const json = await res.json();

      expect(res.status).toBe(409);
      expect(json.success).toBe(false);
      expect(json.error).toBe("Another active member is already linked to this Discord user ID.");
    });
  });

  // ===========================================================================
  // 4. B13-F04 & B13-F05 — Log Analytics Query Category Inclusion & Ordering
  // ===========================================================================
  describe("B13-F04 & B13-F05: Log Analytics Category Filtering & Ordering", () => {
    it("rejects unauthenticated requests to logs API with 401", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: false,
        status: 401,
        error: "Authentication required"
      });

      const req = new Request("http://localhost:3000/api/admin/logs", { method: "GET" });
      const res = await getAdminLogs(req);
      const json = await res.json();

      expect(res.status).toBe(401);
      expect(json.success).toBe(false);
    });

    it("includes ACTIVITY category and paginates through 30-day analytics logs without truncation", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminOfficer", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      // 1. Primary paged query
      const pagedLogs = [
        { id: "log-1", category: "ACTIVITY", action: "PORTAL_LOGIN", actor_ign: "Player1", created_at: new Date().toISOString() }
      ];
      const pagedQuery = {
        select: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        neq: vi.fn().mockReturnThis(),
        or: vi.fn().mockReturnThis(),
        gte: vi.fn().mockReturnThis(),
        range: vi.fn().mockResolvedValueOnce({ data: pagedLogs, count: 1, error: null })
      };

      // 2. 30-day analytics query (single page with < 1000 items)
      const analyticsRows = [
        { category: "ACTIVITY", action: "USER_CLICK", actor_ign: "ActivePlayer", actor_role: "member", created_at: new Date().toISOString() },
        { category: "AUTH", action: "LOGIN_SUCCESS", actor_ign: "ActivePlayer", actor_role: "member", created_at: new Date().toISOString() }
      ];
      const analyticsQuery = {
        select: vi.fn().mockReturnThis(),
        gte: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        range: vi.fn().mockResolvedValueOnce({ data: analyticsRows, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(pagedQuery)
        .mockReturnValueOnce(analyticsQuery);

      const req = new Request("http://localhost:3000/api/admin/logs?page=1&limit=25", { method: "GET" });
      const res = await getAdminLogs(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Verify B13-F04: ACTIVITY records are included and ordered descending
      expect(analyticsQuery.gte).toHaveBeenCalledWith("created_at", expect.any(String));
      expect(analyticsQuery.order).toHaveBeenCalledWith("created_at", { ascending: false }); // B13-F05
      expect(analyticsQuery.range).toHaveBeenCalledWith(0, 999);

      // Verify activity analytics were calculated from the rows
      expect(json.analytics.totalActivityToday).toBe(1);
      expect(json.analytics.totalLoginsToday).toBe(1);
    });

    it("aggregates all records across multiple pages when >1,000 logs exist in 30-day window", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminOfficer", discordId: "123", discordName: "admin#0001", role: "admin" }
      });

      const pagedQuery = {
        select: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        neq: vi.fn().mockReturnThis(),
        or: vi.fn().mockReturnThis(),
        gte: vi.fn().mockReturnThis(),
        range: vi.fn().mockResolvedValueOnce({ data: [], count: 0, error: null })
      };

      // Page 1: 1,000 rows
      const page1Rows = Array.from({ length: 1000 }, (_, i) => ({
        category: "ACTIVITY",
        action: "CLICK",
        actor_ign: `Player_${i}`,
        actor_role: "member",
        created_at: new Date().toISOString()
      }));

      // Page 2: 250 rows (total 1,250 logs)
      const page2Rows = Array.from({ length: 250 }, (_, i) => ({
        category: "ACTIVITY",
        action: "CLICK",
        actor_ign: `Player_${1000 + i}`,
        actor_role: "member",
        created_at: new Date().toISOString()
      }));

      const analyticsQuery = {
        select: vi.fn().mockReturnThis(),
        gte: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        range: vi
          .fn()
          .mockResolvedValueOnce({ data: page1Rows, error: null })
          .mockResolvedValueOnce({ data: page2Rows, error: null })
      };

      mockSupabase.from
        .mockReturnValueOnce(pagedQuery)
        .mockReturnValue(analyticsQuery);

      const req = new Request("http://localhost:3000/api/admin/logs", { method: "GET" });
      const res = await getAdminLogs(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Verifies pagination retrieved both chunks without 1,000-record truncation
      expect(analyticsQuery.range).toHaveBeenCalledWith(0, 999);
      expect(analyticsQuery.range).toHaveBeenCalledWith(1000, 1999);
      expect(json.analytics.totalActivityToday).toBe(1250);
    });
  });

    it("redacts client_ip, nested IP details, and search oracle for SuperAdmin and below", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "superadmin-1", username: "SuperAdminOfficer", ign: "SuperOfficer", discordId: "123", discordName: "sa#0001", role: "superadmin" }
      });

      const pagedQuery = {
        select: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        neq: vi.fn().mockReturnThis(),
        or: vi.fn().mockReturnThis(),
        gte: vi.fn().mockReturnThis(),
        range: vi.fn().mockResolvedValueOnce({
          data: [
            {
              id: "log-1",
              category: "AUTH",
              action: "LOGIN_SUCCESS",
              actor_ign: "SuperOfficer",
              actor_role: "superadmin",
              client_ip: "203.0.113.195",
              details: { ip: "203.0.113.195", client_ip: "203.0.113.195", safe_key: "value" },
              created_at: new Date().toISOString()
            }
          ],
          count: 1,
          error: null
        })
      };

      const analyticsQuery = {
        select: vi.fn().mockReturnThis(),
        gte: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        range: vi.fn().mockResolvedValueOnce({
          data: [
            {
              category: "SECURITY",
              action: "LOGIN_FAILED_PASSWORD",
              actor_ign: "Unknown",
              actor_role: "member",
              target_name: "TargetPlayer",
              client_ip: "198.51.100.88",
              details: { reason: "Bad password" },
              created_at: new Date().toISOString()
            }
          ],
          error: null
        })
      };

      mockSupabase.from
        .mockReturnValueOnce(pagedQuery)
        .mockReturnValueOnce(analyticsQuery);

      const req = new Request("http://localhost:3000/api/admin/logs?search=198.51", { method: "GET" });
      const res = await getAdminLogs(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Verify search oracle blocking: client_ip.ilike is NOT included for SuperAdmin
      expect(pagedQuery.or).toHaveBeenCalledWith(
        "actor_ign.ilike.%19851%,target_name.ilike.%19851%,action.ilike.%19851%"
      );

      // Verify wire-level IP redaction in logs array
      expect(json.logs[0].client_ip).toBeNull();
      expect(json.logs[0].details.ip).toBeUndefined();
      expect(json.logs[0].details.client_ip).toBeUndefined();
      expect(json.logs[0].details.safe_key).toBe("value");

      // Verify securityAlerts clientIp redaction
      expect(json.analytics.securityAlerts[0].clientIp).toBe("");
    });

    it("preserves full client_ip, nested IP details, and search filter for GodAdmin", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "09a2b017-d15b-46e9-8a8f-e247c4b98a9a", username: "meowi", ign: "Meowi", discordId: "999", discordName: "meowi#0001", role: "superadmin" }
      });

      const pagedQuery = {
        select: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        neq: vi.fn().mockReturnThis(),
        or: vi.fn().mockReturnThis(),
        gte: vi.fn().mockReturnThis(),
        range: vi.fn().mockResolvedValueOnce({
          data: [
            {
              id: "log-1",
              category: "AUTH",
              action: "LOGIN_SUCCESS",
              actor_ign: "Meowi",
              actor_role: "godadmin",
              client_ip: "203.0.113.195",
              details: { ip: "203.0.113.195", safe_key: "value" },
              created_at: new Date().toISOString()
            }
          ],
          count: 1,
          error: null
        })
      };

      const analyticsQuery = {
        select: vi.fn().mockReturnThis(),
        gte: vi.fn().mockReturnThis(),
        order: vi.fn().mockReturnThis(),
        range: vi.fn().mockResolvedValueOnce({
          data: [
            {
              category: "SECURITY",
              action: "LOGIN_FAILED_PASSWORD",
              actor_ign: "Unknown",
              actor_role: "member",
              target_name: "TargetPlayer",
              client_ip: "198.51.100.88",
              details: { reason: "Bad password" },
              created_at: new Date().toISOString()
            }
          ],
          error: null
        })
      };

      mockSupabase.from
        .mockReturnValueOnce(pagedQuery)
        .mockReturnValueOnce(analyticsQuery);

      const req = new Request("http://localhost:3000/api/admin/logs?search=198.51", { method: "GET" });
      const res = await getAdminLogs(req);
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);

      // Verify search oracle is active for GodAdmin
      expect(pagedQuery.or).toHaveBeenCalledWith(
        "actor_ign.ilike.%19851%,target_name.ilike.%19851%,action.ilike.%19851%,client_ip.ilike.%19851%"
      );

      // Verify full IP retention for GodAdmin
      expect(json.logs[0].client_ip).toBe("203.0.113.195");
      expect(json.logs[0].details.ip).toBe("203.0.113.195");
      expect(json.analytics.securityAlerts[0].clientIp).toBe("198.51.100.88");
    });


  // ===========================================================================
  // 5. Cross-Guild Boundary Isolation & Role Access Boundary Enforcement
  // ===========================================================================
  describe("Admin Role Authorization & Cross-Guild Isolation Boundaries", () => {
    it("denies non-admin roles (e.g. member/captain) across all administrative endpoints with 403", async () => {
      vi.mocked(validateServerSession).mockResolvedValue({
        ok: false,
        status: 403,
        error: "Forbidden: Officer access required."
      });

      // 1. GET /api/admin/job-change
      const resJob = await getAdminJobChanges(new Request("http://localhost:3000/api/admin/job-change", { method: "GET" }));
      expect(resJob.status).toBe(403);

      // 2. POST /api/admin/member/delete
      const resDel = await deleteMember(new Request("http://localhost:3000/api/admin/member/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memberId: "m-1" })
      }));
      expect(resDel.status).toBe(403);

      // 3. POST /api/admin/member/update
      const resUpd = await updateMember(new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memberId: "m-1", ign: "Test" })
      }));
      expect(resUpd.status).toBe(403);

      // 4. GET /api/admin/logs
      const resLogs = await getAdminLogs(new Request("http://localhost:3000/api/admin/logs", { method: "GET" }));
      expect(resLogs.status).toBe(403);
    });

    it("rejects cross-guild member deletion when target member belongs to another guild", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminGuildA", discordId: "123", discordName: "admin#0001", role: "admin" },
        member: { id: "admin-m1", guild_id: "00000000-0000-0000-0000-000000000001" } as any
      });

      // Target member in Guild B
      const foreignMember = {
        id: "e1111111-1111-1111-1111-111111111111",
        ign: "GuildBMember",
        main_class: "Sniper",
        rank: "Member",
        guild_id: "00000000-0000-0000-0000-000000000002"
      };

      const selectQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        ilike: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: foreignMember, error: null })
      };
      mockSupabase.from.mockReturnValueOnce(selectQuery);

      const req = new Request("http://localhost:3000/api/admin/member/delete", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ memberId: foreignMember.id })
      });
      const res = await deleteMember(req);
      const json = await res.json();

      expect(res.status).toBe(403);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Cross-guild member deletion denied");
      expect(mockSupabase.rpc).not.toHaveBeenCalled();
    });

    it("handles database unique constraint violation (code 23505) during concurrent rename collision", async () => {
      vi.mocked(validateServerSession).mockResolvedValueOnce({
        ok: true,
        status: 200,
        user: { id: "admin-1", username: "Admin", ign: "AdminOfficer", discordId: "123", discordName: "admin#0001", role: "admin" },
        member: { id: "admin-m1", guild_id: "00000000-0000-0000-0000-000000000001" } as any
      });

      const existingMember = {
        id: "d0000000-0000-0000-0000-000000000001",
        ign: "OldIgn",
        guild_id: "00000000-0000-0000-0000-000000000001",
        main_class: "Sniper",
        build_type: "ADL",
        role: "DPS",
        status: "Active",
        rank: "Member"
      };

      const findQuery = {
        select: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: existingMember, error: null })
      };

      const dupQuery = {
        select: vi.fn().mockReturnThis(),
        ilike: vi.fn().mockReturnThis(),
        neq: vi.fn().mockReturnThis(),
        eq: vi.fn().mockReturnThis(),
        limit: vi.fn().mockReturnThis(),
        maybeSingle: vi.fn().mockResolvedValueOnce({ data: null, error: null }) // passed pre-check
      };

      mockSupabase.from
        .mockReturnValueOnce(findQuery)
        .mockReturnValueOnce(dupQuery);

      mockSupabase.rpc.mockResolvedValueOnce({
        data: null,
        error: { code: "23505", message: "duplicate key value violates unique constraint" }
      });

      const req = new Request("http://localhost:3000/api/admin/member/update", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          memberId: existingMember.id,
          ign: "CollidingIgn"
        })
      });
      const res = await updateMember(req);
      const json = await res.json();

      expect(res.status).toBe(409);
      expect(json.success).toBe(false);
      expect(json.error).toContain("Another member already has the IGN");
    });
  });
});
