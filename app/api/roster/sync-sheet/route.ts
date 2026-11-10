import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

export async function POST(req?: Request) {
  if (req) {
    const originCheck = validateRequestOrigin(req);
    if (!originCheck.ok) {
      return originCheck.response!;
    }
  }
  try {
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

    // Retrieve active roster
    const { data: roster, error: rosterErr } = await supabase
      .from("rosters")
      .select("id, name, updated_at")
      .order("created_at", { ascending: false })
      .limit(1)
      .maybeSingle();

    if (rosterErr) throw rosterErr;

    return NextResponse.json({
      success: true,
      message: "Current roster loaded.",
      roster,
      syncedAt: new Date().toISOString()
    });
  } catch (error) {
    console.error("Roster sync-sheet route error:", error);
    return NextResponse.json({ success: false, error: "Roster synchronization failed." }, { status: 500 });
  }
}
