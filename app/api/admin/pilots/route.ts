import { NextResponse } from "next/server";
import {
  buildSessionFailureResponse,
  validateServerSession,
} from "@/src/lib/auth";
import { supabase } from "@/src/lib/supabase";
import { logAuditEvent } from "@/src/lib/audit";
import { parseJsonObjectBody } from "@/src/lib/request-validation";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

function isValidSnowflake(raw: unknown): raw is string {
  if (typeof raw !== "string") return false;
  const clean = raw.trim();
  return /^\d{5,22}$/.test(clean);
}

async function resolveGuildId(session: Awaited<ReturnType<typeof validateServerSession>>): Promise<string> {
  const fromSession =
    (session.member && typeof (session.member as Record<string, unknown>).guild_id === "string"
      ? String((session.member as Record<string, unknown>).guild_id).trim()
      : "") ||
    (session.user && typeof session.user.guildId === "string" ? session.user.guildId.trim() : "");
  if (fromSession) return fromSession;

  if (!supabase) return "";
  const { data } = await supabase.from("guilds").select("id").limit(1).maybeSingle();
  return data && typeof data.id === "string" ? data.id : "";
}

export async function GET(request: Request) {
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
    }

    const session = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase,
    });
    if (!session.ok || !session.user) {
      return buildSessionFailureResponse(session, request);
    }

    const guildId = await resolveGuildId(session);
    if (!guildId) {
      return NextResponse.json({ success: false, error: "Guild context unavailable." }, { status: 400 });
    }

    const { data, error } = await supabase
      .from("member_pilots")
      .select(
        "id, guild_id, member_id, pilot_discord_id, pilot_discord_name, is_active, notes, created_by, created_at, updated_at, members!inner(id, ign, discord_id)"
      )
      .eq("guild_id", guildId)
      .eq("is_active", true)
      .order("created_at", { ascending: false });

    if (error) {
      return NextResponse.json({ success: false, error: "Failed to load pilot registry." }, { status: 500 });
    }

    const pilots = (data || []).map((row: Record<string, unknown>) => {
      const m = (row.members as Record<string, unknown> | null) || {};
      return {
        id: row.id,
        memberId: row.member_id,
        memberIgn: typeof m.ign === "string" ? m.ign : "",
        memberDiscordId: typeof m.discord_id === "string" ? m.discord_id : "",
        pilotDiscordId: row.pilot_discord_id,
        pilotDiscordName: row.pilot_discord_name || row.pilot_discord_id,
        notes: row.notes || "",
        createdBy: row.created_by || "",
        createdAt: row.created_at,
      };
    });

    return NextResponse.json({ success: true, data: pilots });
  } catch (err) {
    console.error("[GET /api/admin/pilots] Error:", err);
    return NextResponse.json({ success: false, error: "Internal server error" }, { status: 500 });
  }
}

export async function POST(request: Request) {
  try {
    const originCheck = validateRequestOrigin(request);
    if (!originCheck.ok) {
      return (
        originCheck.response ||
        NextResponse.json({ success: false, error: "Invalid origin" }, { status: 403 })
      );
    }

    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
    }

    const session = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase,
    });
    if (!session.ok || !session.user) {
      return buildSessionFailureResponse(session, request);
    }

    const parsedBody = await parseJsonObjectBody(request);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }

    const guildId = await resolveGuildId(session);
    if (!guildId) {
      return NextResponse.json({ success: false, error: "Guild context unavailable." }, { status: 400 });
    }

    const memberId = typeof parsedBody.data.memberId === "string" ? parsedBody.data.memberId.trim() : "";
    const pilotDiscordId =
      typeof parsedBody.data.pilotDiscordId === "string" ? parsedBody.data.pilotDiscordId.trim() : "";
    const pilotDiscordName =
      typeof parsedBody.data.pilotDiscordName === "string" ? parsedBody.data.pilotDiscordName.trim() : "";
    const notes = typeof parsedBody.data.notes === "string" ? parsedBody.data.notes.trim().slice(0, 200) : null;

    if (!memberId || !isValidSnowflake(pilotDiscordId)) {
      return NextResponse.json(
        { success: false, error: "Valid memberId and numeric pilotDiscordId are required." },
        { status: 400 }
      );
    }

    const { data: targetMember } = await supabase
      .from("members")
      .select("id, ign")
      .eq("id", memberId)
      .eq("guild_id", guildId)
      .maybeSingle();

    if (!targetMember) {
      return NextResponse.json({ success: false, error: "Target member not found in guild." }, { status: 404 });
    }

    const actorId = session.user.discordId || session.user.id || session.user.ign || "officer";
    const { data: upserted, error: upsertErr } = await supabase
      .from("member_pilots")
      .upsert(
        {
          guild_id: guildId,
          member_id: memberId,
          pilot_discord_id: pilotDiscordId,
          pilot_discord_name: pilotDiscordName || pilotDiscordId,
          is_active: true,
          notes,
          created_by: String(actorId),
          updated_at: new Date().toISOString(),
        },
        { onConflict: "guild_id,pilot_discord_id,member_id" }
      )
      .select("id")
      .single();

    if (upsertErr) {
      return NextResponse.json({ success: false, error: "Failed to save pilot link." }, { status: 500 });
    }

    await logAuditEvent({
      category: "ADMIN",
      action: "pilot_link_upsert",
      actorIgn: String(session.user.ign || actorId),
      guildId,
      targetName: `${pilotDiscordId}->${targetMember.ign}`,
      details: { memberId, pilotDiscordId, pilotDiscordName },
      request,
    });

    return NextResponse.json({ success: true, id: upserted?.id });
  } catch (err) {
    console.error("[POST /api/admin/pilots] Error:", err);
    return NextResponse.json({ success: false, error: "Internal server error" }, { status: 500 });
  }
}

export async function DELETE(request: Request) {
  try {
    const originCheck = validateRequestOrigin(request);
    if (!originCheck.ok) {
      return (
        originCheck.response ||
        NextResponse.json({ success: false, error: "Invalid origin" }, { status: 403 })
      );
    }

    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
    }

    const session = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase,
    });
    if (!session.ok || !session.user) {
      return buildSessionFailureResponse(session, request);
    }

    const parsedBody = await parseJsonObjectBody(request);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }

    const guildId = await resolveGuildId(session);
    if (!guildId) {
      return NextResponse.json({ success: false, error: "Guild context unavailable." }, { status: 400 });
    }

    const id = typeof parsedBody.data.id === "string" ? parsedBody.data.id.trim() : "";
    if (!id) {
      return NextResponse.json({ success: false, error: "Pilot link id is required." }, { status: 400 });
    }

    const { error: delErr } = await supabase
      .from("member_pilots")
      .update({ is_active: false, updated_at: new Date().toISOString() })
      .eq("id", id)
      .eq("guild_id", guildId);

    if (delErr) {
      return NextResponse.json({ success: false, error: "Failed to unlink pilot." }, { status: 500 });
    }

    const actorId = session.user.discordId || session.user.id || session.user.ign || "officer";
    await logAuditEvent({
      category: "ADMIN",
      action: "pilot_link_remove",
      actorIgn: String(session.user.ign || actorId),
      guildId,
      targetName: id,
      details: { id },
      request,
    });

    return NextResponse.json({ success: true });
  } catch (err) {
    console.error("[DELETE /api/admin/pilots] Error:", err);
    return NextResponse.json({ success: false, error: "Internal server error" }, { status: 500 });
  }
}
