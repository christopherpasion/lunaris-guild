import { NextResponse } from "next/server";
import { validateServerSession, isAtLeastAdmin } from "@/src/lib/auth";
import { timingSafeEqualStrings } from "@/src/lib/auth-policy";
import { supabaseAdmin, supabase } from "@/src/lib/supabase";
import { runStorageRetentionLifecycle, isStorageRetentionWriteEnabled } from "@/src/lib/storage-lifecycle";

/**
 * Scheduled Storage Retention & Proof Expiration Endpoint (FIX 2 - RELIABLE CLEANUP EXECUTION)
 *
 * Can only be triggered:
 * By an automated scheduler, cron, or Oracle bot worker using the dedicated CRON_SECRET:
 * Authorization: Bearer <CRON_SECRET>
 *
 * Security requirements:
 * - Strictly restricted to dedicated CRON_SECRET with constant-time equality check.
 * - Officer/Admin browser sessions must NOT trigger bulk automated deletion.
 * - SUPABASE_SERVICE_ROLE_KEY is strictly disallowed as an HTTP credential.
 *
 * Runs completely independently of the SQL -> Google Sheets sync gate and without
 * requiring any member to open the uploader.
 */
export async function POST(request: Request) {
  try {
    const authHeader = request.headers.get("authorization") || "";
    const cronSecret = process.env.CRON_SECRET || "";

    const token = authHeader.startsWith("Bearer ") ? authHeader.slice(7).trim() : "";
    const isValidToken = Boolean(cronSecret && token && timingSafeEqualStrings(token, cronSecret));

    // Strictly enforce dedicated CRON_SECRET Bearer token via constant-time comparison
    if (!isValidToken) {
      return NextResponse.json(
        { success: false, error: "Unauthorized: Dedicated CRON_SECRET Bearer token required" },
        { status: 401 }
      );
    }

    const actorIgn = "CronScheduler";
    const actorRole = "system" as const;

    const client = supabaseAdmin || supabase;
    if (!client || !client.storage) {
      return NextResponse.json(
        { success: false, error: "Storage service unconfigured" },
        { status: 503 }
      );
    }

    const body = await request.json().catch(() => ({}));
    const dryRun = Boolean(body.dryRun);
    const memberIdFilter = typeof body.memberId === "string" ? body.memberId : undefined;

    const result = await runStorageRetentionLifecycle({
      supabaseClient: client,
      dryRun,
      memberIdFilter
    });

    return NextResponse.json({
      success: true,
      dryRun: !isStorageRetentionWriteEnabled() || dryRun,
      retentionWriteGateActive: isStorageRetentionWriteEnabled(),
      mode: isStorageRetentionWriteEnabled() ? (dryRun ? "dry-run" : "live") : "safety-gate-disabled-dry-run",
      actor: actorIgn,
      actorRole,
      result
    });
  } catch (err: any) {
    console.error("[Storage Retention Route] Fatal execution failure:", err);
    return NextResponse.json(
      { success: false, error: "Internal server error" },
      { status: 500 }
    );
  }
}

export async function GET(request: Request) {
  try {
    // Support dry-run health status inspection for admins
    const session = await validateServerSession({ requireAdmin: true });
    if (!session.ok || !session.user || !isAtLeastAdmin(session.user.role)) {
      return NextResponse.json({ success: false, error: "Unauthorized" }, { status: 401 });
    }

    const client = supabaseAdmin || supabase;
    if (!client || !client.storage) {
      return NextResponse.json({ success: false, error: "Storage service unconfigured" }, { status: 503 });
    }

    const dryResult = await runStorageRetentionLifecycle({
      supabaseClient: client,
      dryRun: true
    });

    return NextResponse.json({
      success: true,
      policy: {
        abandonedUploadThresholdHours: 2,
        postDecisionRetentionHours: 24,
        authoritativeDecisionRequired: true
      },
      dryRunSummary: dryResult
    });
  } catch (err: any) {
    console.error("[Storage Retention Route GET] Error:", err);
    return NextResponse.json(
      { success: false, error: "Failed to retrieve retention status" },
      { status: 500 }
    );
  }
}
