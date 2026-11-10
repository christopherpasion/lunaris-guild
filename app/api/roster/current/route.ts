import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import { supabase } from "@/src/lib/supabase";
import { fetchSupabaseMembers } from "@/src/lib/members";
import { SESSION_COOKIE_NAME, validateServerSession } from "@/src/lib/auth";
import type { Member, RoleName, RosterParty, RosterRaid, RosterSlot } from "@/src/types";

export const dynamic = "force-dynamic";

function getPartyWarnings(slots: RosterSlot[]): string[] {
  const warnings: string[] = [];
  const assigned = slots.map((s) => s.member).filter(Boolean) as Member[];
  const classCounts = new Map<string, number>();

  for (const m of assigned) {
    classCounts.set(m.mainClass, (classCounts.get(m.mainClass) ?? 0) + 1);
  }

  if (!assigned.some((m) => m.role === "Healer")) {
    warnings.push("Missing healer");
  }
  if (!assigned.some((m) => m.role === "All-Rounder")) {
    warnings.push("Missing all-rounder");
  }
  if (!assigned.some((m) => m.role === "Support")) {
    warnings.push("Missing support");
  }

  classCounts.forEach((count, className) => {
    if (count > 1) {
      warnings.push(`Duplicate ${className} x${count}`);
    }
  });

  return warnings;
}

function buildRaidsAndUnassigned(
  slotRows: Array<Record<string, any>>,
  allMembers: Member[],
  isOfficer: boolean,
  sessionUser: { id?: string; ign?: string; discordId?: string }
): { raids: RosterRaid[]; unassigned: Member[] } {
  const memberMap = new Map<string, Member>();
  for (const m of allMembers) {
    memberMap.set(m.id, m);
  }

  const assignedMemberIds = new Set<string>();

  const sanitizeMember = (m: Member): Member => {
    if (isOfficer) return m;
    const isSelf = Boolean(
      (sessionUser.discordId && m.discordId && sessionUser.discordId.trim() === m.discordId.trim()) ||
      (sessionUser.ign && m.ign && sessionUser.ign.trim().toLowerCase() === m.ign.trim().toLowerCase()) ||
      (sessionUser.id && m.id && sessionUser.id.trim() === m.id.trim())
    );
    return {
      ...m,
      notes: "",
      censusResponse: isSelf ? m.censusResponse : "",
      discordId: isSelf ? m.discordId : ""
    };
  };

  const raidsMap = new Map<string, Map<number, RosterSlot[]>>();
  raidsMap.set("Elite Team", new Map<number, RosterSlot[]>());
  raidsMap.set("Sub Team", new Map<number, RosterSlot[]>());

  for (const row of slotRows || []) {
    const rName = row.raid_name || "Elite Team";
    if (!raidsMap.has(rName)) {
      raidsMap.set(rName, new Map<number, RosterSlot[]>());
    }
    const partiesInRaid = raidsMap.get(rName)!;
    const pNum = Number(row.party_number);
    if (!partiesInRaid.has(pNum)) {
      partiesInRaid.set(pNum, []);
    }

    const rawMember = row.member_id ? memberMap.get(row.member_id) : undefined;
    const assignedMember = rawMember && rawMember.status === "Active" ? rawMember : undefined;
    if (assignedMember) {
      assignedMemberIds.add(assignedMember.id);
    }

    const slotScore =
      row.score !== null && row.score !== undefined && !Number.isNaN(Number(row.score))
        ? Number(row.score)
        : assignedMember
        ? Math.round(
            ((typeof assignedMember.attendanceScore === "number" ? assignedMember.attendanceScore : 0) +
              (typeof assignedMember.performanceScore === "number" ? assignedMember.performanceScore : 0)) /
              2
          )
        : undefined;

    const slot: RosterSlot = {
      id: `${rName === "Elite Team" ? "elite" : "sub"}-p${pNum}-s${row.slot_number}`,
      role: (row.required_role || "DPS") as RoleName,
      member: assignedMember ? sanitizeMember(assignedMember) : undefined,
      score: slotScore,
      locked: Boolean(row.locked)
    };

    partiesInRaid.get(pNum)!.push(slot);
  }

  const buildRaidStructure = (raidName: "Elite Team" | "Sub Team", raidId: "elite" | "sub"): RosterRaid => {
    const partiesMap = raidsMap.get(raidName) || new Map<number, RosterSlot[]>();
    const parties: RosterParty[] = [];

    const sortedPartyNums = Array.from(partiesMap.keys()).sort((a, b) => a - b);
    for (const pNum of sortedPartyNums) {
      const slots = partiesMap.get(pNum) || [];
      const filledSlots = slots.filter((s) => s.member);
      const strength =
        filledSlots.length > 0
          ? Math.round(
              filledSlots.reduce((sum, s) => {
                const sScore = typeof s.score === "number" && Number.isFinite(s.score) ? s.score : 0;
                return sum + sScore;
              }, 0) / filledSlots.length
            )
          : 0;

      parties.push({
        id: `${raidId}-party-${pNum}`,
        number: pNum,
        slots,
        warnings: getPartyWarnings(slots),
        strength
      });
    }

    return {
      id: raidId,
      name: raidName,
      parties
    };
  };

  const raids: RosterRaid[] = [
    buildRaidStructure("Elite Team", "elite"),
    buildRaidStructure("Sub Team", "sub")
  ];

  const unassigned = allMembers
    .filter((m) => m.status === "Active" && !assignedMemberIds.has(m.id))
    .map(sanitizeMember);

  return { raids, unassigned };
}

export async function GET(request?: Request) {
  try {
    if (!supabase) {
      return NextResponse.json(
        { success: false, error: "Supabase client unconfigured", raids: [], unassigned: [] },
        { status: 500 }
      );
    }

    // 0. Enforce authenticated session (fail-closed)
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

    if (!validatedSession?.ok || !validatedSession.user) {
      return NextResponse.json(
        { success: false, error: "Authentication required to view guild roster.", raids: [], unassigned: [] },
        { status: 401 }
      );
    }

    const sessionUser = validatedSession.user;
    const isOfficer = sessionUser.role === "admin" || sessionUser.role === "superadmin";

    let requestedEventId: string | null = null;
    if (request) {
      try {
        const { searchParams } = new URL(request.url);
        requestedEventId = searchParams.get("eventId");
      } catch {
        requestedEventId = null;
      }
    }

    // 1. Fetch active roster (explicit event_id filter if provided)
    let rosterQuery = supabase
      .from("rosters")
      .select("id, event_id, name, is_approved, generated_meta, created_at");

    if (requestedEventId) {
      rosterQuery = rosterQuery.eq("event_id", requestedEventId).limit(1);
    } else {
      rosterQuery = rosterQuery.order("created_at", { ascending: false }).limit(1);
    }

    const { data: rosterRows, error: rosterError } = await rosterQuery;

    if (rosterError) throw rosterError;
    if (!rosterRows || rosterRows.length === 0) {
      if (requestedEventId) {
        const { data: eventRows } = await supabase
          .from("events")
          .select("id, name, type, starts_at")
          .eq("id", requestedEventId)
          .limit(1);

        if (eventRows && eventRows.length > 0) {
          const ev = eventRows[0];
          const evNameLower = String(ev.name || "").toLowerCase();
          const evTypeLower = String(ev.type || "").toLowerCase();
          const targetWarMode =
            evTypeLower === "woe" ||
            evTypeLower.includes("emperium") ||
            evNameLower.includes("siege") ||
            evNameLower.includes("woe")
              ? "WOE"
              : "GL";

          let carryForward: {
            raids: RosterRaid[];
            partyNames: Record<string, any>;
            warMode: string;
            raidLeaders: Record<string, any>;
            partyLeaders: Record<string, any>;
          } | null = null;

          try {
            const recentRostersOrder = supabase
              .from("rosters")
              .select("id, event_id, name, is_approved, generated_meta, created_at")
              ?.order?.("created_at", { ascending: false });
            const recentRes = await recentRostersOrder?.limit?.(25);
            const recentList = Array.isArray(recentRes?.data) ? recentRes.data : [];
            const matchingRoster = recentList.find((r: any) => {
              const mode = String((r.generated_meta as any)?.war_mode || "GL").toUpperCase();
              return mode === targetWarMode;
            });

            if (matchingRoster?.id) {
              const [allMembers, fallbackSlotsRes] = await Promise.all([
                fetchSupabaseMembers(),
                supabase
                  .from("roster_slots")
                  .select("id, raid_name, party_number, slot_number, required_role, member_id, assigned_role, locked, score")
                  .eq("roster_id", matchingRoster.id)
                  .order("party_number", { ascending: true })
                  .order("slot_number", { ascending: true })
              ]);
              if (Array.isArray(fallbackSlotsRes?.data) && fallbackSlotsRes.data.length > 0) {
                const built = buildRaidsAndUnassigned(
                  fallbackSlotsRes.data,
                  allMembers || [],
                  isOfficer,
                  sessionUser
                );
                carryForward = {
                  raids: built.raids,
                  partyNames: matchingRoster.generated_meta?.party_names || {},
                  warMode: targetWarMode,
                  raidLeaders: matchingRoster.generated_meta?.raid_leaders || {},
                  partyLeaders: matchingRoster.generated_meta?.party_leaders || {}
                };
              }
            }
          } catch {
            carryForward = null;
          }

          // Event exists without a roster: return valid empty lineup with null roster (new roster contract)
          return NextResponse.json({
            success: true,
            event: {
              id: ev.id,
              name: ev.name,
              type: ev.type,
              startsAt: ev.starts_at
            },
            roster: null,
            raids: [],
            unassigned: [],
            ...(carryForward ? { carryForward } : {})
          });
        }
      }

      return NextResponse.json(
        { success: false, error: "No active roster found in database", raids: [], unassigned: [] },
        { status: 404 }
      );
    }

    const roster = rosterRows[0];
    const rosterId = roster.id;
    const partyNamesMeta = roster.generated_meta?.party_names || {};
    const rosterRevision = typeof roster.generated_meta?.revision === "number" ? roster.generated_meta.revision : 1;

    // 2. Fetch linked event (B15-F13: Strict upcoming / active selection, never silent historical fallback)
    let eventData: { id: string; name: string; type: string; startsAt: string } | null = null;
    const targetEventId = requestedEventId || roster.event_id;

    if (targetEventId) {
      const { data: eventRows } = await supabase
        .from("events")
        .select("id, name, type, starts_at")
        .eq("id", targetEventId)
        .limit(1);
      if (eventRows && eventRows.length > 0) {
        eventData = {
          id: eventRows[0].id,
          name: eventRows[0].name,
          type: eventRows[0].type,
          startsAt: eventRows[0].starts_at
        };
      }
    }

    if (!eventData && !requestedEventId) {
      const targetType = (roster.generated_meta as any)?.war_mode === "WOE" ? "WoE" : "Guild League";
      const nowMs = Date.now();
      const nowIso = new Date(nowMs).toISOString();

      // Rule A: Check for currently active event based on documented event durations (cogs/loa_desk.py)
      // GL Match 1: 35 min, GL Match 2: 45 min, GL default: 45 min, Siege/WoE: 60 min
      const activeWindowMinutes = targetType === "WoE" ? 60 : 45;
      const activeThresholdIso = new Date(nowMs - activeWindowMinutes * 60 * 1000).toISOString();

      const { data: activeEvents } = await supabase
        .from("events")
        .select("id, name, type, starts_at")
        .eq("type", targetType)
        .lte("starts_at", nowIso)
        .gte("starts_at", activeThresholdIso)
        .order("starts_at", { ascending: false })
        .limit(1);

      if (activeEvents && activeEvents.length > 0) {
        eventData = {
          id: activeEvents[0].id,
          name: activeEvents[0].name,
          type: activeEvents[0].type,
          startsAt: activeEvents[0].starts_at
        };
      } else {
        // Rule B: Prefer the earliest genuine future event with starts_at >= now (B15-F13)
        const { data: upcomingEvents } = await supabase
          .from("events")
          .select("id, name, type, starts_at")
          .eq("type", targetType)
          .gte("starts_at", nowIso)
          .order("starts_at", { ascending: true })
          .limit(1);

        if (upcomingEvents && upcomingEvents.length > 0) {
          eventData = {
            id: upcomingEvents[0].id,
            name: upcomingEvents[0].name,
            type: upcomingEvents[0].type,
            startsAt: upcomingEvents[0].starts_at
          };
        }
        // If neither active nor upcoming event exists, eventData remains null (explicit no-event state)
      }
    }

    // 3 & 4. Fetch all active members and roster slots in parallel
    const [allMembers, slotsResult] = await Promise.all([
      fetchSupabaseMembers(),
      supabase
        .from("roster_slots")
        .select("id, raid_name, party_number, slot_number, required_role, member_id, assigned_role, locked, score")
        .eq("roster_id", rosterId)
        .order("party_number", { ascending: true })
        .order("slot_number", { ascending: true })
    ]);

    const { data: slotRows, error: slotError } = slotsResult;

    if (slotError) throw slotError;

    const { raids, unassigned } = buildRaidsAndUnassigned(
      slotRows || [],
      allMembers || [],
      isOfficer,
      sessionUser
    );

    const cacheHeaders: Record<string, string> = isOfficer
      ? { "Cache-Control": "private, no-store, no-cache, must-revalidate" }
      : { "Cache-Control": "public, s-maxage=60, stale-while-revalidate=300" };

    return NextResponse.json(
      {
        success: true,
        event: eventData,
        roster: {
          id: roster.id,
          name: roster.name,
          isApproved: roster.is_approved,
          partyNames: partyNamesMeta,
          warMode: (roster.generated_meta as any)?.war_mode ?? "GL",
          raidLeaders: (roster.generated_meta as any)?.raid_leaders ?? {},
          partyLeaders: (roster.generated_meta as any)?.party_leaders ?? {},
          revision: rosterRevision,
          updatedAt: (roster.generated_meta as any)?.updated_at
        },
        raids,
        unassigned,
        syncedAt: new Date().toISOString()
      },
      { headers: cacheHeaders }
    );
  } catch (err: any) {
    const msg = err instanceof Error ? err.message : String(err);
    console.error("Error in /api/roster/current:", err);
    return NextResponse.json(
      { success: false, error: msg, raids: [], unassigned: [] },
      { status: 500 }
    );
  }
}
