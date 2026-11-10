import { NextRequest, NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import {
  applySessionValidationCookies,
  buildSessionFailureResponse,
  validateServerSession
} from "@/src/lib/auth";
import {
  CalamityCoRunner,
  CALAMITY_RUNNER_ROLE_ID,
  canUserCompleteCalamityRun
} from "@/src/lib/calamity-zone";
import { logAuditEvent } from "@/src/lib/audit";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

export async function POST(request: NextRequest) {
  try {
    const originCheck = validateRequestOrigin(request);
    if (!originCheck.ok) {
      return originCheck.response!;
    }

    const session = await validateServerSession({
      includeDiscordRoles: true,
      revalidateDiscord: true
    });
    if (!session.ok || !session.user) {
      return buildSessionFailureResponse(session, request);
    }

    if (!supabase) {
      return NextResponse.json(
        { success: false, error: "Database service unavailable" },
        { status: 503 }
      );
    }

    const user = session.user;

    if (typeof (supabase as { rpc?: unknown }).rpc === "function" || process.env.NODE_ENV !== "test") {
      const clientSource = resolveRateLimitClientSource(request);
      const rateLimit = await enforceAuthRateLimit(supabase, [
        {
          scope: "cz_complete_post_user",
          discriminator: `user:${user.id || user.discordId || user.ign || "anon"}`,
          maxAttempts: 30,
          windowSeconds: 600,
          blockSeconds: 600
        },
        {
          scope: "cz_complete_post_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 60,
          windowSeconds: 600,
          blockSeconds: 600
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(
          rateLimit,
          "Too many Calamity Zone completion attempts. Please wait before retrying."
        );
      }
    }

    const isAuthorizedRunner = canUserCompleteCalamityRun(user.role, session.discordRoles);
    if (!isAuthorizedRunner) {
      return applySessionValidationCookies(
        NextResponse.json(
          {
            success: false,
            error: "Access Denied: Only Calamity Zone Runners or Administrators can mark runs as Done."
          },
          { status: 403 }
        ),
        session,
        request
      );
    }

    let body: Record<string, any>;
    try {
      body = await request.json();
    } catch {
      return applySessionValidationCookies(
        NextResponse.json({ success: false, error: "Invalid JSON request body" }, { status: 400 }),
        session,
        request
      );
    }

    const rawIds: string[] = [];
    if (typeof body.queueId === "string" && body.queueId.trim()) {
      rawIds.push(body.queueId.trim());
    }
    if (Array.isArray(body.queueIds)) {
      for (const item of body.queueIds) {
        if (typeof item === "string" && item.trim() && !rawIds.includes(item.trim())) {
          rawIds.push(item.trim());
        }
      }
    }

    if (rawIds.length === 0 || rawIds.length > 25) {
      return applySessionValidationCookies(
        NextResponse.json(
          { success: false, error: "Please select between 1 and 25 queue entries." },
          { status: 400 }
        ),
        session,
        request
      );
    }

    const action = body.action === "start_run" ? "start_run" : "complete";
    const nowIso = new Date().toISOString();
    const allowedSourceStatuses = action === "start_run" ? ["Queued"] : ["Queued", "In Run"];

    // Fetch target queue rows first so we know who is being carried (anti-self-carry guard)
    const { data: targetQueueRows } = await supabase
      .from("calamity_zone_queue")
      .select("id, ign, discord_id")
      .in("id", rawIds)
      .in("status", allowedSourceStatuses);

    const carriedIgnSet = new Set<string>(
      (targetQueueRows || [])
        .map((r) => String(r.ign || "").trim().toLowerCase())
        .filter(Boolean)
    );
    const carriedDidSet = new Set<string>(
      (targetQueueRows || [])
        .map((r) => String(r.discord_id || "").trim())
        .filter(Boolean)
    );

    const rawCoRunners: Array<string | { ign?: unknown; discordId?: unknown }> = Array.isArray(
      body.coRunners
    )
      ? body.coRunners
      : [];

    const validatedCoRunners: CalamityCoRunner[] = [];
    if (rawCoRunners.length > 0) {
      const { data: rosterRows } = await supabase
        .from("members")
        .select("ign, discord_id, main_class")
        .eq("status", "Active");

      const rosterByIgn = new Map<string, CalamityCoRunner>();
      const rosterByDid = new Map<string, CalamityCoRunner>();
      for (const mRow of rosterRows || []) {
        const mIgn = String(mRow.ign || "").trim();
        if (!mIgn) continue;
        const mDid = String(mRow.discord_id || "").trim();
        const mClass = String(mRow.main_class || "Adventurer").trim() || "Adventurer";
        const entry: CalamityCoRunner = {
          ign: mIgn,
          discordId: mDid,
          mainClass: mClass
        };
        rosterByIgn.set(mIgn.toLowerCase(), entry);
        if (mDid) rosterByDid.set(mDid, entry);
      }

      const callerIgnLower = String(user.ign || "").trim().toLowerCase();
      const callerDid = String(user.discordId || "").trim();
      const seenCoKeys = new Set<string>();

      for (const item of rawCoRunners.slice(0, 8)) {
        if (validatedCoRunners.length >= 4) break;
        const candidateIgn =
          typeof item === "string"
            ? item.trim()
            : typeof item?.ign === "string"
              ? item.ign.trim()
              : "";
        const candidateDid =
          typeof item === "object" && item && typeof item.discordId === "string"
            ? item.discordId.trim()
            : "";

        const matched =
          (candidateDid ? rosterByDid.get(candidateDid) : undefined) ||
          (candidateIgn ? rosterByIgn.get(candidateIgn.toLowerCase()) : undefined);

        if (!matched) continue;

        // Exclude Lead Runner (caller) and Carried Member(s)
        if (
          (callerDid && matched.discordId === callerDid) ||
          (callerIgnLower && matched.ign.toLowerCase() === callerIgnLower)
        ) {
          continue;
        }
        if (
          (matched.discordId && carriedDidSet.has(matched.discordId)) ||
          carriedIgnSet.has(matched.ign.toLowerCase())
        ) {
          continue;
        }

        const dedupeKey = matched.discordId
          ? `did:${matched.discordId}`
          : `ign:${matched.ign.toLowerCase()}`;
        if (seenCoKeys.has(dedupeKey)) continue;
        seenCoKeys.add(dedupeKey);

        validatedCoRunners.push(matched);
      }
    }

    const serializedNotes =
      validatedCoRunners.length > 0
        ? JSON.stringify({ coRunners: validatedCoRunners })
        : "";

    const updateFields: Record<string, any> =
      action === "start_run"
        ? {
            status: "In Run",
            runner_ign: user.ign,
            runner_discord_id: user.discordId,
            notes: serializedNotes,
            bot_notified_status: "In Run",
            updated_at: nowIso
          }
        : {
            status: "Completed",
            runner_ign: user.ign,
            runner_discord_id: user.discordId,
            notes: serializedNotes,
            completed_at: nowIso,
            bot_notified_status: "Completed",
            updated_at: nowIso
          };

    const { data: updatedRows, error: updErr } = await supabase
      .from("calamity_zone_queue")
      .update(updateFields)
      .in("id", rawIds)
      .in("status", allowedSourceStatuses)
      .select("*");

    if (updErr) {
      throw updErr;
    }

    const rows = Array.isArray(updatedRows) ? updatedRows : [];
    if (rows.length === 0) {
      return applySessionValidationCookies(
        NextResponse.json(
          {
            success: false,
            error: "Selected queue entry was already completed or cancelled by another runner."
          },
          { status: 409 }
        ),
        session,
        request
      );
    }

    const uniqueIgns = Array.from(new Set(rows.map((r) => String(r.ign || "")).filter(Boolean)));

    await logAuditEvent({
      category: "ADMIN",
      action: action === "start_run" ? "CZ_RUN_STARTED" : "CZ_RUN_COMPLETED",
      actorIgn: user.ign,
      actorRole: user.role,
      targetName: uniqueIgns.join(", "),
      details: {
        queueIds: rows.map((r) => r.id),
        igns: uniqueIgns,
        runnerIgn: user.ign,
        runnerDiscordId: user.discordId,
        coRunners: validatedCoRunners,
        action
      },
      request
    });

    const coRunnerSummary =
      validatedCoRunners.length > 0
        ? ` (with ${validatedCoRunners.map((c) => c.ign).join(", ")})`
        : "";

    return applySessionValidationCookies(
      NextResponse.json({
        success: true,
        action,
        updatedCount: rows.length,
        updatedIds: rows.map((r) => r.id),
        igns: uniqueIgns,
        coRunners: validatedCoRunners,
        message:
          action === "start_run"
            ? `Marked ${uniqueIgns.join(", ")} as In Run.`
            : `Completed Calamity Zone run for ${uniqueIgns.join(", ")}${coRunnerSummary}.`
      }),
      session,
      request
    );
  } catch (err: any) {
    console.error("POST /api/cz/complete error:", err);
    return NextResponse.json(
      { success: false, error: "Failed to update Calamity Zone run status" },
      { status: 500 }
    );
  }
}
