import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import { extractClientIp } from "@/src/lib/audit";

export const dynamic = "force-dynamic";

export async function GET(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }

  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database not configured" }, { status: 503 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const { data: settings, error } = await supabase
      .from("guild_settings")
      .select("key, value")
      .in("key", [
        "sheet_sync_requested_at",
        "sheet_sync_completed_at",
        "sheet_sync_status",
        "sheet_sync_result",
        "sheet_sync_requested_by"
      ]);

    if (error) {
      return NextResponse.json({ success: false, error: error.message }, { status: 500 });
    }

    const map: Record<string, string> = {};
    for (const row of settings || []) {
      map[row.key] = row.value;
    }

    let parsedResult = null;
    if (map.sheet_sync_result) {
      try {
        parsedResult = JSON.parse(map.sheet_sync_result);
      } catch {
        parsedResult = map.sheet_sync_result;
      }
    }

    return NextResponse.json({
      success: true,
      syncState: {
        requestedAt: map.sheet_sync_requested_at || null,
        completedAt: map.sheet_sync_completed_at || null,
        status: map.sheet_sync_status || "idle",
        requestedBy: map.sheet_sync_requested_by || null,
        result: parsedResult
      }
    });
  } catch (err: any) {
    return NextResponse.json({ success: false, error: err.message || "Failed to query sync state." }, { status: 500 });
  }
}

export async function POST(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }

  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database not configured" }, { status: 503 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const session = validatedSession.user;
    const nowIso = new Date().toISOString();
    const clientIp = extractClientIp(req);
    const userAgent = req.headers.get("user-agent") || null;

    const upsertRows = [
      { key: "sheet_sync_requested_at", value: nowIso },
      { key: "sheet_sync_status", value: "pending" },
      { key: "sheet_sync_requested_by", value: session.ign || "Admin" }
    ];

    const { error: upsertErr } = await supabase
      .from("guild_settings")
      .upsert(upsertRows, { onConflict: "key" });

    if (upsertErr) {
      return NextResponse.json({ success: false, error: "Failed to dispatch sync request." }, { status: 500 });
    }

    // Insert security audit log
    await supabase.from("audit_logs").insert({
      guild_id: (session as any)?.guildId || null,
      actor_id: session.id || null,
      actor_ign: session.ign || "Officer",
      actor_role: session.role || "officer",
      action: "ROSTER_SHEETS_SYNC_TRIGGERED",
      category: "sync",
      entity_type: "roster",
      entity_id: null,
      target_name: "Google Sheets Master Roster",
      client_ip: clientIp,
      user_agent: userAgent,
      details: {
        requested_at: nowIso,
        requested_by: session.ign || "Admin"
      }
    });

    return NextResponse.json({
      success: true,
      message: "Google Sheets mirror sync triggered successfully.",
      requestedAt: nowIso
    });
  } catch (err: any) {
    return NextResponse.json({ success: false, error: err.message || "Failed to trigger sync." }, { status: 500 });
  }
}
