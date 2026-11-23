import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { parseOfficialGuildExport, compareExportWithSql, type SqlMemberSnapshot } from "@/src/lib/guild-import";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

export async function POST(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database not configured." }, { status: 503 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase,
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const contentType = req.headers.get("content-type") || "";
    let buffer: Buffer;
    let filename = "import.csv";
    let resolutions: any = undefined;

    if (contentType.includes("multipart/form-data")) {
      const formData = await req.formData();
      const file = formData.get("file") as File | null;
      if (!file) {
        return NextResponse.json({ success: false, error: "Missing uploaded file." }, { status: 400 });
      }
      filename = file.name;
      const arrayBuffer = await file.arrayBuffer();
      buffer = Buffer.from(arrayBuffer);
      const rawRes = formData.get("resolutions");
      if (typeof rawRes === "string") {
        try {
          resolutions = JSON.parse(rawRes);
        } catch {}
      }
    } else {
      const body = await req.json().catch(() => null);
      if (!body || !body.fileData) {
        return NextResponse.json({ success: false, error: "Invalid request payload. Expected multipart or fileData base64." }, { status: 400 });
      }
      filename = body.filename || "import.csv";
      buffer = Buffer.from(body.fileData, "base64");
      resolutions = body.resolutions;
    }

    // 1. Parse official export
    const { records, fileInfo } = parseOfficialGuildExport(buffer, filename);

    // 2. Query Supabase SQL members and approved stats in READ-ONLY mode
    const callerGuildId = (validatedSession.member as any)?.guild_id || (validatedSession.user as any)?.guildId;
    let membersQuery = supabase
      .from("members")
      .select("id, ign, main_class, role, status, discord_id, discord_name, previous_igns, has_ultimate");
    if (callerGuildId) {
      membersQuery = membersQuery.eq("guild_id", callerGuildId);
    }
    const { data: membersData, error: memErr } = await membersQuery;
    if (memErr) throw memErr;

    // Fetch latest member stats
    const { data: statsData, error: statsErr } = await supabase
      .from("member_stats")
      .select("member_id, stats, source, captured_at")
      .order("captured_at", { ascending: false });

    if (statsErr) throw statsErr;

    const statsMap = new Map<string, { score: number; title: string; hasUltimate?: boolean }>();
    if (statsData) {
      for (const row of statsData) {
        const st = row.stats as Record<string, any> | null;
        const existing = statsMap.get(row.member_id);
        if (!existing) {
          const score = parseFloat(st?.gearRating || st?.score || "0") || 0;
          const title = typeof st?.title === "string" ? st.title.trim() : "";
          statsMap.set(row.member_id, {
            score,
            title,
            hasUltimate: typeof st?.has_ultimate === "boolean" ? st.has_ultimate : undefined,
          });
        } else if (!existing.title && typeof st?.title === "string" && st.title.trim()) {
          existing.title = st.title.trim();
        }
      }
    }

    const sqlMembers: SqlMemberSnapshot[] = (membersData || []).map((m: any) => {
      const stInfo = statsMap.get(m.id);
      return {
        id: m.id,
        ign: m.ign,
        main_class: m.main_class,
        role: m.role || "DPS",
        status: m.status as "Active" | "Inactive",
        discord_id: m.discord_id,
        discord_name: m.discord_name,
        previous_igns: Array.isArray(m.previous_igns) ? m.previous_igns : [],
        currentGearScore: stInfo?.score || 0,
        currentTitle: stInfo?.title ?? "",
        currentHasUltimate: Boolean(m.has_ultimate ?? stInfo?.hasUltimate),
      };
    });

    // 3. Generate comparison preview with identity resolution support
    const preview = compareExportWithSql(records, sqlMembers, fileInfo, resolutions);

    const rawApplyEnv = (process.env.ENABLE_GUILD_IMPORT_APPLY || "").trim().toLowerCase();
    const isApplyEnabled = rawApplyEnv !== "false" && rawApplyEnv !== "0";

    return NextResponse.json({
      success: true,
      preview,
      reviewOnly: !isApplyEnabled,
      isApplyEnabled,
    });
  } catch (err: any) {
    console.error("Guild import preview error:", err);
    return NextResponse.json(
      { success: false, error: err.message || "Failed to parse and preview guild export." },
      { status: 500 }
    );
  }
}
