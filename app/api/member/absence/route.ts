import { NextResponse } from "next/server";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { resolveAuthenticatedMemberRecord } from "@/src/lib/auth-policy";
import { isNonEmptyString, isOptionalString, isStringArray, parseJsonObjectBody } from "@/src/lib/request-validation";
import { buildRateLimitFailureResponse, enforceAuthRateLimit, resolveRateLimitClientSource } from "@/src/lib/rate-limit";
import { supabase } from "@/src/lib/supabase";
import { logAuditEvent } from "@/src/lib/audit";
import { postDiscordChannelMessage } from "@/src/lib/discord-rest";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

const DISCORD_BOT_TOKEN = process.env.DISCORD_BOT_TOKEN || "";
const LOA_CHANNEL_ID = process.env.LOA_CHANNEL_ID || "1556059862306259025";

export async function GET(request: Request) {
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured.", loas: [] }, { status: 500 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: false,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, request);
    }

    let memberId = (validatedSession.member as any)?.id as string | undefined;
    if (!memberId) {
      const memberLookup = await resolveAuthenticatedMemberRecord<{ id: string }>({
        supabaseClient: supabase,
        selectColumns: "id",
        sessionUser: validatedSession.user
      });
      memberId = memberLookup.member?.id;
    }

    if (!memberId) {
      return NextResponse.json({ success: true, loas: [] });
    }

    const { data: activeLoas, error } = await supabase
      .from("attendance_loas")
      .select("id, target_date, status, reason, event_name, updated_at")
      .eq("member_id", memberId)
      .eq("is_active", true)
      .order("target_date", { ascending: true });

    if (error) {
      console.warn("[GET /api/member/absence] Failed to query attendance_loas:", error.message);
      return NextResponse.json({ success: true, loas: [] });
    }

    return NextResponse.json({
      success: true,
      loas: Array.isArray(activeLoas) ? activeLoas : []
    });
  } catch (err: any) {
    console.error("[GET /api/member/absence] Error:", err);
    return NextResponse.json({ success: false, error: "Failed to load attendance status.", loas: [] }, { status: 500 });
  }
}

export async function POST(request: Request) {
  const originCheck = validateRequestOrigin(request);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured." }, { status: 500 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: false,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, request);
    }

    const user = validatedSession.user;
    if (!user.ign) {
      return NextResponse.json({ success: false, error: "Invalid session." }, { status: 401 });
    }

    if (typeof (supabase as { rpc?: unknown }).rpc === "function" || process.env.NODE_ENV !== "test") {
      const clientSource = resolveRateLimitClientSource(request);
      const rateLimit = await enforceAuthRateLimit(supabase, [
        {
          scope: "member_absence_user",
          discriminator: `user:${user.id || user.discordId || user.ign}`,
          maxAttempts: 20,
          windowSeconds: 600,
          blockSeconds: 600
        },
        {
          scope: "member_absence_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 40,
          windowSeconds: 600,
          blockSeconds: 600
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(
          rateLimit,
          "Too many absence updates. Please wait a few minutes before trying again."
        );
      }
    }

    const parsedBody = await parseJsonObjectBody(request);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;
    const { dates, status, reason, eventName } = body;

    if (
      !isNonEmptyString(status, { maxLength: 32 }) ||
      !isStringArray(dates, { minItems: 1, maxItems: 31, maxItemLength: 16 }) ||
      !isOptionalString(reason, { maxLength: 500 }) ||
      !isOptionalString(eventName, { maxLength: 128 })
    ) {
      return NextResponse.json(
        { success: false, error: "Target date(s) and availability status are required." },
        { status: 400 }
      );
    }

    const normalizedDates: string[] = [];
    for (const rawDate of dates) {
      const trimmedDate = rawDate.trim();
      if (!/^\d{4}-\d{2}-\d{2}$/.test(trimmedDate)) {
        return NextResponse.json(
          { success: false, error: "Invalid date format. Expected YYYY-MM-DD." },
          { status: 400 }
        );
      }
      const parsedStart = new Date(`${trimmedDate}T00:00:00+08:00`);
      const parsedEnd = new Date(`${trimmedDate}T23:59:59.999+08:00`);
      if (Number.isNaN(parsedStart.getTime()) || Number.isNaN(parsedEnd.getTime())) {
        return NextResponse.json(
          { success: false, error: "Invalid calendar date supplied." },
          { status: 400 }
        );
      }
      normalizedDates.push(trimmedDate);
    }

    const cleanReason = (typeof reason === "string" && reason.trim() ? reason : "Filed via Web Member Portal").trim();
    const cleanStatus = status.trim().toUpperCase();

    // 1. Look up member in Supabase prioritizing immutable discordId (B01-F05)
    const memberLookup = await resolveAuthenticatedMemberRecord<{
      id: string;
      ign: string;
      guild_id?: string | null;
      discord_id?: string | null;
    }>({
      supabaseClient: supabase,
      selectColumns: "id, guild_id, ign, discord_id",
      sessionUser: user
    });

    if (memberLookup.conflict || memberLookup.ambiguous) {
      return NextResponse.json(
        { success: false, error: "Access Denied: Member profile is bound to a conflicting identity." },
        { status: 403 }
      );
    }

    const member = memberLookup.member;
    if (!member) {
      return NextResponse.json({ success: false, error: "Member not found on roster." }, { status: 404 });
    }

    const targetGuildId =
      member.guild_id || (validatedSession.member as any)?.guild_id || "00000000-0000-0000-0000-000000000001";

    // 2. Map status to Supabase enum attendance_status
    let dbStatus: "Excused" | "Unavailable" | "Late" | "Confirmed" = "Excused";
    let statusLabel = "⚠️ Excused (Absent)";
    let embedColor = 0xf59e0b; // Amber

    if (cleanStatus === "UNDECIDED" || cleanStatus === "50/50") {
      dbStatus = "Unavailable";
      statusLabel = "🤔 50/50 Undecided";
      embedColor = 0x8b5cf6; // Purple
    } else if (cleanStatus === "LATE" || cleanStatus === "HABOL") {
      dbStatus = "Late";
      statusLabel = "⏰ Late / Habol";
      embedColor = 0x3b82f6; // Blue
    } else if (cleanStatus === "CANCEL" || cleanStatus === "PRESENT") {
      dbStatus = "Confirmed";
      statusLabel = "✅ Present (Leave Cancelled)";
      embedColor = 0x10b981; // Green
    } else if (cleanStatus === "INCOMPLETE") {
      dbStatus = "Excused";
      statusLabel = "⏳ Incomplete / Early Out";
      embedColor = 0xf97316; // Orange
    }

    // 3. For each target date, persist future absence in public.attendance_loas (B14-F03)
    // and synchronize active attendance if matching events currently exist
    const nowIso = new Date().toISOString();
    const isCancellation = cleanStatus === "CANCEL" || cleanStatus === "PRESENT";
    const reconciliationNeededEvents: string[] = [];

    for (const dStr of normalizedDates) {
      let createdLoaId: string | null = null;
      let activeLoaIds = new Set<string>();
      const activeLoaMap = new Map<string, any>();

      // 3a. Persist into public.attendance_loas so absence is never dropped when no event exists yet
      if (isCancellation) {
        // Query active LOAs for this member and date to verify authoritative provenance before deactivating
        const loaQuery = supabase.from("attendance_loas");
        if (typeof loaQuery.select === "function") {
          const { data: activeLoas } = await loaQuery
            .select("id, status, reason, event_name, target_date")
            .eq("member_id", member.id)
            .eq("target_date", dStr)
            .eq("is_active", true);

          (activeLoas || []).forEach((l: any) => {
            if (l.id) activeLoaMap.set(l.id, l);
          });
          activeLoaIds = new Set(Array.from(activeLoaMap.keys()));
        }

        if (typeof loaQuery.update === "function") {
          await loaQuery
            .update({ is_active: false, updated_at: nowIso })
            .eq("member_id", member.id)
            .eq("target_date", dStr);
        }
      } else {
        const loaUpsertQuery = supabase.from("attendance_loas").upsert(
          {
            guild_id: targetGuildId,
            member_id: member.id,
            target_date: dStr,
            status: dbStatus,
            reason: cleanReason,
            event_name: eventName || "ALL",
            is_active: true,
            updated_at: nowIso
          },
          { onConflict: "guild_id,member_id,target_date,event_name" }
        );

        if (typeof (loaUpsertQuery as any)?.select === "function") {
          const { data: upsertedLoa } = await (loaUpsertQuery as any).select("id").maybeSingle();
          createdLoaId = upsertedLoa?.id || null;
        } else {
          await loaUpsertQuery;
        }
      }

      // 3b. If matching scheduled events already exist, synchronize public.attendance
      // Defensive 25-hour envelope spanning start-of-day UTC+8 to end-of-day UTC+7
      const startOfDayUtc = new Date(`${dStr}T00:00:00+08:00`).toISOString();
      const endOfDayUtc = new Date(`${dStr}T23:59:59.999+07:00`).toISOString();

      const { data: matchingEvents } = await supabase
        .from("events")
        .select("id, name, starts_at")
        .gte("starts_at", startOfDayUtc)
        .lte("starts_at", endOfDayUtc);

      if (matchingEvents && matchingEvents.length > 0) {
        const isAllScope = !eventName || eventName === "ALL" || eventName === "Guild League / Siege / WoE";
        const eventsToUpdate = isAllScope
          ? matchingEvents
          : matchingEvents.filter((ev) => {
              const target = eventName.toLowerCase();
              const curr = (ev.name || "").toLowerCase();
              return curr.includes(target) || target.includes(curr);
            });

        if (isCancellation) {
          // Authoritative provenance check (Defect 2 Remediation & Step 1.12D Preflight):
          // Only revert or delete the staged absence if it was strictly created by this LOA (loa_id match)
          // AND has remained strictly untouched (status, note, penalty unchanged; updated_by null).
          // Never delete an attendance record that lacks an explicit LOA link, was independently confirmed,
          // manually edited by an officer (updated_by is set), or audited by VC attendance / Discord bot.
          for (const ev of eventsToUpdate) {
            const { data: currentAtt } = await supabase
              .from("attendance")
              .select("id, status, note, penalty, updated_by, loa_id, updated_at")
              .eq("event_id", ev.id)
              .eq("member_id", member.id)
              .maybeSingle();

            if (!currentAtt) continue;

            const hasAuthoritativeLink = Boolean(
              currentAtt.loa_id && activeLoaIds.has(currentAtt.loa_id)
            );
            const matchingLoa = hasAuthoritativeLink ? activeLoaMap.get(currentAtt.loa_id) : null;
            const wasOfficerModified =
              currentAtt.updated_by !== null && currentAtt.updated_by !== undefined;

            // Row is NOT untouched merely because updated_by is null.
            // If an officer or Discord bot modified status, note, or penalty without setting updated_by,
            // the values will diverge from the originating LOA.
            const contentMatchesLoa =
              matchingLoa &&
              currentAtt.status === matchingLoa.status &&
              (currentAtt.note || "").trim() === (matchingLoa.reason || "").trim() &&
              (typeof currentAtt.penalty !== "number" || currentAtt.penalty === 0);

            if (hasAuthoritativeLink && contentMatchesLoa && !wasOfficerModified && currentAtt.status !== "Confirmed") {
              // Authoritative provenance confirmed & untouched since LOA creation:
              // Concurrency-safe conditional delete
              const deleteQuery = supabase
                .from("attendance")
                .delete()
                .eq("id", currentAtt.id)
                .eq("loa_id", currentAtt.loa_id)
                .is("updated_by", null);

              const { error: delErr } = typeof (deleteQuery as any)?.select === "function"
                ? await (deleteQuery as any).select()
                : await deleteQuery;

              if (delErr) {
                console.error("Attendance cancellation delete error:", delErr);
                throw new Error("Failed to clear attendance record during LOA cancellation.");
              }
            } else {
              // NO authoritative provenance link, OR row was independently modified / confirmed:
              // DO NOT delete the attendance row! Preserve untouched (no note modification, no auto-convert).
              reconciliationNeededEvents.push(ev.name || ev.id);

              await logAuditEvent({
                category: "ATTENDANCE",
                action: "LOA_CANCELLATION_RECONCILIATION_REQUIRED",
                actorIgn: member.ign || user.ign,
                actorRole: "member",
                targetName: ev.name || ev.id,
                details: {
                  eventId: ev.id,
                  memberId: member.id,
                  attendanceId: currentAtt.id,
                  currentStatus: currentAtt.status,
                  reason: wasOfficerModified
                    ? "Attendance was independently modified by an officer; preserved untouched."
                    : currentAtt.status === "Confirmed"
                    ? "Attendance is Confirmed; preserved untouched."
                    : "Attendance record lacks explicit LOA ID provenance link; preserved untouched for officer review."
                },
                request
              });
            }
          }
        } else {
          for (const ev of eventsToUpdate) {
            const attUpsertPayload: Record<string, any> = {
              event_id: ev.id,
              member_id: member.id,
              status: dbStatus,
              note: cleanReason,
              updated_at: nowIso
            };
            if (createdLoaId) {
              attUpsertPayload.loa_id = createdLoaId;
            }

            await supabase.from("attendance").upsert(
              attUpsertPayload,
              { onConflict: "event_id,member_id" }
            );
          }
        }
      }
    }

    // 4. Post to Discord #leave-of-absence desk
    if (DISCORD_BOT_TOKEN && LOA_CHANNEL_ID) {
      try {
        const userMention = user.discordId ? `<@${user.discordId}>` : `**${member.ign || user.ign}**`;
        const datesFormatted = dates.join(", ");
        await postDiscordChannelMessage(
          LOA_CHANNEL_ID,
          {
            allowed_mentions: { parse: [] },
            embeds: [
              {
                title: "📋 Leave of Absence Filed (Web Portal)",
                description:
                  `**Member:** ${userMention} (\`${member.ign || user.ign}\`)\n` +
                  `**Target Date(s):** \`${datesFormatted}\`\n` +
                  `**Event:** **${eventName || "Guild League / Siege / WoE"}**\n` +
                  `**Status:** ${statusLabel}\n` +
                  `**Reason:** *${cleanReason}*`,
                color: embedColor,
                footer: {
                  text: "LUNARIS • Leave and attendance"
                },
                timestamp: nowIso
              }
            ]
          },
          { botToken: DISCORD_BOT_TOKEN }
        ).catch((e) => console.warn("Discord LOA post warning:", e));
      } catch (e) {
        console.warn("Discord LOA fetch exception:", e);
      }
    }

    const userMessage = isCancellation
      ? reconciliationNeededEvents.length > 0
        ? `Leave of absence cancelled. Attendance for ${reconciliationNeededEvents.length} event(s) was preserved and flagged for officer review because it was not directly linked to this LOA request.`
        : "Leave of absence cancelled successfully."
      : `Leave of absence successfully recorded as ${statusLabel}.`;

    return NextResponse.json({
      success: true,
      message: userMessage,
      dates,
      status: cleanStatus,
      reconciliationRequired: reconciliationNeededEvents.length > 0
    });
  } catch (err: any) {
    console.error("Member absence endpoint error:", err);
    return NextResponse.json(
      { success: false, error: err?.message || "Failed to process absence request." },
      { status: 500 }
    );
  }
}
