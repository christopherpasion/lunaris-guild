import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { isOptionalString, parseJsonObjectBody } from "@/src/lib/request-validation";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

export async function GET(req?: Request) {
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database not configured" }, { status: 500 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: false,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    // Officers active within the last 30 seconds
    const cutoff = new Date(Date.now() - 30 * 1000).toISOString();
    const { data, error } = await supabase
      .from("officer_presence")
      .select("ign, avatar, last_seen")
      .gt("last_seen", cutoff)
      .order("ign", { ascending: true });

    if (error) throw error;

    return NextResponse.json({
      success: true,
      activeOfficers: data || []
    });
  } catch (err: any) {
    console.error("Error in GET /api/roster/presence:", err);
    return NextResponse.json({ success: false, error: "Failed to retrieve active officers" }, { status: 500 });
  }
}

export async function POST(req: Request) {
  try {
    const originCheck = validateRequestOrigin(req);
    if (!originCheck.ok) {
      return originCheck.response!;
    }

    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database not configured" }, { status: 500 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const sessionUser = validatedSession.user;

    const parsedBody = await parseJsonObjectBody(req, { allowEmpty: true });
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const { avatar } = parsedBody.data;
    if (!isOptionalString(avatar, { maxLength: 512 })) {
      return NextResponse.json({ success: false, error: "Invalid avatar format" }, { status: 400 });
    }
    const cleanIgn = sessionUser.ign;
    const nowIso = new Date().toISOString();

    const { error } = await supabase
      .from("officer_presence")
      .upsert(
        {
          ign: cleanIgn,
          avatar: (typeof avatar === "string" && avatar.trim() ? avatar.trim() : null) || sessionUser.avatarUrl || null,
          last_seen: nowIso
        },
        { onConflict: "ign" }
      );

    if (error) throw error;

    // Best-effort: return active officers in the same response to avoid a redundant second GET request
    let activeOfficers: Array<Record<string, any>> | undefined;
    try {
      const tableRef = supabase.from("officer_presence");
      if (tableRef && typeof tableRef.select === "function") {
        const cutoff = new Date(Date.now() - 35 * 1000).toISOString();
        const { data: activeData } = await tableRef
          .select("ign, avatar, last_seen")
          .gt("last_seen", cutoff)
          .order("ign", { ascending: true });
        if (Array.isArray(activeData)) {
          activeOfficers = activeData;
        }
      }
    } catch {
      // Non-fatal if test mock only stubs upsert()
    }

    return NextResponse.json({
      success: true,
      ign: cleanIgn,
      heartbeatAt: nowIso,
      ...(activeOfficers ? { activeOfficers } : {})
    });
  } catch (err: any) {
    console.error("Error in POST /api/roster/presence:", err);
    return NextResponse.json({ success: false, error: "Failed to record officer presence" }, { status: 500 });
  }
}
