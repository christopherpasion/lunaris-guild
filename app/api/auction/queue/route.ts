import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import { supabase } from "@/src/lib/supabase";
import { SESSION_COOKIE_NAME, validateServerSession } from "@/src/lib/auth";
import { escapeIlikePattern, isExactCaseInsensitiveMatch, resolveAuthenticatedMemberRecord } from "@/src/lib/auth-policy";

export const dynamic = "force-dynamic";

export interface AuctionQueueBidder {
  ign: string;
  qty: number;
  memberId?: string | null;
  requestId?: string;
  isPriority?: boolean;
  priorityRank?: number;
}

export interface AuctionQueueItem {
  itemName: string;
  category: "Card" | "Gear" | "Relic" | "Chest" | "Material";
  totalUnits: number;
  totalBidders: number;
  bidders: AuctionQueueBidder[];
}

export async function GET(request: Request) {
  try {
    if (!supabase) {
      return NextResponse.json(
        { success: false, error: "Supabase client unconfigured", items: [] },
        { status: 500 }
      );
    }

    // Check if session belongs to an authorized live-revalidated officer/admin (B01-F02)
    let token: string | null = null;
    try {
      const cookieStore = await cookies();
      token = cookieStore.get(SESSION_COOKIE_NAME)?.value ?? null;
    } catch {
      token = null;
    }
    if (!token && request) {
      try {
        const cookieHeader = request.headers?.get("cookie");
        if (cookieHeader) {
          const match = cookieHeader.match(new RegExp(`(?:^|;\\s*)${SESSION_COOKIE_NAME}=([^;]*)`));
          if (match) token = decodeURIComponent(match[1]);
        }
      } catch {
        token = null;
      }
    }

    const validatedSession = token
      ? await validateServerSession({
          token,
          requireAdmin: false,
          supabaseClient: supabase
        })
      : null;
    const sessionUser = validatedSession?.ok ? validatedSession.user : null;
    if (!sessionUser) {
      return NextResponse.json(
        { success: false, error: "Authentication required to view auction queue.", items: [], recentAwards: [] },
        { status: 401 }
      );
    }
    const isOfficer = sessionUser.role === "admin" || sessionUser.role === "superadmin";

    const rawCallerGuildId = (validatedSession?.member as any)?.guild_id || (sessionUser as any)?.guildId || null;
    const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
    const callerGuildId =
      typeof rawCallerGuildId === "string" && UUID_REGEX.test(rawCallerGuildId.trim())
        ? rawCallerGuildId.trim()
        : null;

    const { searchParams } = new URL(request.url);
    const categoryParam = searchParams.get("category"); // 'All', 'Card', 'Gear', 'Relic'
    const memberIgnParam = searchParams.get("memberIgn") || searchParams.get("ign");

    // B17-F06: Server-verified identity resolution for award history
    let targetIgns: string[] = [];
    let effectiveGuildId: string | null = callerGuildId;

    if (memberIgnParam && !sessionUser) {
      // Unauthenticated caller cannot inspect specific member's private award history
      return NextResponse.json(
        { success: false, error: "Authentication required to query member-specific award history.", items: [], recentAwards: [] },
        { status: 401 }
      );
    }

    if (memberIgnParam && sessionUser && !isOfficer) {
      // Regular authenticated member: reuse validatedSession.member when previous_igns is already loaded,
      // otherwise fallback to resolveAuthenticatedMemberRecord
      const sessionMember = validatedSession?.member as {
        id?: string;
        ign?: string;
        guild_id?: string | null;
        previous_igns?: string[] | null;
      } | null | undefined;

      let verifiedMember: {
        id: string;
        ign: string;
        guild_id?: string | null;
        previous_igns?: string[] | null;
      } | null = null;

      if (sessionMember && typeof sessionMember.id === "string" && typeof sessionMember.ign === "string" && "previous_igns" in sessionMember) {
        verifiedMember = {
          id: sessionMember.id,
          ign: sessionMember.ign,
          guild_id: sessionMember.guild_id,
          previous_igns: sessionMember.previous_igns
        };
      } else {
        const memberLookup = await resolveAuthenticatedMemberRecord<{
          id: string;
          ign: string;
          guild_id?: string | null;
          previous_igns?: string[] | null;
        }>({
          supabaseClient: supabase,
          selectColumns: "id, ign, guild_id, previous_igns",
          sessionUser
        });

        if (!memberLookup.member || memberLookup.conflict || memberLookup.ambiguous) {
          return NextResponse.json(
            { success: false, error: "Forbidden: Member identity could not be verified for award history.", items: [], recentAwards: [] },
            { status: 403 }
          );
        }
        verifiedMember = memberLookup.member;
      }
      if (verifiedMember.guild_id) {
        effectiveGuildId = verifiedMember.guild_id;
      }

      const allowedIgns = [verifiedMember.ign, ...(verifiedMember.previous_igns || [])];

      // If client supplied an explicit query param, verify it matches their own verified identity
      const cleanParam = memberIgnParam.trim();
      const matchesOwnIdentity = allowedIgns.some((own) => isExactCaseInsensitiveMatch(own, cleanParam));
      if (!matchesOwnIdentity) {
        return NextResponse.json(
          { success: false, error: "Forbidden: You may only query your own award history.", items: [], recentAwards: [] },
          { status: 403 }
        );
      }

      // Filter strictly by authenticated member's verified identity
      targetIgns = allowedIgns;
    } else if (isOfficer && memberIgnParam && memberIgnParam.trim()) {
      // Officer inspecting specific member's history: lookup canonical record in officer's guild
      const cleanTarget = memberIgnParam.trim();
      let memQ = supabase.from("members").select("id, ign, previous_igns, guild_id");
      if (callerGuildId) {
        memQ = memQ.eq("guild_id", callerGuildId);
      }
      memQ = memQ.ilike("ign", escapeIlikePattern(cleanTarget));
      const { data: matchedMember } = await memQ.limit(1).maybeSingle();
      if (matchedMember) {
        targetIgns = [matchedMember.ign, ...(matchedMember.previous_igns || [])];
        if (matchedMember.guild_id) {
          effectiveGuildId = matchedMember.guild_id;
        }
      } else {
        // Fail-closed: unlinked or cross-guild member query yields no records
        targetIgns = [];
      }
    }

    let query = supabase
      .from("auction_requests")
      .select("request_id, member_id, user_id, ign, category, canonical_item, unit_label, status, created_at, sheet_timestamp")
      .eq("status", "Pending")
      .order("created_at", { ascending: true });

    const CANONICAL_LUNARIS_GUILD_ID = "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0";
    const isCanonicalLunarisGuild = !effectiveGuildId || effectiveGuildId === CANONICAL_LUNARIS_GUILD_ID;

    if (effectiveGuildId) {
      if (isCanonicalLunarisGuild && typeof (query as any).or === "function") {
        query = query.or(`guild_id.eq.${effectiveGuildId},guild_id.is.null`);
      } else {
        query = query.eq("guild_id", effectiveGuildId);
      }
    }

    if (categoryParam && categoryParam !== "All") {
      query = query.ilike("category", escapeIlikePattern(categoryParam.trim()));
    }

    let awardedQuery = supabase
      .from("auction_requests")
      .select("request_id, member_id, user_id, ign, category, canonical_item, unit_label, status, created_at, updated_at, awarded_at, sheet_timestamp")
      .eq("status", "Awarded");

    if (effectiveGuildId) {
      if (isCanonicalLunarisGuild && typeof (awardedQuery as any).or === "function") {
        awardedQuery = awardedQuery.or(`guild_id.eq.${effectiveGuildId},guild_id.is.null`);
      } else {
        awardedQuery = awardedQuery.eq("guild_id", effectiveGuildId);
      }
    }

    // B17-F06: Apply member scoping in SQL BEFORE result limit so complete past wins are discoverable
    if (memberIgnParam) {
      if (targetIgns.length > 0) {
        if (typeof awardedQuery.in === "function") {
          awardedQuery = awardedQuery.in("ign", targetIgns);
        }
      } else {
        // Explicit member search matched no verified records in guild -> fail-closed with empty
        if (typeof awardedQuery.in === "function") {
          awardedQuery = awardedQuery.in("ign", ["__NO_MATCH_FAIL_CLOSED__"]);
        }
      }
    }

    const historyLimit = targetIgns.length > 0 ? 50 : 30;
    awardedQuery = awardedQuery
      .order("awarded_at", { ascending: false, nullsFirst: false })
      .order("updated_at", { ascending: false })
      .order("request_id", { ascending: true })
      .limit(historyLimit);

    let totalBidsQ = supabase.from("auction_requests").select("*", { count: "exact", head: true });
    let totalAwardedQ = supabase.from("auction_requests").select("*", { count: "exact", head: true }).eq("status", "Awarded");

    if (effectiveGuildId) {
      if (isCanonicalLunarisGuild && typeof (totalBidsQ as any).or === "function") {
        totalBidsQ = totalBidsQ.or(`guild_id.eq.${effectiveGuildId},guild_id.is.null`);
        totalAwardedQ = totalAwardedQ.or(`guild_id.eq.${effectiveGuildId},guild_id.is.null`);
      } else {
        totalBidsQ = totalBidsQ.eq("guild_id", effectiveGuildId);
        totalAwardedQ = totalAwardedQ.eq("guild_id", effectiveGuildId);
      }
    }

    // Safely query active members for alias resolution (fail-safe and test-mock compatible)
    const resolveActiveMemberAliases = async () => {
      try {
        if (!supabase) return [];
        const memTable = supabase.from("members");
        if (typeof (memTable as any)?.select !== "function") return [];
        let mQ = (memTable as any).select("ign, previous_igns");
        if (typeof mQ?.eq === "function") {
          mQ = mQ.eq("status", "Active");
        }
        if (effectiveGuildId) {
          if (isCanonicalLunarisGuild && typeof mQ?.or === "function") {
            mQ = mQ.or(`guild_id.eq.${effectiveGuildId},guild_id.is.null`);
          } else if (typeof mQ?.eq === "function") {
            mQ = mQ.eq("guild_id", effectiveGuildId);
          }
        }
        const res = await mQ;
        return Array.isArray(res?.data) ? res.data : [];
      } catch {
        return [];
      }
    };

    // Fetch pending bids, priority settings, award counts, and active member aliases
    const [
      { data: rowsData, error: rowsError },
      { data: settingRow },
      { data: awardedData },
      { count: totalBidsCount },
      { count: totalAwardedCount },
      activeMembersData
    ] = await Promise.all([
      query,
      supabase.from("guild_settings").select("value").eq("key", "auction_priority_categories").maybeSingle(),
      awardedQuery,
      totalBidsQ,
      totalAwardedQ,
      resolveActiveMemberAliases()
    ]);

    // Build bidirectional alias group map and canonical IGN mapping for all active members
    // (e.g. Kid <-> 天使KiD, Joshii <-> 上帝Joshii, Helper -> SSSSSSSSSSSSSS)
    const aliasGroupMap = new Map<string, string[]>();
    const canonicalIgnMap = new Map<string, string>();
    for (const m of activeMembersData || []) {
      const names: string[] = [];
      const canonical = typeof m?.ign === "string" && m.ign.trim() ? m.ign.trim() : null;
      if (canonical) {
        names.push(canonical.toLowerCase());
        canonicalIgnMap.set(canonical.toLowerCase(), canonical);
      }
      if (Array.isArray(m?.previous_igns)) {
        for (const p of m.previous_igns) {
          if (p && typeof p === "string" && p.trim()) {
            const alias = p.trim();
            names.push(alias.toLowerCase());
            if (canonical) {
              canonicalIgnMap.set(alias.toLowerCase(), canonical);
            }
          }
        }
      }
      for (const n of names) {
        aliasGroupMap.set(n, names);
      }
    }

    if (rowsError) {
      throw rowsError;
    }

    // Parse category priorities
    let priorities: { Card: string[]; Relic: string[]; Gear: string[]; Chest: string[]; Material: string[] } = {
      Card: [],
      Relic: [],
      Gear: [],
      Chest: [],
      Material: []
    };
    if (settingRow?.value) {
      try {
        const parsed = typeof settingRow.value === "string" ? JSON.parse(settingRow.value) : settingRow.value;
        if (parsed && typeof parsed === "object") {
          priorities = {
            Card: Array.isArray(parsed.Card) ? parsed.Card : [],
            Relic: Array.isArray(parsed.Relic) ? parsed.Relic : [],
            Gear: Array.isArray(parsed.Gear) ? parsed.Gear : [],
            Chest: Array.isArray(parsed.Chest) ? parsed.Chest : [],
            Material: Array.isArray(parsed.Material) ? parsed.Material : []
          };
        }
      } catch (e) {
        console.warn("Failed to parse auction_priority_categories in queue GET:", e);
      }
    }

    const buildPriorityMap = (list: string[]) => {
      const map = new Map<string, number>();
      list.forEach((ign, idx) => {
        if (ign && ign.trim()) {
          const lower = ign.trim().toLowerCase();
          map.set(lower, idx);
          // Also set the exact same priority rank for any historical or current aliases of this member
          const aliases = aliasGroupMap.get(lower) || [];
          for (const a of aliases) {
            if (!map.has(a)) {
              map.set(a, idx);
            }
          }
        }
      });
      return map;
    };

    const cardPrioMap = buildPriorityMap(priorities.Card);
    const relicPrioMap = buildPriorityMap(priorities.Relic);
    const gearPrioMap = buildPriorityMap(priorities.Gear);
    const chestPrioMap = buildPriorityMap(priorities.Chest);
    const materialPrioMap = buildPriorityMap(priorities.Material);

    const getPrioMapForCategory = (cat: string) => {
      const c = cat.toLowerCase();
      if (c === "card") return cardPrioMap;
      if (c === "relic") return relicPrioMap;
      if (c === "gear") return gearPrioMap;
      if (c === "chest") return chestPrioMap;
      if (c === "material") return materialPrioMap;
      return null;
    };

    const rows = rowsData || [];

    // Group by compound key: category + canonical_item (B15-F05)
    // Prevents collisions between items sharing the same name across Card, Relic, and Gear
    const groupedMap = new Map<string, {
      itemName: string;
      category: "Card" | "Gear" | "Relic" | "Chest" | "Material";
      biddersMap: Map<string, { qty: number; requestId: string; firstRequested: string; memberId?: string | null }>;
      totalUnits: number;
    }>();

    for (const r of rows) {
      const itemKey = (r.canonical_item || "Unknown Item").trim();
      const rawCat = (r.category || "Gear").trim();
      const rawCatLower = rawCat.toLowerCase();
      const cat: "Card" | "Gear" | "Relic" | "Chest" | "Material" =
        rawCatLower === "card" || rawCatLower === "cards" ? "Card" :
        rawCatLower === "relic" || rawCatLower === "relics" ? "Relic" :
        rawCatLower === "chest" || rawCatLower === "chests" ? "Chest" :
        rawCatLower === "material" || rawCatLower === "materials" ? "Material" :
        "Gear";
      const groupKey = `${cat.toLowerCase()}:::${itemKey.toLowerCase()}`;
      const rawIgn = (r.ign || "Anonymous").trim();
      const lowerIgn = rawIgn.toLowerCase();

      // Fail-closed defense: Exclude bidders who are not active guild members (B17-F07)
      if (activeMembersData && activeMembersData.length > 0) {
        const isActiveMember = canonicalIgnMap.has(lowerIgn) || aliasGroupMap.has(lowerIgn);
        if (!isActiveMember) {
          continue; // Skip inactive or departed bidder
        }
      }

      const ign = canonicalIgnMap.get(lowerIgn) || rawIgn;
      const createdAt = r.created_at || new Date().toISOString();

      if (!groupedMap.has(groupKey)) {
        groupedMap.set(groupKey, {
          itemName: itemKey,
          category: cat,
          biddersMap: new Map<string, { qty: number; requestId: string; firstRequested: string; memberId?: string | null }>(),
          totalUnits: 0
        });
      }

      const itemGroup = groupedMap.get(groupKey)!;
      itemGroup.totalUnits += 1;
      const existing = itemGroup.biddersMap.get(ign);
      if (existing) {
        existing.qty += 1;
        // Preserve earliest firstRequested and its corresponding requestId for strict FIFO seniority
        if (new Date(createdAt).getTime() < new Date(existing.firstRequested).getTime()) {
          existing.firstRequested = createdAt;
          existing.requestId = r.request_id;
        }
      } else {
        itemGroup.biddersMap.set(ign, { qty: 1, requestId: r.request_id, firstRequested: createdAt, memberId: r.member_id || null });
      }
    }

    const items: AuctionQueueItem[] = Array.from(groupedMap.values()).map((g) => {
      const prioMap = getPrioMapForCategory(g.category);
      const bidderEntries = Array.from(g.biddersMap.entries());

      // Silent stealth sorting: Priority members jump ahead by priority rank, then natural FIFO
      bidderEntries.sort(([ignA, infoA], [ignB, infoB]) => {
        const rankA = prioMap?.has(ignA.toLowerCase()) ? prioMap.get(ignA.toLowerCase())! : 999999;
        const rankB = prioMap?.has(ignB.toLowerCase()) ? prioMap.get(ignB.toLowerCase())! : 999999;

        if (rankA !== rankB) {
          return rankA - rankB;
        }
        return new Date(infoA.firstRequested).getTime() - new Date(infoB.firstRequested).getTime();
      });

      return {
        itemName: g.itemName,
        category: g.category,
        totalUnits: g.totalUnits,
        totalBidders: g.biddersMap.size,
        bidders: bidderEntries.map(([ign, info]) => {
          const isPrio = prioMap ? prioMap.has(ign.toLowerCase()) : false;
          const prioRank = isPrio ? prioMap!.get(ign.toLowerCase())! + 1 : undefined;

          const bidderObj: AuctionQueueBidder = {
            ign,
            qty: info.qty,
            memberId: info.memberId || undefined,
            requestId: isOfficer || (sessionUser.ign && ign.toLowerCase() === sessionUser.ign.toLowerCase()) ? info.requestId : undefined
          };

          // STRICT SECURITY: Only reveal priority metadata to authenticated officers!
          if (isOfficer && isPrio) {
            bidderObj.isPriority = true;
            bidderObj.priorityRank = prioRank;
          }

          return bidderObj;
        })
      };
    });

    // Sort items by total units requested descending
    items.sort((a, b) => b.totalUnits - a.totalUnits);

    const totalUnits = items.reduce((sum, item) => sum + item.totalUnits, 0);
    const cardUnits = items.filter((i) => i.category.toLowerCase() === "card").reduce((sum, i) => sum + i.totalUnits, 0);
    const gearUnits = items.filter((i) => i.category.toLowerCase() === "gear").reduce((sum, i) => sum + i.totalUnits, 0);
    const relicUnits = items.filter((i) => i.category.toLowerCase() === "relic").reduce((sum, i) => sum + i.totalUnits, 0);
    const chestUnits = items.filter((i) => i.category.toLowerCase() === "chest").reduce((sum, i) => sum + i.totalUnits, 0);
    const materialUnits = items.filter((i) => i.category.toLowerCase() === "material").reduce((sum, i) => sum + i.totalUnits, 0);

    const recentAwards = (awardedData || []).map((row) => ({
      requestId: isOfficer || (sessionUser.ign && row.ign?.toLowerCase() === sessionUser.ign.toLowerCase()) ? row.request_id : undefined,
      memberId: row.member_id || undefined,
      ign: row.ign,
      category: row.category,
      itemName: row.canonical_item,
      unitLabel: row.unit_label,
      status: row.status,
      timestamp: (row as any).awarded_at || (row as any).updated_at || row.sheet_timestamp || row.created_at
    }));

    const responsePayload: Record<string, any> = {
      success: true,
      totalItems: items.length,
      totalUnits,
      totalBids: totalBidsCount || 0,
      totalAwarded: totalAwardedCount || recentAwards.length,
      categoryBreakdown: {
        cards: cardUnits,
        gears: gearUnits,
        relics: relicUnits,
        chests: chestUnits,
        materials: materialUnits
      },
      items,
      recentAwards,
      syncedAt: new Date().toISOString()
    };

    // STRICT SECURITY: Only include the priority lists if officer
    if (isOfficer) {
      responsePayload.priorities = priorities;
    }

    return NextResponse.json(responsePayload);
  } catch (err: any) {
    console.error("GET /api/auction/queue error:", err);
    return NextResponse.json(
      { success: false, error: "Failed to fetch auction queue", items: [], recentAwards: [] },
      { status: 500 }
    );
  }
}
