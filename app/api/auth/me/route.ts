import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import {
  SESSION_COOKIE_NAME,
  applySessionValidationCookies,
  validateServerSession
} from "@/src/lib/auth";
import { supabase } from "@/src/lib/supabase";

export const dynamic = "force-dynamic";

const AUTH_ME_MEMBER_SELECT_COLUMNS = `
  id,
  guild_id,
  ign,
  discord_name,
  discord_id,
  main_class,
  secondary_class,
  build_type,
  join_date,
  rank,
  status,
  main_team_assignment,
  previous_igns,
  notes,
  role,
  attendance_score,
  auction_allocation_score,
  performance_score,
  member_stats (
    stats,
    source,
    captured_at
  )
`;

export async function GET(request?: Request) {
  try {
    const cookieStore = await cookies();
    const token = cookieStore.get(SESSION_COOKIE_NAME)?.value;

    if (!token) {
      return NextResponse.json({ success: true, user: null });
    }

    const session = await validateServerSession({
      token,
      supabaseClient: supabase,
      revalidateDiscord: true,
      memberSelectColumns: AUTH_ME_MEMBER_SELECT_COLUMNS
    });

    if (!session.ok || !session.user) {
      const failureResponse = NextResponse.json(
        {
          success: false,
          user: null,
          code: session.code,
          error: session.error
        },
        { status: session.status }
      );
      return applySessionValidationCookies(failureResponse, session, request);
    }

    const verifiedUser = session.user;
    let memberData: Record<string, any> | null = session.member ? { ...session.member } : null;

    if (memberData && Array.isArray(memberData.member_stats)) {
      // Exclude unverified member_proof submissions from official memberDetails
      memberData.member_stats = memberData.member_stats.filter((s: any) =>
        s.source !== "member_proof" ||
        s.stats?.proof_status === "approved" ||
        s.stats?.review_status === "approved"
      );
    }

    const response = NextResponse.json({
      success: true,
      user: verifiedUser,
      memberDetails: memberData,
      roleChanged: Boolean(session.roleChanged)
    });

    return applySessionValidationCookies(response, session, request);
  } catch (err: any) {
    console.error("Auth me error:", err?.name || "Error");
    return NextResponse.json(
      { success: false, user: null, error: "Failed to verify session" },
      { status: 500 }
    );
  }
}
