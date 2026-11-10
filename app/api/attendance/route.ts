import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { escapeIlikePattern, isExactCaseInsensitiveMatch } from "@/src/lib/auth-policy";
import { isNonEmptyString, isOptionalString, parseJsonObjectBody } from "@/src/lib/request-validation";
import { logAuditEvent } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import type { Event, AttendanceRecord, AttendanceStatus } from "@/src/types";

export const dynamic = "force-dynamic";

// Include "Unavailable", "Undecided", and "RSVP" in VALID_STATUSES (B15-F10, B20-F01)
const VALID_STATUSES: AttendanceStatus[] = [
  "Confirmed",
  "Excused",
  "Late",
  "No Show",
  "AFK",
  "Unavailable",
  "Undecided",
  "RSVP"
];

function calculatePenalty(status: AttendanceStatus | null | undefined): number {
  switch (status) {
    case "No Show":
      return 20;
    case "AFK":
      return 15;
    case "Late":
      return 5;
    case "Excused":
    case "Confirmed":
    case "Unavailable":
    case "Undecided":
    default:
      return 0;
  }
}

export async function GET(request: Request) {
  try {
    if (!supabase) {
      return NextResponse.json(
        { success: false, error: "Supabase client unconfigured", events: [], records: [] },
        { status: 500 }
      );
    }

    const { searchParams } = new URL(request.url);
    const requestedEventId = searchParams.get("eventId");

    // 1. Fetch all events sorted by starts_at descending
    const { data: rawEvents, error: eventsError } = await supabase
      .from("events")
      .select("id, name, type, starts_at, team_size, party_count, attendance_requirement")
      .order("starts_at", { ascending: false });

    if (eventsError) throw eventsError;

    const events: Event[] = (rawEvents || []).map((e) => ({
      id: e.id,
      name: e.name,
      type: e.type,
      startsAt: e.starts_at,
      teamSize: e.team_size || 5,
      partyCount: e.party_count || 30,
      attendanceRequirement: Number(e.attendance_requirement || 80)
    }));

    if (events.length === 0) {
      return NextResponse.json({
        success: true,
        events: [],
        activeEventId: "",
        records: [],
        summary: {
          totalTracked: 0,
          avgAttendanceRate: 100,
          confirmed: 0,
          late: 0,
          excused: 0,
          unavailable: 0,
          noShow: 0,
          afk: 0,
          unrecorded: 0
        }
      });
    }

    // Determine target event
    let activeEventId = requestedEventId && events.some((e) => e.id === requestedEventId)
      ? requestedEventId
      : "";

    if (!activeEventId) {
      // Find the most recent event that has attendance records in public.attendance
      const { data: recentAttEvents } = await supabase
        .from("attendance")
        .select("event_id, updated_at")
        .order("updated_at", { ascending: false })
        .limit(1);

      if (recentAttEvents && recentAttEvents.length > 0 && events.some((e) => e.id === recentAttEvents[0].event_id)) {
        activeEventId = recentAttEvents[0].event_id;
      } else {
        activeEventId = events[0].id;
      }
    }

    // 2 & 3. Fetch all active members AND attendance records for activeEventId in parallel
    const [membersRes, attRes] = await Promise.all([
      supabase
        .from("members")
        .select("id, ign, main_class, role, attendance_score, status")
        .eq("status", "Active")
        .order("ign", { ascending: true }),
      supabase
        .from("attendance")
        .select("event_id, member_id, status, penalty, note, updated_at")
        .eq("event_id", activeEventId)
    ]);

    const { data: activeMembers, error: membersError } = membersRes;
    if (membersError) throw membersError;

    const { data: rawAttendance, error: attError } = attRes;
    if (attError) throw attError;

    const attByMemberId = new Map<string, any>();
    for (const r of rawAttendance || []) {
      attByMemberId.set(r.member_id, r);
    }

    // 4. Construct AttendanceRecord list without synthetic Confirmed attendance (B15-F08)
    const records: AttendanceRecord[] = [];
    let confirmedCount = 0;
    let lateCount = 0;
    let excusedCount = 0;
    let unavailableCount = 0;
    let noShowCount = 0;
    let afkCount = 0;
    let undecidedCount = 0;
    let unrecordedCount = 0;

    for (const m of activeMembers || []) {
      const existing = attByMemberId.get(m.id);

      if (existing) {
        const status = existing.status as AttendanceStatus;
        // Preserve numeric 0 penalty without truthy fallback clobbering (B15-F09)
        const penalty =
          typeof existing.penalty === "number" && Number.isFinite(existing.penalty)
            ? existing.penalty
            : calculatePenalty(status);
        const note = existing.note || "";
        const recordedAt = existing.updated_at || new Date().toISOString();

        switch (status) {
          case "Confirmed":
            confirmedCount++;
            break;
          case "Late":
            lateCount++;
            break;
          case "Excused":
            excusedCount++;
            break;
          case "Unavailable":
            unavailableCount++;
            break;
          case "No Show":
            noShowCount++;
            break;
          case "AFK":
            afkCount++;
            break;
          case "Undecided":
            undecidedCount++;
            break;
        }

        records.push({
          memberId: m.id,
          memberIgn: m.ign,
          eventId: activeEventId,
          recordedAt,
          status,
          beforeStatus:
            status === "Excused" || status === "Unavailable" || status === "Undecided"
              ? status
              : "Confirmed",
          duringStatus: status,
          note,
          penalty,
          penaltyCount: status === "AFK" || status === "No Show" ? 1 : 0
        });
      } else {
        // Unrecorded member: report status: null and recordedAt: null (B15-F08)
        unrecordedCount++;
        records.push({
          memberId: m.id,
          memberIgn: m.ign,
          eventId: activeEventId,
          recordedAt: null,
          status: null,
          beforeStatus: null,
          duringStatus: null,
          note: "",
          penalty: 0,
          penaltyCount: 0
        });
      }
    }

    // Calculate guild-wide average attendance score, preserving 0 score (B15-F09)
    const totalScore = (activeMembers || []).reduce((acc, m) => {
      const score =
        typeof m.attendance_score === "number" && Number.isFinite(m.attendance_score)
          ? m.attendance_score
          : 100;
      return acc + score;
    }, 0);

    const avgAttendanceRate =
      activeMembers && activeMembers.length > 0
        ? Math.round((totalScore / activeMembers.length) * 10) / 10
        : 100;

    return NextResponse.json({
      success: true,
      events,
      activeEventId,
      records,
      summary: {
        totalTracked: (activeMembers || []).length,
        avgAttendanceRate,
        confirmed: confirmedCount,
        late: lateCount,
        excused: excusedCount,
        unavailable: unavailableCount,
        noShow: noShowCount,
        afk: afkCount,
        undecided: undecidedCount,
        unrecorded: unrecordedCount
      }
    });
  } catch (error: any) {
    return NextResponse.json(
      { success: false, error: "Failed to fetch attendance data" },
      { status: 500 }
    );
  }
}

export async function POST(request: Request) {
  const originCheck = validateRequestOrigin(request);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Supabase client unconfigured" }, { status: 500 });
    }

    // Authenticate & Live-Revalidate Officer / Admin session (B01-F02)
    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, request);
    }

    const sessionUser = validatedSession.user;
    const parsedBody = await parseJsonObjectBody(request);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;

    const rawCallerGuildId =
      (validatedSession.member as any)?.guild_id ||
      (sessionUser as any)?.guildId ||
      (sessionUser as any)?.guild_id ||
      null;
    const callerGuildId =
      typeof rawCallerGuildId === "string" &&
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(rawCallerGuildId.trim())
        ? rawCallerGuildId.trim()
        : null;

    // ATOMIC ATTENDANCE BATCH SAVE via Migration 13 RPC (B20-F02)
    if (Array.isArray(body.records)) {
      if (!callerGuildId) {
        return NextResponse.json(
          { success: false, error: "Missing or invalid authoritative guild context for attendance batch operation" },
          { status: 403 }
        );
      }
      const rawEventId = body.eventId;
      if (!isNonEmptyString(rawEventId, { maxLength: 128 })) {
        return NextResponse.json({ success: false, error: "Missing or invalid eventId" }, { status: 400 });
      }
      const eventId = rawEventId.trim();
      if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(eventId)) {
        return NextResponse.json({ success: false, error: "Invalid eventId UUID format" }, { status: 400 });
      }

      if (body.records.length > 200) {
        return NextResponse.json(
          { success: false, error: "Batch size exceeds maximum limit of 200 records" },
          { status: 400 }
        );
      }

      // Check for duplicate memberId in payload (fail-closed)
      const seenMemberIds = new Set<string>();
      for (const rec of body.records) {
        if (rec && typeof rec === "object" && typeof rec.memberId === "string") {
          const mid = rec.memberId.trim().toLowerCase();
          if (seenMemberIds.has(mid)) {
            return NextResponse.json(
              { success: false, error: `Duplicate memberId in batch payload: ${rec.memberId}` },
              { status: 400 }
            );
          }
          seenMemberIds.add(mid);
        }
      }

      if (typeof supabase.rpc !== "function") {
        return NextResponse.json({ success: false, error: "Database RPC unavailable" }, { status: 503 });
      }

      const { data: rpcResult, error: rpcError } = await supabase.rpc("save_attendance_batch_atomic", {
        p_guild_id: callerGuildId,
        p_event_id: eventId,
        p_records: body.records,
        p_actor_ign: sessionUser.ign || "Officer"
      });

      if (rpcError) {
        console.error("Batch attendance RPC error:", rpcError);
        const errMessage = rpcError.message || "";
        const status =
          errMessage.includes("CONCURRENCY_CONFLICT") || errMessage.includes("MISSING_OCC_TOKEN")
            ? 409
            : errMessage.includes("FORBIDDEN") || errMessage.includes("GUILD")
            ? 403
            : errMessage.includes("EVENT_NOT_FOUND")
            ? 404
            : errMessage.includes("INVALID") || errMessage.includes("BATCH_SIZE") || errMessage.includes("DUPLICATE")
            ? 400
            : 500;
        return NextResponse.json(
          { success: false, error: rpcError.message || "Failed to batch save attendance atomically" },
          { status }
        );
      }

      if (!rpcResult || !rpcResult.success) {
        const errCode = rpcResult?.code || "";
        const status =
          errCode === "CONCURRENCY_CONFLICT" || errCode === "MISSING_OCC_TOKEN"
            ? 409
            : errCode === "MISSING_GUILD_ID" || errCode === "MEMBER_NOT_IN_GUILD"
            ? 403
            : errCode === "EVENT_NOT_FOUND"
            ? 404
            : 400;
        return NextResponse.json(
          {
            success: false,
            error: rpcResult?.error || "Batch attendance save rejected by database",
            code: errCode
          },
          { status }
        );
      }

      await logAuditEvent({
        category: "ATTENDANCE",
        action: "ATTENDANCE_BATCH_SAVE",
        actorIgn: sessionUser.ign,
        actorRole: sessionUser.role,
        targetName: `Event:${eventId}`,
        details: {
          eventId,
          recordCount: rpcResult.count ?? body.records.length
        },
        request
      });

      return NextResponse.json({
        success: true,
        count: rpcResult.count ?? body.records.length,
        updatedAt: rpcResult.updatedAt,
        updatedRecords: rpcResult.updatedRecords ?? [],
        record: rpcResult
      });
    }

    const { eventId: rawEventId, memberId, memberIgn, duringStatus, beforeStatus, penalty, note } = body;

    if (
      !isNonEmptyString(rawEventId, { maxLength: 128 }) ||
      !isOptionalString(memberId, { maxLength: 64 }) ||
      !isOptionalString(memberIgn, { maxLength: 64 }) ||
      !isOptionalString(duringStatus, { maxLength: 32 }) ||
      !isOptionalString(beforeStatus, { maxLength: 32 }) ||
      !isOptionalString(note, { maxLength: 1000 }) ||
      (penalty !== undefined && penalty !== null && (typeof penalty !== "number" || !Number.isFinite(penalty))) ||
      (!memberId && !memberIgn)
    ) {
      return NextResponse.json({ success: false, error: "Missing eventId or member identifier" }, { status: 400 });
    }
    const eventId = rawEventId.trim();

    // Resolve PostgreSQL UUID for member if client sent legacy ID
    let resolvedMemberId = memberId;
    const isUuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(memberId || "");
    if (!isUuid && memberIgn && typeof memberIgn === "string" && memberIgn.trim()) {
      const cleanMemberIgn = memberIgn.trim();
      let memberLookup = supabase
        .from("members")
        .select("id, ign");
      if (callerGuildId) {
        memberLookup = memberLookup.eq("guild_id", callerGuildId);
      }
      const { data: memberRow, error: memberLookupErr } = await memberLookup
        .ilike("ign", escapeIlikePattern(cleanMemberIgn))
        .limit(2)
        .maybeSingle();
      if (memberLookupErr?.code === "PGRST116") {
        return NextResponse.json(
          { success: false, error: "Ambiguous member IGN match; please specify memberId UUID." },
          { status: 409 }
        );
      }
      if (
        memberRow?.id &&
        (memberRow.ign === undefined || isExactCaseInsensitiveMatch(memberRow.ign, cleanMemberIgn))
      ) {
        resolvedMemberId = memberRow.id;
      }
    }

    if (!resolvedMemberId || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(resolvedMemberId)) {
      return NextResponse.json({ success: false, error: `Invalid member UUID: ${resolvedMemberId}` }, { status: 400 });
    }

    // Tenant Isolation Gate: Event and Member must belong to caller guild if authoritative guild context is present
    if (callerGuildId) {
      const { data: eventRow, error: eventErr } = await supabase
        .from("events")
        .select("id, guild_id")
        .eq("id", eventId)
        .eq("guild_id", callerGuildId)
        .maybeSingle();

      if (eventErr || !eventRow) {
        return NextResponse.json(
          { success: false, error: "Event not found in the authorized guild." },
          { status: 404 }
        );
      }

      const { data: memberGuildCheck, error: memberGuildErr } = await supabase
        .from("members")
        .select("id, guild_id")
        .eq("id", resolvedMemberId)
        .eq("guild_id", callerGuildId)
        .maybeSingle();

      if (memberGuildErr || !memberGuildCheck) {
        return NextResponse.json(
          { success: false, error: "Member does not belong to the authorized guild." },
          { status: 404 }
        );
      }
    }

    // Fetch existing record to support safe partial updates (B15-F10, B15-F11)
    const { data: existing } = await supabase
      .from("attendance")
      .select("status, penalty, note")
      .eq("event_id", eventId)
      .eq("member_id", resolvedMemberId)
      .maybeSingle();

    // Preserve existing status including 'Unavailable' on note-only updates (B15-F10)
    // For new missing rows, note-only update defaults to 'RSVP' (NEVER 'Confirmed'!) (B15-F11)
    const hasStatusInput =
      typeof duringStatus === "string" && VALID_STATUSES.includes(duringStatus as AttendanceStatus);
    const hasBeforeStatusInput =
      beforeStatus === "Excused" || beforeStatus === "Unavailable" || beforeStatus === "Undecided" || beforeStatus === "RSVP";

    let statusToSet: AttendanceStatus = existing?.status && VALID_STATUSES.includes(existing.status)
      ? (existing.status as AttendanceStatus)
      : hasStatusInput || hasBeforeStatusInput
      ? "Confirmed"
      : "RSVP";

    if (hasStatusInput) {
      statusToSet = duringStatus as AttendanceStatus;
    } else if (hasBeforeStatusInput) {
      statusToSet = beforeStatus as AttendanceStatus;
    }

    const resolvedPenalty =
      typeof penalty === "number"
        ? penalty
        : hasStatusInput || hasBeforeStatusInput
        ? calculatePenalty(statusToSet)
        : (typeof existing?.penalty === "number" ? existing.penalty : calculatePenalty(statusToSet));

    const finalNote = note !== undefined ? (note ?? "") : (existing?.note ?? "");
    const nowIso = new Date().toISOString();

    let savedRecord: any = null;

    // 1. Attempt Atomic Attendance Save RPC (Migration 11)
    if (typeof supabase.rpc === "function") {
      try {
        const { data: rpcData, error: rpcErr } = await supabase.rpc("save_attendance_record_atomic", {
          p_event_id: eventId,
          p_member_id: resolvedMemberId,
          p_status: hasStatusInput || hasBeforeStatusInput ? statusToSet : null,
          p_penalty: typeof penalty === "number" ? penalty : null,
          p_note: note !== undefined ? finalNote : null,
          p_actor_ign: sessionUser.ign || "Officer"
        });
        if (!rpcErr && rpcData && rpcData.success) {
          savedRecord = rpcData;
        }
      } catch {
        // Fall back to direct atomic query if RPC is unmigrated
      }
    }

    if (!savedRecord) {
      if (existing) {
        // ATOMIC PARTIAL UPDATE: Only update columns that were explicitly provided (B15-F11)
        const updatePayload: Record<string, any> = {
          updated_at: nowIso
        };

        if (hasStatusInput || hasBeforeStatusInput) {
          updatePayload.status = statusToSet;
          updatePayload.penalty = resolvedPenalty;
        } else if (typeof penalty === "number") {
          updatePayload.penalty = penalty;
        }

        if (note !== undefined) {
          updatePayload.note = finalNote;
        }

        const { data, error } = await supabase
          .from("attendance")
          .update(updatePayload)
          .eq("event_id", eventId)
          .eq("member_id", resolvedMemberId)
          .select()
          .single();

        if (error) throw error;
        if (!data) throw new Error("Zero rows updated for attendance record");
        savedRecord = data;
      } else {
        // Missing-row insertion: safe against duplicate inserts, note-only defaults to RSVP
        const { data, error } = await supabase
          .from("attendance")
          .insert({
            event_id: eventId,
            member_id: resolvedMemberId,
            status: statusToSet,
            penalty: resolvedPenalty,
            note: finalNote,
            updated_at: nowIso
          })
          .select()
          .single();

        if (error) throw error;
        if (!data) throw new Error("Failed to insert new attendance row");
        savedRecord = data;
      }
    }

    await logAuditEvent({
      category: "ATTENDANCE",
      action: "ATTENDANCE_STATUS_UPDATE",
      actorIgn: sessionUser.ign,
      actorRole: sessionUser.role,
      targetName: memberIgn || resolvedMemberId,
      details: {
        eventId,
        newStatus: statusToSet,
        previousStatus: existing?.status || "None",
        penalty: resolvedPenalty,
        note: finalNote
      },
      request
    });

    return NextResponse.json({ success: true, record: savedRecord });
  } catch (error: any) {
    return NextResponse.json(
      { success: false, error: "Failed to update attendance record" },
      { status: 500 }
    );
  }
}
