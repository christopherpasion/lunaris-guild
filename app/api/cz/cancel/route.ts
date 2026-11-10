import { NextRequest, NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import {
  applySessionValidationCookies,
  buildSessionFailureResponse,
  validateServerSession
} from "@/src/lib/auth";
import { canUserCompleteCalamityRun } from "@/src/lib/calamity-zone";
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

    const session = await validateServerSession({ includeDiscordRoles: true });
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
          scope: "cz_cancel_post_user",
          discriminator: `user:${user.id || user.discordId || user.ign || "anon"}`,
          maxAttempts: 20,
          windowSeconds: 600,
          blockSeconds: 600
        },
        {
          scope: "cz_cancel_post_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 40,
          windowSeconds: 600,
          blockSeconds: 600
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(
          rateLimit,
          "Too many Calamity Zone cancellation requests. Please wait before retrying."
        );
      }
    }

    const isRunnerOrAdmin = canUserCompleteCalamityRun(user.role, session.discordRoles);

    let body: Record<string, any> = {};
    try {
      body = await request.json();
    } catch {
      body = {};
    }

    const queueIds: string[] = Array.isArray(body.queueIds)
      ? Array.from(
          new Set(body.queueIds.map((v: any) => String(v || "").trim()).filter(Boolean))
        )
      : [];
    const queueId = typeof body.queueId === "string" ? body.queueId.trim() : "";

    if (queueIds.length > 25) {
      return applySessionValidationCookies(
        NextResponse.json(
          { success: false, error: "Please select between 1 and 25 queue entries." },
          { status: 400 }
        ),
        session,
        request
      );
    }

    if (queueIds.length > 0) {
      const { data: targetRows, error: fetchErr } = await supabase
        .from("calamity_zone_queue")
        .select("*")
        .in("id", queueIds)
        .in("status", ["Queued", "In Run"]);

      if (fetchErr) {
        throw fetchErr;
      }

      if (!targetRows || targetRows.length === 0) {
        return applySessionValidationCookies(
          NextResponse.json(
            { success: false, error: "Active queue entry not found or already resolved." },
            { status: 404 }
          ),
          session,
          request
        );
      }

      for (const r of targetRows) {
        const isOwner =
          (user.discordId && String(r.discord_id || "").trim() === user.discordId) ||
          (user.ign &&
            String(r.ign || "")
              .trim()
              .toLowerCase() === user.ign.trim().toLowerCase());
        if (!isOwner && !isRunnerOrAdmin) {
          return applySessionValidationCookies(
            NextResponse.json(
              {
                success: false,
                error: "Access Denied: You can only cancel your own Calamity Zone queue entry."
              },
              { status: 403 }
            ),
            session,
            request
          );
        }
      }

      const nowIso = new Date().toISOString();
      const idsToCancel = targetRows.map((r: any) => String(r.id));
      const { error: updErr } = await supabase
        .from("calamity_zone_queue")
        .update({
          status: "Cancelled",
          bot_notified_status: "Pending",
          updated_at: nowIso
        })
        .in("id", idsToCancel)
        .in("status", ["Queued", "In Run"]);

      if (updErr) {
        throw updErr;
      }

      await logAuditEvent({
        category: "MEMBER",
        action: "CZ_QUEUE_CANCELLED",
        actorIgn: user.ign,
        actorRole: user.role,
        targetName: String(targetRows[0]?.ign || user.ign),
        details: {
          queueIds: idsToCancel
        },
        request
      });

      return applySessionValidationCookies(
        NextResponse.json({
          success: true,
          message: "Queue entry cancelled.",
          cancelledIds: idsToCancel,
          cancelledId: idsToCancel[0]
        }),
        session,
        request
      );
    }

    // Single queueId or fallback to caller's own entry
    let targetQuery = supabase
      .from("calamity_zone_queue")
      .select("*")
      .in("status", ["Queued", "In Run"]);

    if (queueId) {
      targetQuery = targetQuery.eq("id", queueId);
    } else {
      targetQuery = targetQuery.eq("discord_id", user.discordId);
    }

    const { data: targetRow, error: fetchErr } = await targetQuery.limit(1).maybeSingle();
    if (fetchErr) {
      throw fetchErr;
    }

    if (!targetRow) {
      return applySessionValidationCookies(
        NextResponse.json(
          { success: false, error: "Active queue entry not found or already resolved." },
          { status: 404 }
        ),
        session,
        request
      );
    }

    const isOwner =
      (user.discordId && String(targetRow.discord_id || "").trim() === user.discordId) ||
      (user.ign &&
        String(targetRow.ign || "")
          .trim()
          .toLowerCase() === user.ign.trim().toLowerCase());

    if (!isOwner && !isRunnerOrAdmin) {
      return applySessionValidationCookies(
        NextResponse.json(
          {
            success: false,
            error: "Access Denied: You can only cancel your own Calamity Zone queue entry."
          },
          { status: 403 }
        ),
        session,
        request
      );
    }

    const nowIso = new Date().toISOString();
    const { data: cancelledRow, error: updErr } = await supabase
      .from("calamity_zone_queue")
      .update({
        status: "Cancelled",
        bot_notified_status: "Pending",
        updated_at: nowIso
      })
      .eq("id", targetRow.id)
      .in("status", ["Queued", "In Run"])
      .select("*")
      .maybeSingle();

    if (updErr) {
      throw updErr;
    }

    if (!cancelledRow) {
      return applySessionValidationCookies(
        NextResponse.json(
          { success: false, error: "Queue entry was already resolved." },
          { status: 409 }
        ),
        session,
        request
      );
    }

    await logAuditEvent({
      category: isOwner ? "MEMBER" : "ADMIN",
      action: "CZ_QUEUE_CANCELLED",
      actorIgn: user.ign,
      actorRole: user.role,
      targetName: String(cancelledRow.ign || user.ign),
      details: {
        queueId: cancelledRow.id,
        cancelledByOwner: isOwner
      },
      request
    });

    return applySessionValidationCookies(
      NextResponse.json({
        success: true,
        message: "Queue entry cancelled.",
        cancelledId: cancelledRow.id
      }),
      session,
      request
    );
  } catch (err: any) {
    console.error("POST /api/cz/cancel error:", err);
    return NextResponse.json(
      { success: false, error: "Failed to cancel queue entry" },
      { status: 500 }
    );
  }
}
