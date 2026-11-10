import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import { supabase } from "@/src/lib/supabase";
import { SESSION_COOKIE_NAME, validateServerSession } from "@/src/lib/auth";
import { fetchSupabaseMembers } from "@/src/lib/members";
import type { Member } from "@/src/types";

export const dynamic = "force-dynamic";

export async function GET(request?: Request) {
  try {
    if (!supabase) {
      return NextResponse.json(
        { error: "Supabase client unconfigured", data: [] },
        { status: 500 }
      );
    }

    // 1. Session verification & fail-closed authorization
    let token: string | null = null;
    try {
      const cookieStore = await cookies();
      token = cookieStore.get(SESSION_COOKIE_NAME)?.value ?? null;
    } catch {
      token = null;
    }
    if (!token && request) {
      try {
        const cookieHeader = request.headers?.get("cookie");
        if (cookieHeader) {
          const match = cookieHeader.match(new RegExp(`(?:^|;\\s*)${SESSION_COOKIE_NAME}=([^;]*)`));
          if (match) token = decodeURIComponent(match[1]);
        }
      } catch {
        token = null;
      }
    }

    const validatedSession = token
      ? await validateServerSession({
          token,
          requireAdmin: false,
          supabaseClient: supabase
        })
      : null;

    if (!validatedSession?.ok || !validatedSession.user) {
      return NextResponse.json(
        { error: "Authentication required to view guild members.", data: [] },
        { status: 401 }
      );
    }

    const sessionUser = validatedSession.user;
    const isOfficer = sessionUser.role === "admin" || sessionUser.role === "superadmin";

    // 2. Primary Source: Authoritative PostgreSQL Database
    // Condition 4: No silent Google Sheets fallback on DB failure; fail clearly
    const members = await fetchSupabaseMembers();
    if (Array.isArray(members)) {
      // 3. Officer / Member Separation & PII Redaction
      const sanitizedMembers: Member[] = isOfficer
        ? members
        : members.map((m) => {
            const isSelf = Boolean(
              (sessionUser.discordId && m.discordId && sessionUser.discordId.trim() === m.discordId.trim()) ||
              (sessionUser.id && m.id && sessionUser.id.trim() === m.id.trim())
            );
            return {
              ...m,
              notes: "",
              censusResponse: isSelf ? m.censusResponse : "",
              discordId: isSelf ? m.discordId : ""
            };
          });

      return NextResponse.json({
        data: sanitizedMembers,
        source: "Database",
        syncedAt: new Date().toISOString()
      });
    }

    return NextResponse.json(
      { error: "Failed to load authoritative member database.", data: [] },
      { status: 502 }
    );
  } catch (error) {
    const message = error instanceof Error ? error.message : "Unable to read guild members.";
    console.error("GET /api/members error:", error);
    return NextResponse.json({ error: message, data: [] }, { status: 502 });
  }
}
