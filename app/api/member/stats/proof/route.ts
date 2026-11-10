import { NextResponse } from "next/server";
import { validateServerSession, isAtLeastAdmin } from "@/src/lib/auth";
import { resolveAuthenticatedMemberRecord } from "@/src/lib/auth-policy";
import { supabaseAdmin, supabase } from "@/src/lib/supabase";
import { runStorageRetentionLifecycle, deleteTemporaryUploads } from "@/src/lib/storage-lifecycle";
import { logAuditEvent } from "@/src/lib/audit";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export async function GET(request: Request) {
  try {
    const session = await validateServerSession();
    if (!session.ok || !session.user) {
      return NextResponse.json({ success: false, error: "Authentication required" }, { status: 401 });
    }

    const { searchParams } = new URL(request.url);
    const path = searchParams.get("path");
    if (!path || typeof path !== "string") {
      return NextResponse.json({ success: false, error: "Missing screenshot path parameter" }, { status: 400 });
    }

    // Path must not contain directory traversal
    if (path.includes("..") || path.startsWith("/") || path.startsWith("\\")) {
      return NextResponse.json({ success: false, error: "Invalid path parameter" }, { status: 400 });
    }

    const client = supabaseAdmin || supabase;
    if (!client || !client.storage) {
      return NextResponse.json({ success: false, error: "Storage service unconfigured" }, { status: 503 });
    }

    const isAdminCaller = isAtLeastAdmin(session.user.role);

    if (!isAdminCaller) {
      // Normal members may only view screenshots belonging to their own member record
      const memberLookup = await resolveAuthenticatedMemberRecord<{ id: string }>({
        supabaseClient: client,
        selectColumns: "id",
        sessionUser: session.user
      });

      if (!memberLookup.member) {
        return NextResponse.json({ success: false, error: "Access Denied: Member not found" }, { status: 403 });
      }

      const expectedPrefix = `proofs/${memberLookup.member.id}/`;
      if (!path.startsWith(expectedPrefix)) {
        return NextResponse.json(
          { success: false, error: "Access Denied: You may only view your own screenshot proof" },
          { status: 403 }
        );
      }
    }

    // Generate a short-lived signed URL (15 minutes) for the private bucket
    const { data, error } = await client.storage
      .from("gear-screenshots")
      .createSignedUrl(path, 900);

    if (error || !data?.signedUrl) {
      return NextResponse.json(
        {
          success: false,
          expired: true,
          error: "Screenshot proof not found or expired under the 24-hour post-decision storage retention policy."
        },
        { status: 404 }
      );
    }

    // Check if client expects JSON or direct redirect
    const acceptHeader = request.headers.get("accept") || "";
    if (acceptHeader.includes("application/json")) {
      return NextResponse.json({
        success: true,
        signedUrl: data.signedUrl,
        expiresIn: 900
      });
    }

    // Direct 307 temporary redirect for <img> tags and browser previews
    return NextResponse.redirect(data.signedUrl, 307);
  } catch (err: any) {
    console.error("Secure proof retrieval error:", err);
    return NextResponse.json({ success: false, error: "Internal server error" }, { status: 500 });
  }
}

export async function POST(request: Request) {
  try {
    const originCheck = validateRequestOrigin(request);
    if (!originCheck.ok) {
      return originCheck.response!;
    }

    const session = await validateServerSession();
    if (!session.ok || !session.user) {
      return NextResponse.json({ success: false, error: "Authentication required" }, { status: 401 });
    }

    const client = supabaseAdmin || supabase;
    if (!client || !client.storage) {
      return NextResponse.json({ success: false, error: "Storage service unconfigured" }, { status: 503 });
    }

    if (typeof (client as { rpc?: unknown }).rpc === "function" || process.env.NODE_ENV !== "test") {
      const clientSource = resolveRateLimitClientSource(request);
      const rateLimit = await enforceAuthRateLimit(client, [
        {
          scope: "member_stats_proof_user",
          discriminator: `user:${session.user.id || session.user.discordId || session.user.ign}`,
          maxAttempts: 10,
          windowSeconds: 900,
          blockSeconds: 900
        },
        {
          scope: "member_stats_proof_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 20,
          windowSeconds: 900,
          blockSeconds: 900
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(
          rateLimit,
          "Too many screenshot upload requests. Please wait 15 minutes before uploading more proof."
        );
      }
    }

    const memberLookup = await resolveAuthenticatedMemberRecord<{ id: string }>({
      supabaseClient: client,
      selectColumns: "id",
      sessionUser: session.user
    });

    if (!memberLookup.member) {
      return NextResponse.json({ success: false, error: "Access Denied: Member not found" }, { status: 403 });
    }

    const memberId = memberLookup.member.id;
    const body = await request.json().catch(() => ({}));

    // Support either single file specification or batch array of files
    const filesToSign: Array<{ fileName?: string; contentType?: string; fileSize?: number }> = Array.isArray(body.files)
      ? body.files
      : [body];

    if (filesToSign.length === 0 || filesToSign.length > 5) {
      return NextResponse.json(
        { success: false, error: "A proof submission may include between 1 and 5 screenshots." },
        { status: 400 }
      );
    }

    // Opportunistic uploader check: strictly read-only dry-run; physical deletion is prohibited during upload requests
    try {
      await runStorageRetentionLifecycle({
        supabaseClient: client,
        memberIdFilter: memberId,
        dryRun: true
      });
    } catch (cleanupErr) {
      console.warn("[Proof Cleanup] Non-fatal error during storage lifecycle run:", cleanupErr);
    }

    const allowedMimes = ["image/jpeg", "image/jpg", "image/png", "image/webp"];
    const results: Array<{ signedUrl: string; path: string; token: string }> = [];

    for (let i = 0; i < filesToSign.length; i++) {
      const f = filesToSign[i];
      const rawMime = (f.contentType || "image/jpeg").toLowerCase();
      const mime = rawMime === "image/jpg" ? "image/jpeg" : rawMime;

      if (!allowedMimes.includes(mime)) {
        return NextResponse.json(
          { success: false, error: `Unsupported image format: ${rawMime}. Allowed formats: PNG, JPEG, WEBP.` },
          { status: 400 }
        );
      }

      if (typeof f.fileSize === "number" && f.fileSize > 15 * 1024 * 1024) {
        return NextResponse.json(
          { success: false, error: "Screenshot exceeds the maximum allowed size of 15MB." },
          { status: 400 }
        );
      }

      const ext = mime.includes("png") ? "png" : mime.includes("webp") ? "webp" : "jpg";
      const filePath = `proofs/${memberId}/${Date.now()}-${i}-${Math.random().toString(36).slice(2, 8)}.${ext}`;

      // Enforce upsert: false to prevent unauthorized overwrites of existing proof attachments
      const { data, error } = await client.storage
        .from("gear-screenshots")
        .createSignedUploadUrl(filePath, { upsert: false });

      if (error || !data?.signedUrl) {
        console.error("[Proof Upload URL] Failed to create signed upload URL:", error);
        return NextResponse.json(
          { success: false, error: error?.message || "Failed to create signed upload URL" },
          { status: 503 }
        );
      }

      results.push({
        signedUrl: data.signedUrl,
        path: filePath,
        token: data.token || ""
      });
    }

    if (!Array.isArray(body.files)) {
      return NextResponse.json({
        success: true,
        ...results[0],
        expiresIn: 7200
      });
    }

    return NextResponse.json({
      success: true,
      uploads: results,
      expiresIn: 7200
    });
  } catch (err: any) {
    console.error("Signed proof upload URL error:", err);
    return NextResponse.json({ success: false, error: "Internal server error" }, { status: 500 });
  }
}

export async function DELETE(request: Request) {
  try {
    const originCheck = validateRequestOrigin(request);
    if (!originCheck.ok) {
      return originCheck.response!;
    }

    const session = await validateServerSession();
    if (!session.ok || !session.user) {
      return NextResponse.json({ success: false, error: "Authentication required" }, { status: 401 });
    }

    const client = supabaseAdmin || supabase;
    if (!client || !client.storage) {
      return NextResponse.json({ success: false, error: "Storage service unconfigured" }, { status: 503 });
    }

    const memberLookup = await resolveAuthenticatedMemberRecord<{ id: string }>({
      supabaseClient: client,
      selectColumns: "id",
      sessionUser: session.user
    });

    if (!memberLookup.member) {
      return NextResponse.json({ success: false, error: "Access Denied: Member not found" }, { status: 403 });
    }

    const body = await request.json().catch(() => ({}));
    const rawPaths: string[] = Array.isArray(body.paths)
      ? body.paths
      : typeof body.path === "string"
      ? [body.path]
      : [];

    const result = await deleteTemporaryUploads(client, memberLookup.member.id, rawPaths);
    return NextResponse.json(result);
  } catch (err: any) {
    console.error("Delete temporary uploads error:", err);
    return NextResponse.json({ success: false, error: "Internal server error" }, { status: 500 });
  }
}

/**
 * Authoritative Proof Decision Handler (FIX 1 - AUTHORITATIVE PROOF DECISIONS)
 *
 * Explicitly records officer approval or rejection decisions:
 * - proof_status: "approved" | "rejected"
 * - decided_at: ISO timestamp
 * - decided_by: Officer IGN / username
 *
 * Consumed directly by runStorageRetentionLifecycle.
 */
export async function PATCH(request: Request) {
  try {
    const originCheck = validateRequestOrigin(request);
    if (!originCheck.ok) {
      return originCheck.response!;
    }

    const session = await validateServerSession();
    if (!session.ok || !session.user) {
      return NextResponse.json({ success: false, error: "Authentication required" }, { status: 401 });
    }

    if (!isAtLeastAdmin(session.user.role)) {
      return NextResponse.json({ success: false, error: "Access Denied: Officer or Admin required" }, { status: 403 });
    }

    const body = await request.json().catch(() => ({}));
    const { memberId, action, rejectionReason, statRowId } = body;

    if (!memberId || typeof memberId !== "string") {
      return NextResponse.json({ success: false, error: "Missing or invalid memberId" }, { status: 400 });
    }

    const cleanAction = String(action || "").toLowerCase().trim();
    if (cleanAction !== "approve" && cleanAction !== "reject") {
      return NextResponse.json({ success: false, error: "action must be 'approve' or 'reject'" }, { status: 400 });
    }

    const client = supabaseAdmin || supabase;
    if (!client) {
      return NextResponse.json({ success: false, error: "Database unavailable" }, { status: 503 });
    }

    const nowIso = new Date().toISOString();
    const targetStatus = cleanAction === "approve" ? "approved" : "rejected";

    // Query pending proof record(s) for this member
    let query: any = client
      .from("member_stats")
      .select("id, stats, source, captured_at")
      .eq("member_id", memberId);

    if (statRowId && typeof statRowId === "string") {
      query = query.eq("id", statRowId);
    } else {
      query = query.eq("source", "member_proof");
      if (typeof query.order === "function") {
        query = query.order("captured_at", { ascending: false });
      }
    }

    const { data: rows, error: queryErr } = await query;
    if (queryErr) {
      console.error("Proof query error:", queryErr);
      return NextResponse.json({ success: false, error: "Unable to retrieve member proof record" }, { status: 500 });
    }

    // Filter to only pending proofs when targeting generally, and take only the latest intended proof
    const pendingRows = (rows || []).filter((r: any) => {
      if (statRowId) return true;
      const s = (r.stats && typeof r.stats === "object") ? r.stats : {};
      return !s.proof_status || s.proof_status === "pending" || s.review_status === "pending";
    });

    const targetRows = statRowId ? (rows || []) : pendingRows.slice(0, 1);

    if (targetRows.length === 0) {
      return NextResponse.json({ success: false, error: "No pending proof found for this member" }, { status: 404 });
    }

    // Update only the intended proof record with authoritative decision status and timestamp
    const updatedRowIds: string[] = [];
    for (const row of targetRows) {
      const statsObj = (row.stats && typeof row.stats === "object") ? row.stats : {};
      const updatedStats = {
        ...statsObj,
        proof_status: targetStatus,
        review_status: targetStatus,
        decided_at: nowIso,
        decided_by: session.user.ign || session.user.username || "Officer",
        decision_timestamp: nowIso,
        rejection_reason: cleanAction === "reject" ? (rejectionReason || null) : null
      };

      const updateQuery: any = client
        .from("member_stats")
        .update({ stats: updatedStats });

      if (typeof updateQuery.eq === "function") {
        await updateQuery.eq("id", row.id);
      } else {
        await updateQuery;
      }
      updatedRowIds.push(row.id);
    }

    // Authoritative Audit Logging
    await logAuditEvent({
      category: "ADMIN",
      action: cleanAction === "approve" ? "MEMBER_PROOF_APPROVED" : "MEMBER_PROOF_REJECTED",
      actorIgn: session.user.ign || session.user.username || "Officer",
      actorRole: session.user.role,
      targetName: memberId,
      details: {
        memberId,
        decision: targetStatus,
        updatedRowIds,
        decidedAt: nowIso,
        rejectionReason: rejectionReason || null
      },
      request
    }).catch(() => {});

    return NextResponse.json({
      success: true,
      decision: targetStatus,
      decidedAt: nowIso,
      updatedRowIds
    });
  } catch (err: any) {
    console.error("Proof decision handler error:", err);
    return NextResponse.json({ success: false, error: "Internal server error" }, { status: 500 });
  }
}

