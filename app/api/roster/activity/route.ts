import { NextResponse } from "next/server";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { isNonEmptyString, isOptionalString, parseJsonObjectBody } from "@/src/lib/request-validation";
import { supabase } from "@/src/lib/supabase";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

export async function GET(req: Request) {
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database not configured" }, { status: 500 });
    }

    // Authenticate caller session & enforce tenant guild boundary
    const validatedSession = await validateServerSession({
      requireAdmin: false,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const sessionUser = validatedSession.user;
    const callerGuildId = (validatedSession.member as any)?.guild_id || (sessionUser as any).guildId;

    if (!callerGuildId) {
      return NextResponse.json(
        { success: false, error: "Caller is not associated with an authorized guild" },
        { status: 403 }
      );
    }

    const { searchParams } = new URL(req.url);
    const since = searchParams.get("since");
    const sinceId = searchParams.get("sinceId");
    const requestedEventId = searchParams.get("eventId");
    const rawLimit = parseInt(searchParams.get("limit") || "50", 10);
    const limit = Number.isFinite(rawLimit) ? Math.min(Math.max(rawLimit, 1), 100) : 50;

    if (requestedEventId) {
      const { data: eventData, error: eventErr } = await supabase
        .from("events")
        .select("id, guild_id")
        .eq("id", requestedEventId)
        .maybeSingle();

      if (eventErr || !eventData || eventData.guild_id !== callerGuildId) {
        return NextResponse.json(
          { success: false, error: "Unauthorized: Event does not belong to caller guild" },
          { status: 403 }
        );
      }
    }

    // B19-F06: Stable ascending chronological cursor pagination with composite tie-breaker (created_at, id) scoped strictly to caller's guild
    let query = supabase
      .from("roster_activity")
      .select("id, actor, action, member_name, party_name, details, created_at")
      .eq("guild_id", callerGuildId)
      .order("created_at", { ascending: true });

    if (typeof (query as any).order === "function") {
      query = query.order("id", { ascending: true });
    }

    // Safe pagination cursor validation to prevent PostgREST syntax injection across tenant boundaries
    const parsedSince = typeof since === "string" && !Number.isNaN(Date.parse(since))
      ? new Date(since).toISOString()
      : null;
    const validSinceId = typeof sinceId === "string" && /^[a-zA-Z0-9_-]{1,64}$/.test(sinceId)
      ? sinceId
      : null;

    if (parsedSince && validSinceId) {
      query = query.or(`created_at.gt.${parsedSince},and(created_at.eq.${parsedSince},id.gt.${validSinceId})`);
    } else if (parsedSince) {
      query = query.gt("created_at", parsedSince);
    }

    query = query.limit(limit);

    const { data, error } = await query;
    if (error) throw error;

    return NextResponse.json({
      success: true,
      activities: data || []
    });
  } catch (err: any) {
    console.error("Error in GET /api/roster/activity:", err);
    return NextResponse.json({ success: false, error: "Failed to process roster activity request" }, { status: 500 });
  }
}

export async function POST(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database not configured" }, { status: 500 });
    }

    // Authenticate & Live-Revalidate Officer / Admin session (B15-F01, B19-F10)
    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const sessionUser = validatedSession.user;
    const callerGuildId = (validatedSession.member as any)?.guild_id || (sessionUser as any).guildId || (sessionUser as any).guild_id;

    const parsedBody = await parseJsonObjectBody(req);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const { actor: rawActor, action, memberName, partyName, details, eventId, revision } = parsedBody.data;

    if (
      !isOptionalString(rawActor, { maxLength: 64 }) ||
      !isNonEmptyString(action, { maxLength: 64 }) ||
      !isNonEmptyString(details, { maxLength: 500 }) ||
      !isOptionalString(memberName, { maxLength: 64 }) ||
      !isOptionalString(partyName, { maxLength: 64 }) ||
      !isOptionalString(eventId, { maxLength: 64 }) ||
      (revision !== undefined && revision !== null && (typeof revision !== "number" || !Number.isInteger(revision) || revision < 0))
    ) {
      return NextResponse.json(
        { success: false, error: "Missing or invalid required fields (action, details, revision)" },
        { status: 400 }
      );
    }

    const normAction = action.trim().toUpperCase();

    // Check 2: eventId is strictly mandatory for completed event-scoped activity (SAVE)
    if (normAction === "SAVE" && (!eventId || !eventId.trim())) {
      return NextResponse.json(
        { success: false, error: "eventId is required for completed SAVE activity" },
        { status: 400 }
      );
    }

    if (eventId) {
      const { data: eventData, error: eventErr } = await supabase
        .from("events")
        .select("id, guild_id")
        .eq("id", eventId)
        .maybeSingle();

      if (eventErr || !eventData || (callerGuildId && eventData.guild_id !== callerGuildId)) {
        return NextResponse.json(
          { success: false, error: "Unauthorized: Event does not belong to caller guild" },
          { status: 403 }
        );
      }
    }

    // Check 2: Client-supplied action = 'SAVE' does not by itself prove a successful roster commit.
    // Verify against authoritative server-committed roster in public.rosters.
    if (normAction === "SAVE" && eventId) {
      const { data: rosterData, error: rosterErr } = await supabase
        .from("rosters")
        .select("id, generated_meta")
        .eq("event_id", eventId)
        .maybeSingle();

      if (rosterErr || !rosterData) {
        return NextResponse.json(
          { success: false, error: "Unauthorized: No committed roster exists for this event" },
          { status: 404 }
        );
      }

      if (revision !== undefined && revision !== null) {
        const committedRevision = (rosterData.generated_meta as any)?.revision;
        if (typeof committedRevision === "number" && revision !== committedRevision) {
          return NextResponse.json(
            { success: false, error: "Conflict: Claimed revision does not match committed roster revision" },
            { status: 409 }
          );
        }
      }
    }

    // B19-F10: Derive actor strictly from authenticated session to prevent actor forgery
    const actor = (sessionUser.ign || sessionUser.username || "Officer").trim();

    // Deduplicate rapid repeated broadcasts from fabricated or bursting client loops
    if (normAction === "SAVE") {
      try {
        const activityQuery = supabase.from("roster_activity") as any;
        if (typeof activityQuery.select === "function") {
          const fiveSecondsAgo = new Date(Date.now() - 5000).toISOString();
          let duplicateCheck = activityQuery
            .select("id, actor, action, member_name, party_name, details, created_at")
            .eq("action", normAction)
            .eq("details", details.trim());

          if (typeof duplicateCheck.gte === "function") {
            duplicateCheck = duplicateCheck.gte("created_at", fiveSecondsAgo);
          }
          if (callerGuildId && typeof duplicateCheck.eq === "function") {
            duplicateCheck = duplicateCheck.eq("guild_id", callerGuildId);
          }
          if (typeof duplicateCheck.limit === "function") {
            duplicateCheck = duplicateCheck.limit(1);
          }

          if (typeof duplicateCheck.maybeSingle === "function") {
            const { data: existingRecent } = await duplicateCheck.maybeSingle();
            if (existingRecent) {
              return NextResponse.json({
                success: true,
                activity: existingRecent,
                deduplicated: true
              });
            }
          }
        }
      } catch {
        // Fall through safely if query builder does not support pre-check
      }
    }

    // Enforce tenant guild boundary strictly derived from session (never client body)
    // Only columns present in public.roster_activity are inserted (id, guild_id, actor, action, member_name, party_name, details, created_at)
    const insertPayload: Record<string, any> = {
      actor,
      action: normAction,
      member_name: typeof memberName === "string" && memberName.trim() ? memberName.trim() : null,
      party_name: typeof partyName === "string" && partyName.trim() ? partyName.trim() : null,
      details: details.trim()
    };

    if (callerGuildId) {
      insertPayload.guild_id = callerGuildId;
    }

    const { data, error } = await supabase
      .from("roster_activity")
      .insert(insertPayload)
      .select("id, actor, action, member_name, party_name, details, created_at")
      .single();

    if (error) throw error;

    return NextResponse.json({
      success: true,
      activity: data
    });
  } catch (err: any) {
    console.error("Error in POST /api/roster/activity:", err);
    return NextResponse.json({ success: false, error: "Failed to process roster activity request" }, { status: 500 });
  }
}
