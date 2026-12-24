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

export interface AuctionQueueViewer {
  memberId: string | null;
  ign: string;
  previousIgns: string[];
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
    let targetMemberId: string | null = null;
    let callerVerifiedMember: {
      id: string;
      ign: string;
      guild_id?: string | null;
      previous_igns?: string[] | null;
    } | null = null;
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
      callerVerifiedMember = verifiedMember;
      targetMemberId = verifiedMember.id;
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
        targetMemberId = typeof matchedMember.id === "string" ? matchedMember.id : null;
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
        let mQ = (memTable as any).select("id, discord_id, ign, previous_igns");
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

    // Build collision-safe two-pass identity & alias maps for all active members:
    // Pass 1 registers every active member's CURRENT ign, id, and discord_id.
    // Pass 2 registers previous_igns ONLY when not currently held as an active ign by another member
    // (prevents vacated-IGN handoffs like Jujubee -> Androstane -> AndrostaneFS from hijacking active owners).
    interface ActiveMemberIdentity {
      id: string | null;
      discordId: string | null;
      ign: string;
      previousIgns: string[];
    }

    const activeCurrentIgnSet = new Set<string>();
    const aliasGroupMap = new Map<string, string[]>();
    const canonicalIgnMap = new Map<string, string>();
    const memberByIdMap = new Map<string, ActiveMemberIdentity>();
    const memberByDiscordIdMap = new Map<string, ActiveMemberIdentity>();
    const memberByCurrentIgnMap = new Map<string, ActiveMemberIdentity>();
    const memberByAliasIgnMap = new Map<string, ActiveMemberIdentity>();

    for (const m of activeMembersData || []) {
      const canonical = typeof m?.ign === "string" && m.ign.trim() ? m.ign.trim() : null;
      if (!canonical) continue;
      const lowerCanonical = canonical.toLowerCase();
      const cleanId = typeof m?.id === "string" && m.id.trim() ? m.id.trim() : null;
      const rawDid = m?.discord_id !== null && m?.discord_id !== undefined ? String(m.discord_id).trim() : "";
      const cleanDid = rawDid && rawDid !== "0" && !rawDid.startsWith("88000") ? rawDid : null;
      const rawPrevs = Array.isArray(m?.previous_igns)
        ? m.previous_igns
            .filter((p: unknown): p is string => typeof p === "string" && Boolean(p.trim()))
            .map((p: string) => p.trim())
        : [];

      const identity: ActiveMemberIdentity = {
        id: cleanId,
        discordId: cleanDid,
        ign: canonical,
        previousIgns: rawPrevs
      };

      activeCurrentIgnSet.add(lowerCanonical);
      canonicalIgnMap.set(lowerCanonical, canonical);
      memberByCurrentIgnMap.set(lowerCanonical, identity);
      if (cleanId) {
        memberByIdMap.set(cleanId, identity);
      }
      if (cleanDid) {
        memberByDiscordIdMap.set(cleanDid, identity);
      }
    }

    for (const identity of memberByCurrentIgnMap.values()) {
      const lowerCanonical = identity.ign.toLowerCase();
      const names: string[] = [lowerCanonical];
      for (const alias of identity.previousIgns) {
        const lowerAlias = alias.toLowerCase();
        if (lowerAlias === lowerCanonical) continue;
        // Never allow a vacated previous_ign to overwrite another active member's current IGN
        if (activeCurrentIgnSet.has(lowerAlias)) continue;
        names.push(lowerAlias);
        if (!canonicalIgnMap.has(lowerAlias)) {
          canonicalIgnMap.set(lowerAlias, identity.ign);
          memberByAliasIgnMap.set(lowerAlias, identity);
        }
      }
      for (const n of names) {
        aliasGroupMap.set(n, names);
      }
    }

    // Resolve authoritative live viewer identity for the authenticated caller
    const rawSessionMember = validatedSession?.member as {
      id?: string | null;
      ign?: string | null;
      discord_id?: string | null;
      previous_igns?: string[] | null;
    } | null | undefined;
    const rawCallerMemberId =
      (callerVerifiedMember?.id && callerVerifiedMember.id.trim()) ||
      (typeof rawSessionMember?.id === "string" && rawSessionMember.id.trim() ? rawSessionMember.id.trim() : null);
    const rawCallerDiscordId =
      typeof sessionUser.discordId === "string" && sessionUser.discordId.trim()
        ? sessionUser.discordId.trim()
        : typeof rawSessionMember?.discord_id === "string" && rawSessionMember.discord_id.trim()
          ? rawSessionMember.discord_id.trim()
          : null;
    const rawCallerIgn =
      (callerVerifiedMember?.ign && callerVerifiedMember.ign.trim()) ||
      (typeof rawSessionMember?.ign === "string" && rawSessionMember.ign.trim()) ||
      (typeof sessionUser.ign === "string" && sessionUser.ign.trim()) ||
      "";

    const activeViewerMatch =
      (rawCallerMemberId && memberByIdMap.get(rawCallerMemberId)) ||
      (rawCallerDiscordId && memberByDiscordIdMap.get(rawCallerDiscordId)) ||
      (rawCallerIgn &&
        (memberByCurrentIgnMap.get(rawCallerIgn.toLowerCase()) ||
          memberByAliasIgnMap.get(rawCallerIgn.toLowerCase()))) ||
      null;

    const viewerMemberId: string | null = activeViewerMatch?.id || rawCallerMemberId || null;
    const viewerIgn: string = activeViewerMatch?.ign || rawCallerIgn;
    const rawViewerPrevIgns: string[] =
      activeViewerMatch?.previousIgns ||
      (Array.isArray(callerVerifiedMember?.previous_igns)
        ? callerVerifiedMember.previous_igns.filter((p): p is string => typeof p === "string" && Boolean(p.trim()))
        : Array.isArray(rawSessionMember?.previous_igns)
          ? rawSessionMember.previous_igns.filter((p): p is string => typeof p === "string" && Boolean(p.trim()))
          : []);
    const viewerPreviousIgns = rawViewerPrevIgns
      .map((p) => p.trim())
      .filter((p) => {
        const low = p.toLowerCase();
        if (!low || low === viewerIgn.toLowerCase()) return false;
        // Exclude vacated aliases currently owned by a different active member
        if (activeCurrentIgnSet.has(low)) return false;
        return true;
      });

    const viewer: AuctionQueueViewer = {
      memberId: viewerMemberId,
      ign: viewerIgn,
      previousIgns: viewerPreviousIgns
    };

    const viewerOwnedLowerIgns = new Set<string>();
    if (viewer.ign) {
      viewerOwnedLowerIgns.add(viewer.ign.toLowerCase());
    }
    for (const prev of viewer.previousIgns) {
      viewerOwnedLowerIgns.add(prev.toLowerCase());
    }
    if (sessionUser.ign && sessionUser.ign.trim()) {
      const sessionLower = sessionUser.ign.trim().toLowerCase();
      if (sessionLower === viewer.ign.toLowerCase() || !activeCurrentIgnSet.has(sessionLower)) {
        viewerOwnedLowerIgns.add(sessionLower);
      }
    }

    const isOwnedByViewer = (recordMemberId?: string | null, recordIgn?: string | null): boolean => {
      const cleanRecMid = typeof recordMemberId === "string" && recordMemberId.trim() ? recordMemberId.trim() : null;
      if (viewer.memberId && cleanRecMid) {
        return cleanRecMid === viewer.memberId;
      }
      if (!recordIgn || !recordIgn.trim()) return false;
      return viewerOwnedLowerIgns.has(recordIgn.trim().toLowerCase());
    };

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
      const rowMemberId = typeof r.member_id === "string" && r.member_id.trim() ? r.member_id.trim() : null;
      const rawRowUid = r.user_id !== null && r.user_id !== undefined ? String(r.user_id).trim() : "";
      const rowDiscordId = rawRowUid && rawRowUid !== "0" && !rawRowUid.startsWith("88000") ? rawRowUid : null;

      let resolvedMember: ActiveMemberIdentity | null = null;
      if (rowMemberId && memberByIdMap.size > 0) {
        resolvedMember = memberByIdMap.get(rowMemberId) || null;
      } else {
        resolvedMember =
          (rowDiscordId && memberByDiscordIdMap.get(rowDiscordId)) ||
          memberByCurrentIgnMap.get(lowerIgn) ||
          memberByAliasIgnMap.get(lowerIgn) ||
          null;
      }

      // Fail-closed defense: Exclude bidders who are not active guild members (B17-F07)
      if (activeMembersData && activeMembersData.length > 0) {
        if (!resolvedMember) {
          continue; // Skip inactive or departed bidder
        }
      }

      const ign = resolvedMember?.ign || canonicalIgnMap.get(lowerIgn) || rawIgn;
      const resolvedMemberId = resolvedMember?.id || rowMemberId || null;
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
        if (!existing.memberId && resolvedMemberId) {
          existing.memberId = resolvedMemberId;
        }
        // Preserve earliest firstRequested and its corresponding requestId for strict FIFO seniority
        if (new Date(createdAt).getTime() < new Date(existing.firstRequested).getTime()) {
          existing.firstRequested = createdAt;
          existing.requestId = r.request_id;
        }
      } else {
        itemGroup.biddersMap.set(ign, {
          qty: 1,
          requestId: r.request_id,
          firstRequested: createdAt,
          memberId: resolvedMemberId
        });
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
            requestId: isOfficer || isOwnedByViewer(info.memberId, ign) ? info.requestId : undefined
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

    const filteredAwardedData = (awardedData || []).filter((row) => {
      if (memberIgnParam && targetMemberId && row.member_id && row.member_id !== targetMemberId) {
        return false;
      }
      return true;
    });

    const recentAwards = filteredAwardedData.map((row) => ({
      requestId: isOfficer || isOwnedByViewer(row.member_id, row.ign) ? row.request_id : undefined,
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
      viewer,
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
