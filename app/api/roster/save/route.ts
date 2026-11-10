import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { isOptionalBoolean, isOptionalString, isPlainObject, parseJsonObjectBody } from "@/src/lib/request-validation";
import { logAuditEvent } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import type { RosterRaid } from "@/src/types";

export const dynamic = "force-dynamic";

export async function POST(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json(
        { success: false, error: "Supabase client unconfigured" },
        { status: 500 }
      );
    }

    // Authenticate & Live-Revalidate Officer / Admin session (B01-F02)
    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const sessionUser = validatedSession.user;
    const callerGuildId = (validatedSession.member as any)?.guild_id || (sessionUser as any)?.guildId || null;

    const parsedBody = await parseJsonObjectBody(req);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;
    const {
      eventId,
      eventName,
      eventType: rawEventType,
      startsAt,
      isNewEvent: rawIsNewEvent,
      raids: rawRaids,
      partyNamesMeta: rawPartyNamesMeta,
      warMode: rawWarMode,
      raidLeaders: rawRaidLeaders,
      partyLeaders: rawPartyLeaders,
      targetRaid,
      expectedUpdatedAt,
      expectedRevision
    } = body;

    if (
      !isOptionalString(eventId, { maxLength: 128 }) ||
      !isOptionalString(eventName, { maxLength: 128 }) ||
      !isOptionalString(rawEventType, { maxLength: 64 }) ||
      !isOptionalString(startsAt, { maxLength: 64 }) ||
      !isOptionalBoolean(rawIsNewEvent) ||
      !isOptionalString(rawWarMode, { maxLength: 32 }) ||
      !isOptionalString(targetRaid, { maxLength: 64 }) ||
      !isOptionalString(expectedUpdatedAt, { maxLength: 64 }) ||
      (expectedRevision !== undefined && expectedRevision !== null && (typeof expectedRevision !== "number" || !Number.isInteger(expectedRevision))) ||
      (rawPartyNamesMeta !== undefined && rawPartyNamesMeta !== null && !isPlainObject(rawPartyNamesMeta)) ||
      (rawRaidLeaders !== undefined && rawRaidLeaders !== null && !isPlainObject(rawRaidLeaders)) ||
      (rawPartyLeaders !== undefined && rawPartyLeaders !== null && !isPlainObject(rawPartyLeaders))
    ) {
      return NextResponse.json(
        { success: false, error: "Invalid roster payload fields" },
        { status: 400 }
      );
    }

    if (typeof startsAt === "string" && startsAt.trim()) {
      const parsedStart = new Date(startsAt);
      if (Number.isNaN(parsedStart.getTime())) {
        return NextResponse.json(
          { success: false, error: "Invalid startsAt timestamp" },
          { status: 400 }
        );
      }
    }

    const actor = sessionUser.ign;

    if (
      !Array.isArray(rawRaids) ||
      rawRaids.some((raid) => !isPlainObject(raid) || !Array.isArray((raid as Record<string, unknown>).parties))
    ) {
      return NextResponse.json(
        { success: false, error: "Missing or invalid raids array" },
        { status: 400 }
      );
    }

    const raids = rawRaids as unknown as RosterRaid[];
    const eventType = typeof rawEventType === "string" && rawEventType.trim() ? rawEventType.trim() : "Guild League";
    const isNewEvent = Boolean(rawIsNewEvent);
    const warMode = typeof rawWarMode === "string" && rawWarMode.trim() ? rawWarMode.trim() : "GL";
    const partyNamesMeta = (rawPartyNamesMeta || {}) as Record<string, Record<string, string>>;
    const raidLeaders = (rawRaidLeaders || {}) as Record<string, string>;
    const partyLeaders = (rawPartyLeaders || {}) as Record<string, string>;

    let targetEventId = eventId;

    // 1. Create or update event in public.events
    if (isNewEvent || !targetEventId) {
      const formattedDate = startsAt
        ? new Date(startsAt).toISOString().slice(0, 10)
        : new Date().toISOString().slice(0, 10);

      const insertPayload: Record<string, any> = {
        name: eventName || `Guild League (${formattedDate})`,
        type: eventType,
        starts_at: startsAt || new Date().toISOString(),
        team_size: 60,
        party_count: 12,
        attendance_requirement: 80.0
      };
      if (callerGuildId) {
        insertPayload.guild_id = callerGuildId;
      }

      const { data: newEvent, error: eventErr } = await supabase
        .from("events")
        .insert(insertPayload)
        .select("id, name, type, starts_at, guild_id")
        .single();

      if (eventErr) throw eventErr;
      targetEventId = newEvent.id;
    } else {
      // Verify existing event belongs to authorized guild if callerGuildId is known
      const { data: existingEvent, error: eventFindErr } = await supabase
        .from("events")
        .select("id, guild_id, name, type, starts_at")
        .eq("id", targetEventId)
        .maybeSingle();

      if (eventFindErr) throw eventFindErr;
      if (existingEvent && callerGuildId && existingEvent.guild_id && existingEvent.guild_id !== callerGuildId) {
        return NextResponse.json(
          { success: false, error: "Forbidden: Event belongs to a different guild." },
          { status: 403 }
        );
      }

      if (startsAt || eventName) {
        const updatePayload: Record<string, any> = {};
        if (startsAt) updatePayload.starts_at = startsAt;
        if (eventName) updatePayload.name = eventName;
        await supabase.from("events").update(updatePayload).eq("id", targetEventId);
      }
    }

    // 2. Query existing roster metadata to merge leaders/party names & verify OCC requirements
    const { data: existingRosters, error: rosterFindErr } = await supabase
      .from("rosters")
      .select("id, generated_meta")
      .eq("event_id", targetEventId)
      .limit(1);

    if (rosterFindErr) throw rosterFindErr;

    const hasExistingRoster = Boolean(existingRosters && existingRosters.length > 0);
    const currentMeta = existingRosters?.[0]?.generated_meta || {};
    const currentServerRevision = typeof currentMeta.revision === "number" ? currentMeta.revision : 1;

    // ELIMINATE NULL OCC BYPASS (B15-F03):
    // If an existing roster exists, expectedRevision must be explicitly provided
    if (hasExistingRoster && (expectedRevision === undefined || expectedRevision === null)) {
      return NextResponse.json(
        {
          success: false,
          conflict: true,
          code: "REVISION_REQUIRED",
          error: "Missing required expectedRevision for roster update. Reload latest lineup.",
          serverRevision: currentServerRevision
        },
        { status: 400 }
      );
    }

    let fallbackRaidLeaders: Record<string, string> = {};
    let fallbackPartyLeaders: Record<string, string> = {};
    if (!hasExistingRoster) {
      const { data: latestRoster } = await supabase
        .from("rosters")
        .select("generated_meta")
        .order("created_at", { ascending: false })
        .limit(1);
      if (latestRoster && latestRoster[0]?.generated_meta) {
        fallbackRaidLeaders = latestRoster[0].generated_meta.raid_leaders || {};
        fallbackPartyLeaders = latestRoster[0].generated_meta.party_leaders || {};
      }
    }

    const mergedRaidLeaders = {
      ...fallbackRaidLeaders,
      ...(currentMeta.raid_leaders || {}),
      ...(raidLeaders || {})
    };
    const mergedPartyLeaders = {
      ...fallbackPartyLeaders,
      ...(currentMeta.party_leaders || {}),
      ...(partyLeaders || {})
    };
    const mergedPartyNames = {
      ...(currentMeta.party_names || {}),
      ...(partyNamesMeta || {})
    };

    const metaJson = {
      ...currentMeta,
      party_names: mergedPartyNames,
      war_mode: warMode || currentMeta.war_mode || "GL",
      raid_leaders: mergedRaidLeaders,
      party_leaders: mergedPartyLeaders
    };

    // 3. Prepare replacement slots with authoritative score semantics (B15-F12)
    // Slot combat score: explicit slot.score, or member's (attendanceScore + performanceScore)/2
    const slotInserts: Array<{
      raid_name: string;
      party_number: number;
      slot_number: number;
      required_role: string;
      member_id: string | null;
      assigned_role: string | null;
      locked: boolean;
      score: number | null;
    }> = [];

    const raidsToPersist = targetRaid
      ? raids.filter((r) => r.name === targetRaid)
      : raids;

    for (const raid of raidsToPersist) {
      for (const party of raid.parties) {
        party.slots.forEach((slot, idx) => {
          const rawScore =
            typeof slot.score === "number" && Number.isFinite(slot.score)
              ? slot.score
              : slot.member
              ? Math.round(
                  ((typeof slot.member.attendanceScore === "number" && Number.isFinite(slot.member.attendanceScore)
                    ? slot.member.attendanceScore
                    : 0) +
                    (typeof slot.member.performanceScore === "number" && Number.isFinite(slot.member.performanceScore)
                      ? slot.member.performanceScore
                      : 0)) /
                    2
                )
              : null;

          slotInserts.push({
            raid_name: raid.name,
            party_number: party.number,
            slot_number: idx + 1,
            required_role: slot.role || "DPS",
            member_id: slot.member ? slot.member.id : null,
            assigned_role: slot.member ? slot.member.role : null,
            locked: Boolean(slot.locked),
            score: rawScore
          });
        });
      }
    }

    // 4. ATOMIC MUTATION VIA RPC (B15-F02, B15-F03, B15-F12)
    // Enforces guild boundaries, zero-grace-period OCC, and serialized creation
    if (typeof supabase.rpc !== "function") {
      return NextResponse.json({ success: false, error: "Database RPC unavailable" }, { status: 503 });
    }

    const { data: rpcResult, error: rpcError } = await supabase.rpc("save_roster_lineup_atomic", {
      p_guild_id: callerGuildId,
      p_event_id: targetEventId,
      p_expected_revision: typeof expectedRevision === "number" ? expectedRevision : 0,
      p_target_raid: targetRaid || null,
      p_meta_json: metaJson,
      p_slots: slotInserts,
      p_actor_ign: actor || "Officer"
    });

    if (rpcError) {
      console.error("Save roster lineup RPC error:", rpcError);
      return NextResponse.json(
        { success: false, error: rpcError.message || "Failed to save roster lineup atomically" },
        { status: 500 }
      );
    }

    if (!rpcResult || typeof rpcResult !== "object" || !("success" in rpcResult)) {
      return NextResponse.json({ success: false, error: "Invalid RPC response" }, { status: 500 });
    }

    if (!rpcResult.success) {
      if (rpcResult.conflict) {
        return NextResponse.json(
          {
            success: false,
            conflict: true,
            error:
              rpcResult.error ||
              "The lineup was updated by another officer. Please reload the latest lineup before saving.",
            serverRevision: rpcResult.serverRevision,
            serverUpdatedAt: rpcResult.serverUpdatedAt
          },
          { status: 409 }
        );
      }
      return NextResponse.json(
        { success: false, error: rpcResult.error || "Failed to save roster" },
        { status: 400 }
      );
    }

    // 5. Record audit log
    await logAuditEvent({
      category: "ROSTER",
      action: "ROSTER_SAVED",
      actorIgn: actor || "Officer",
      actorRole: "officer",
      targetName: targetRaid ? `${targetRaid} Lineup` : "Full Guild Roster",
      details: {
        targetRaid: targetRaid || "ALL",
        slotsCount: rpcResult.slotsSaved ?? slotInserts.length,
        eventId: targetEventId,
        rosterId: rpcResult.rosterId,
        revision: rpcResult.revision
      },
      request: req
    });

    return NextResponse.json({
      success: true,
      eventId: targetEventId,
      rosterId: rpcResult.rosterId,
      revision: rpcResult.revision,
      serverRevision: rpcResult.revision,
      slotsSaved: rpcResult.slotsSaved ?? slotInserts.length,
      savedAt: rpcResult.updatedAt,
      updatedAt: rpcResult.updatedAt
    });
  } catch (err: any) {
    const msg = err instanceof Error ? err.message : String(err);
    console.error("Error in /api/roster/save:", err);
    return NextResponse.json(
      { success: false, error: msg },
      { status: 500 }
    );
  }
}
