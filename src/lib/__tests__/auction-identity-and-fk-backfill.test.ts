import { describe, it, expect, vi, beforeEach } from "vitest";
import { GET as auctionQueueGet } from "@/app/api/auction/queue/route";
import { POST as auctionCancelPost } from "@/app/api/member/auction/cancel/route";
import { POST as auctionRequestPost } from "@/app/api/member/auction/request/route";

const mockRpc = vi.fn();
const mockFrom = vi.fn();

vi.mock("@/src/lib/supabase", () => ({
  supabase: {
    rpc: (...args: any[]) => mockRpc(...args),
    from: (...args: any[]) => mockFrom(...args)
  }
}));

const mockValidateServerSession = vi.fn();

vi.mock("@/src/lib/auth", () => ({
  validateServerSession: (...args: any[]) => mockValidateServerSession(...args),
  buildSessionFailureResponse: vi.fn().mockReturnValue(new Response(JSON.stringify({ error: "Unauthorized" }), { status: 401 })),
  SESSION_COOKIE_NAME: "lunaris_session"
}));

vi.mock("next/headers", () => ({
  cookies: vi.fn().mockResolvedValue({
    get: vi.fn().mockReturnValue({ value: "test-token" })
  })
}));

describe("Auction Identity Backfill & Foreign Key Integrity", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  describe("GET /api/auction/queue", () => {
    it("returns memberId on bidders and recentAwards when populated in auction_requests", async () => {
      mockValidateServerSession.mockResolvedValue({
        ok: true,
        user: { id: "officer-uuid-1", ign: "Oinkie", role: "admin", guildId: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" },
        member: { id: "officer-uuid-1", ign: "Oinkie", role: "admin", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" }
      });

      mockFrom.mockImplementation((table: string) => {
        if (table === "auction_requests") {
          return {
            select: vi.fn().mockImplementation((cols: string, opts?: any) => {
              if (opts?.count === "exact" && opts?.head === true) {
                const countChain: any = {
                  eq: vi.fn().mockReturnThis(),
                  or: vi.fn().mockReturnThis(),
                  then: (fn: any) => Promise.resolve({ count: 10, error: null }).then(fn)
                };
                return countChain;
              }
              if (cols.includes("awarded_at")) {
                const chain: any = {
                  eq: vi.fn().mockReturnThis(),
                  or: vi.fn().mockReturnThis(),
                  in: vi.fn().mockReturnThis(),
                  order: vi.fn().mockReturnThis(),
                  limit: vi.fn().mockReturnThis(),
                  then: (resolve: any) =>
                    Promise.resolve({
                      data: [
                        {
                          request_id: "req-awarded-1",
                          member_id: "mem-oinkie-uuid",
                          user_id: "386404730953269253",
                          ign: "Oinkie",
                          category: "Gear",
                          canonical_item: "Excalibur",
                          unit_label: "1/1",
                          status: "Awarded",
                          awarded_at: "2026-11-04T12:00:00Z"
                        }
                      ],
                      error: null
                    }).then(resolve)
                };
                return chain;
              }

              // pending query
              const chain: any = {
                eq: vi.fn().mockReturnThis(),
                or: vi.fn().mockReturnThis(),
                ilike: vi.fn().mockReturnThis(),
                order: vi.fn().mockReturnThis(),
                then: (resolve: any) =>
                  Promise.resolve({
                    data: [
                      {
                        request_id: "req-pending-1",
                        member_id: "mem-oinkie-uuid",
                        user_id: "386404730953269253",
                        ign: "Oinkie",
                        category: "Card",
                        canonical_item: "Ghostring Card",
                        unit_label: "1/1",
                        status: "Pending",
                        created_at: "2026-11-04T10:00:00Z"
                      }
                    ],
                    error: null
                  }).then(resolve)
              };
              return chain;
            })
          };
        }
        if (table === "guild_settings") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                maybeSingle: vi.fn().mockResolvedValue({ data: null, error: null })
              })
            })
          };
        }
        if (table === "members") {
          return {
            select: vi.fn().mockReturnValue({
              eq: vi.fn().mockReturnValue({
                or: vi.fn().mockResolvedValue({
                  data: [{ id: "mem-oinkie-uuid", ign: "Oinkie", previous_igns: [] }],
                  error: null
                })
              })
            })
          };
        }
        return {};
      });

      const res = await auctionQueueGet(new Request("https://lunaris-olive.vercel.app/api/auction/queue"));
      const json = await res.json();

      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(json.items).toHaveLength(1);
      expect(json.items[0].bidders[0].memberId).toBe("mem-oinkie-uuid");
      expect(json.items[0].bidders[0].ign).toBe("Oinkie");
      expect(json.recentAwards).toHaveLength(1);
      expect(json.recentAwards[0].memberId).toBe("mem-oinkie-uuid");
    });
  });

  describe("POST /api/member/auction/cancel", () => {
    it("allows member cancellation when member_id matches session member id", async () => {
      mockValidateServerSession.mockResolvedValue({
        ok: true,
        user: { id: "user-uuid-1", ign: "OinkieRenamed", role: "member", discordId: "386404730953269253" },
        member: { id: "mem-oinkie-uuid", ign: "OinkieRenamed", role: "member", discord_id: "386404730953269253" }
      });

      mockFrom.mockReturnValue({
        select: vi.fn().mockReturnValue({
          eq: vi.fn().mockReturnValue({
            limit: vi.fn().mockReturnValue({
              maybeSingle: vi.fn().mockResolvedValue({
                data: {
                  request_id: "req-probe-1",
                  member_id: "mem-oinkie-uuid",
                  user_id: "386404730953269253",
                  ign: "OinkieOld",
                  canonical_item: "Ghostring Card",
                  status: "Pending"
                },
                error: null
              })
            })
          })
        })
      });

      mockRpc.mockResolvedValue({
        data: { success: true },
        error: null
      });

      const res = await auctionCancelPost(
        new Request("https://lunaris-olive.vercel.app/api/member/auction/cancel", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ requestId: "req-probe-1" })
        })
      );

      const json = await res.json();
      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(mockRpc).toHaveBeenCalledWith("cancel_auction_request_atomic", expect.objectContaining({
        p_request_id: "req-probe-1"
      }));
    });
  });

  describe("POST /api/member/auction/request", () => {
    it("attaches member_id to inserted auction requests", async () => {
      mockValidateServerSession.mockResolvedValue({
        ok: true,
        user: { id: "user-uuid-1", ign: "Oinkie", role: "member", discordId: "386404730953269253" },
        member: { id: "mem-oinkie-uuid", ign: "Oinkie", role: "member", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" }
      });

      let insertedRows: any[] = [];
      mockFrom.mockImplementation((table: string) => {
        if (table === "auction_requests") {
          return {
            insert: vi.fn().mockImplementation((rows: any[]) => {
              insertedRows = rows;
              return Promise.resolve({ error: null });
            })
          };
        }
        return {};
      });

      const res = await auctionRequestPost(
        new Request("https://lunaris-olive.vercel.app/api/member/auction/request", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ category: "Card", itemName: "Ghostring Card", quantity: 2 })
        })
      );

      const json = await res.json();
      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(insertedRows).toHaveLength(2);
      expect(insertedRows[0].member_id).toBe("mem-oinkie-uuid");
      expect(insertedRows[0].user_id).toBe("386404730953269253");
      expect(insertedRows[0].guild_id).toBe("0ffee6ae-2ae3-49bf-a826-bd6844e04cf0");
      expect(insertedRows[0].ign).toBe("Oinkie");
    });
  });

  describe("Auction item / category cross-validation", () => {
    const session = {
      ok: true,
      user: { id: "user-uuid-1", ign: "Oinkie", role: "member", discordId: "386404730953269253" },
      member: { id: "mem-oinkie-uuid", ign: "Oinkie", role: "member", guild_id: "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0" }
    };

    const postRequest = (category: string, itemName: string) =>
      auctionRequestPost(
        new Request("https://lunaris-olive.vercel.app/api/member/auction/request", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ category, itemName, quantity: 1 })
        })
      );

    it("rejects a Chest item submitted under the Relic category", async () => {
      mockValidateServerSession.mockResolvedValue(session);
      const insertSpy = vi.fn().mockResolvedValue({ error: null });
      mockFrom.mockImplementation((table: string) =>
        table === "auction_requests" ? { insert: insertSpy } : {}
      );

      const res = await postRequest("Relic", "Ymir's Radiant Orange Chest: Omniverse");
      const json = await res.json();
      expect(res.status).toBe(400);
      expect(json.success).toBe(false);
      expect(String(json.error)).toContain("Chest item");
      expect(insertSpy).not.toHaveBeenCalled();
    });

    it("rejects a Ymir relic carrying a non PHY/Magic tier", async () => {
      mockValidateServerSession.mockResolvedValue(session);
      const insertSpy = vi.fn().mockResolvedValue({ error: null });
      mockFrom.mockImplementation((table: string) =>
        table === "auction_requests" ? { insert: insertSpy } : {}
      );

      const res = await postRequest("Relic", "Ymir's Crown PHY: Sage");
      const json = await res.json();
      expect(res.status).toBe(400);
      expect(String(json.error)).toContain("PHY or Magic");
      expect(insertSpy).not.toHaveBeenCalled();
    });

    it("canonicalizes a valid Ymir relic tier submitted from the web portal", async () => {
      mockValidateServerSession.mockResolvedValue(session);
      let insertedRows: any[] = [];
      mockFrom.mockImplementation((table: string) =>
        table === "auction_requests"
          ? {
              insert: vi.fn().mockImplementation((rows: any[]) => {
                insertedRows = rows;
                return Promise.resolve({ error: null });
              })
            }
          : {}
      );

      const res = await postRequest("Relic", "ymir's wings - phy");
      const json = await res.json();
      expect(res.status).toBe(200);
      expect(json.success).toBe(true);
      expect(insertedRows[0].canonical_item).toBe("Ymir's Wings: PHY");
    });

    it("accepts and canonicalizes Ymir's Amethyst Chest under Chest and rejects ambiguous chest names", async () => {
      mockValidateServerSession.mockResolvedValue(session);
      let insertedRows: any[] = [];
      mockFrom.mockImplementation((table: string) =>
        table === "auction_requests"
          ? {
              insert: vi.fn().mockImplementation((rows: any[]) => {
                insertedRows = rows;
                return Promise.resolve({ error: null });
              })
            }
          : {}
      );

      const okRes = await postRequest("Chest", "Ymir's Amethyst Chest: Omniverse");
      const okJson = await okRes.json();
      expect(okRes.status).toBe(200);
      expect(okJson.success).toBe(true);
      expect(insertedRows[0].canonical_item).toBe("Ymir's Amethyst Chest");

      const badRes = await postRequest("Chest", "Ymir's Chest");
      const badJson = await badRes.json();
      expect(badRes.status).toBe(400);
      expect(String(badJson.error)).toContain("Ymir's Amethyst Chest");
    });

    it("accepts Ymir Crystal under Material and rejects Material filed under Relic", async () => {
      mockValidateServerSession.mockResolvedValue(session);
      let insertedRows: any[] = [];
      mockFrom.mockImplementation((table: string) =>
        table === "auction_requests"
          ? {
              insert: vi.fn().mockImplementation((rows: any[]) => {
                insertedRows = rows;
                return Promise.resolve({ error: null });
              })
            }
          : {}
      );

      const okRes = await postRequest("Material", "ymir's crystal");
      const okJson = await okRes.json();
      expect(okRes.status).toBe(200);
      expect(okJson.success).toBe(true);
      expect(insertedRows[0].category).toBe("Material");
      expect(insertedRows[0].canonical_item).toBe("Ymir Crystal");

      const wrongCatRes = await postRequest("Relic", "Ymir Crystal");
      const wrongCatJson = await wrongCatRes.json();
      expect(wrongCatRes.status).toBe(400);
      expect(String(wrongCatJson.error)).toContain("Material item");

      // Harmony Crystal (Relic) must not collide with Ymir Crystal (Material)
      const harmonyRes = await postRequest("Relic", "Harmony Crystal: Sage");
      const harmonyJson = await harmonyRes.json();
      expect(harmonyRes.status).toBe(200);
      expect(harmonyJson.success).toBe(true);
    });
  });
});
