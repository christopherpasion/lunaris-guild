import { NextResponse } from "next/server";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { escapeIlikePattern } from "@/src/lib/auth-policy";
import { isOptionalString, parseJsonObjectBody } from "@/src/lib/request-validation";
import { supabase } from "@/src/lib/supabase";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import { CANONICAL_CLASS_NAMES, getClassRole, normalizeSavedClassName, type ClassName } from "@/src/lib/class-names";
import {
  addDiscordMemberRole,
  getDiscordGuildMember,
  getDiscordGuildRoles,
  modifyDiscordChannel,
  postDiscordChannelMessage,
  removeDiscordMemberRole
} from "@/src/lib/discord-rest";

export const dynamic = "force-dynamic";

const GUILD_ID = process.env.DISCORD_GUILD_ID || process.env.GUILD_ID || "1313387745241989181";
const DISCORD_BOT_TOKEN = process.env.DISCORD_BOT_TOKEN || "";
const GUILD_MANAGEMENT_CHANNEL_ID = process.env.GUILD_MANAGEMENT_CHANNEL_ID || "1556057601622544415";

// GET: List all pending and recent class change requests
export async function GET(req: Request) {
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "The service is unavailable. Try again later." }, { status: 503 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const callerGuildId = (validatedSession.member as any)?.guild_id || (validatedSession.user as any)?.guildId;

    const { searchParams } = new URL(req.url);
    const rawPage = parseInt(searchParams.get("page") || "1", 10);
    const rawPageSize = parseInt(searchParams.get("pageSize") || "50", 10);
    const page = Number.isFinite(rawPage) && rawPage > 0 ? rawPage : 1;
    const pageSize = Number.isFinite(rawPageSize) && rawPageSize > 0 && rawPageSize <= 100 ? rawPageSize : 50;
    const offset = (page - 1) * pageSize;

    const baseFrom = supabase.from("job_change_requests");
    const baseQuery = baseFrom ? baseFrom.select("*", { count: "exact" }) : null;

    // Fall back to simple query if client/mock does not support partitioned .eq queries
    if (!baseQuery || typeof (baseQuery as any).eq !== "function") {
      let simpleQuery: any = baseQuery;
      if (simpleQuery && typeof simpleQuery.order === "function") {
        simpleQuery = simpleQuery.order("created_at", { ascending: false });
      }
      if (simpleQuery && typeof simpleQuery.limit === "function") {
        simpleQuery = simpleQuery.limit(50);
      }
      const { data, error, count } = (await simpleQuery) || { data: [], error: null, count: null };
      if (error) {
        return NextResponse.json({ success: false, error: "Failed to fetch class change requests" }, { status: 500 });
      }
      return NextResponse.json({
        success: true,
        totalPending: typeof count === "number" ? count : (data || []).filter((r: any) => r.status === "pending").length,
        page: 1,
        pageSize: 50,
        hasMorePending: false,
        requests: data || []
      });
    }

    // B18-F05: Ensure ALL pending requests remain discoverable by partitioning pending from bounded history
    // with exact count and deterministic ordering
    let pendingQuery: any = baseQuery.eq("status", "pending");
    if (callerGuildId && typeof pendingQuery.eq === "function") {
      pendingQuery = pendingQuery.eq("guild_id", callerGuildId);
    }
    if (typeof pendingQuery.order === "function") {
      pendingQuery = pendingQuery.order("created_at", { ascending: true });
      if (typeof pendingQuery.order === "function") {
        pendingQuery = pendingQuery.order("id", { ascending: true });
      }
    }
    if (typeof pendingQuery.range === "function") {
      pendingQuery = pendingQuery.range(offset, offset + pageSize - 1);
    } else if (typeof pendingQuery.limit === "function") {
      pendingQuery = pendingQuery.limit(pageSize);
    }

    const historyFrom = supabase.from("job_change_requests");
    let historyQuery: any = historyFrom && typeof historyFrom.select === "function" ? historyFrom.select("*") : null;
    if (historyQuery && typeof historyQuery.neq === "function") {
      historyQuery = historyQuery.neq("status", "pending");
      if (callerGuildId && typeof historyQuery.eq === "function") {
        historyQuery = historyQuery.eq("guild_id", callerGuildId);
      }
      if (typeof historyQuery.order === "function") {
        historyQuery = historyQuery.order("created_at", { ascending: false });
        if (typeof historyQuery.order === "function") {
          historyQuery = historyQuery.order("id", { ascending: false });
        }
      }
      if (typeof historyQuery.limit === "function") {
        historyQuery = historyQuery.limit(50);
      }
    }

    const [pendingRes, historyRes] = await Promise.all([
      pendingQuery,
      historyQuery ? historyQuery : Promise.resolve({ data: [], error: null })
    ]);

    const pendingRows = pendingRes?.data || [];
    const pendingErr = pendingRes?.error;
    const pendingCount = pendingRes?.count;
    const historyRows = historyRes?.data || [];
    const historyErr = historyRes?.error;

    if (pendingErr) {
      return NextResponse.json({ success: false, error: "Failed to fetch pending requests" }, { status: 500 });
    }
    if (historyErr) {
      return NextResponse.json({ success: false, error: "Failed to fetch request history" }, { status: 500 });
    }

    const combined = [...pendingRows, ...historyRows];
    const authoritativeTotalPending = typeof pendingCount === "number" ? pendingCount : pendingRows.length;
    const hasMorePending = offset + pendingRows.length < authoritativeTotalPending;

    return NextResponse.json({
      success: true,
      totalPending: authoritativeTotalPending,
      page,
      pageSize,
      hasMorePending,
      requests: combined
    });
  } catch (err: any) {
    return NextResponse.json({ success: false, error: "Failed to fetch class change requests" }, { status: 500 });
  }
}

// POST: Approve or Decline a class change request
export async function POST(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "The service is unavailable. Try again later." }, { status: 503 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const sessionUser = validatedSession.user;

    const parsedBody = await parseJsonObjectBody(req);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;
    const { requestId, action, notes } = body;

    const isValidRequestId =
      (typeof requestId === "string" && requestId.trim().length > 0 && requestId.trim().length <= 128) ||
      (typeof requestId === "number" && Number.isInteger(requestId) && requestId > 0);

    if (
      !isValidRequestId ||
      typeof action !== "string" ||
      !["approve", "decline"].includes(action) ||
      !isOptionalString(notes, { maxLength: 1000 })
    ) {
      return NextResponse.json({ success: false, error: "Invalid requestId or action" }, { status: 400 });
    }
    const cleanNotes = typeof notes === "string" ? notes.trim() : "";

    // 1. Fetch request details
    const { data: jobReq, error: fetchErr } = await supabase
      .from("job_change_requests")
      .select("*")
      .eq("id", requestId)
      .maybeSingle();

    if (fetchErr || !jobReq) {
      return NextResponse.json({ success: false, error: "Request not found" }, { status: 404 });
    }

    if (jobReq.status !== "pending") {
      return NextResponse.json({ success: false, error: `Request has already been processed (${jobReq.status}).` }, { status: 400 });
    }

    const reviewerName = sessionUser.ign || sessionUser.username || "Officer";

    // CASE 1: DECLINE
    if (action === "decline") {
      const { data: updateRes, error: updateErr } = await supabase
        .from("job_change_requests")
        .update({
          status: "rejected",
          reviewed_by: reviewerName,
          reviewed_at: new Date().toISOString()
        })
        .eq("id", requestId)
        .eq("status", "pending")
        .select("id");

      if (updateErr) {
        return NextResponse.json({ success: false, error: "Failed to update request status" }, { status: 500 });
      }

      if (!updateRes || updateRes.length === 0) {
        return NextResponse.json({ success: false, error: "Request has already been processed or is no longer pending." }, { status: 409 });
      }

      // Post comment in Discord thread if present
      if (DISCORD_BOT_TOKEN && jobReq.thread_id) {
        try {
          await postDiscordChannelMessage(
            jobReq.thread_id,
            {
              content: `❌ **Request Declined** by **${reviewerName}**.\n${cleanNotes ? `_Notes: ${cleanNotes}_` : ""}`
            },
            { botToken: DISCORD_BOT_TOKEN }
          );
        } catch (e) {
          console.warn("Could not post to thread:", e);
        }
      }

      return NextResponse.json({
        success: true,
        message: `Class change request for ${jobReq.ign} was declined.`
      });
    }

    // CASE 2: APPROVE
    // 1. Update job_change_requests atomically only if still pending (B14-F02)
    const { data: approveRes, error: approveErr } = await supabase
      .from("job_change_requests")
      .update({
        status: "approved",
        reviewed_by: reviewerName,
        reviewed_at: new Date().toISOString()
      })
      .eq("id", requestId)
      .eq("status", "pending")
      .select("id");

    if (approveErr) {
      return NextResponse.json({ success: false, error: "Failed to approve class change request" }, { status: 500 });
    }

    if (!approveRes || approveRes.length === 0) {
      return NextResponse.json({ success: false, error: "Request has already been processed or is no longer pending." }, { status: 409 });
    }

    // 2. Update public.members (preferring immutable discord_id when present, escaping % / _ / \ on IGN)
    const normalizedClass = normalizeSavedClassName(jobReq.requested_class);
    const finalRequestedClass = (normalizedClass || jobReq.requested_class || "Lord Knight") as ClassName;
    const memberUpdatePayload = {
      main_class: finalRequestedClass,
      role: getClassRole(finalRequestedClass),
      build_type: "",
      updated_at: new Date().toISOString()
    };

    const reqDiscordId = typeof jobReq.discord_id === "string" ? jobReq.discord_id.trim() : "";
    let memberUpdateQuery = supabase.from("members").update(memberUpdatePayload);
    if (reqDiscordId && typeof memberUpdateQuery.eq === "function") {
      await memberUpdateQuery.eq("discord_id", reqDiscordId);
    } else {
      await memberUpdateQuery.ilike("ign", escapeIlikePattern(String(jobReq.ign || "").trim()));
    }

    // 3. Swap Discord Class Roles on Member via Discord REST API
    let discordRoleUpdated = false;
    if (DISCORD_BOT_TOKEN && GUILD_ID && jobReq.discord_id) {
      try {
        const guildRolesRes = await getDiscordGuildRoles(GUILD_ID, { botToken: DISCORD_BOT_TOKEN });

        if (guildRolesRes.ok) {
          const guildRoles: Array<{ id: string; name: string }> = await guildRolesRes.json();
          const targetRole = guildRoles.find(
            (r) => r.name.toLowerCase() === jobReq.requested_class.toLowerCase()
          );

          // Get member roles
          const memberRes = await getDiscordGuildMember(GUILD_ID, jobReq.discord_id, {
            botToken: DISCORD_BOT_TOKEN
          });

          if (memberRes.ok) {
            const memberData: { roles?: string[] } = await memberRes.json();
            const memberRoles = new Set(memberData.roles || []);

            const ALL_CLASS_NAMES = new Set(CANONICAL_CLASS_NAMES.map((c) => c.toLowerCase()));

            const rolesToRemove = guildRoles.filter(
              (r) =>
                memberRoles.has(r.id) &&
                ALL_CLASS_NAMES.has(r.name.toLowerCase()) &&
                r.name.toLowerCase() !== jobReq.requested_class.toLowerCase()
            );

            // Remove obsolete class roles
            for (const r of rolesToRemove) {
              await removeDiscordMemberRole(
                GUILD_ID,
                jobReq.discord_id,
                r.id,
                `LUNARIS Job Change: Removing ${r.name}`,
                { botToken: DISCORD_BOT_TOKEN }
              );
            }

            // Assign new class role
            if (targetRole && !memberRoles.has(targetRole.id)) {
              const assignRes = await addDiscordMemberRole(
                GUILD_ID,
                jobReq.discord_id,
                targetRole.id,
                `LUNARIS Job Change: Assigning ${jobReq.requested_class}`,
                { botToken: DISCORD_BOT_TOKEN }
              );
              discordRoleUpdated = assignRes.ok;
            } else if (targetRole && memberRoles.has(targetRole.id)) {
              discordRoleUpdated = true;
            }
          }
        }
      } catch (roleErr) {
        console.warn("Could not synchronize Discord member class roles:", roleErr);
      }
    }

    // 4. Post Audit embed to #guild-management
    if (DISCORD_BOT_TOKEN && GUILD_MANAGEMENT_CHANNEL_ID) {
      try {
        const auditFields = [
          { name: "Previous Job", value: `\`${jobReq.current_class}\``, inline: true },
          { name: "New Job", value: `**\`${jobReq.requested_class}\`**`, inline: true },
          { name: "Approved By", value: `\`${reviewerName}\``, inline: true },
          { name: "Discord Role", value: discordRoleUpdated ? `✅ Assigned \`@${jobReq.requested_class}\`` : "⚠️ Manual role sync needed", inline: true },
          { name: "Reason", value: `_${jobReq.reason}_`, inline: false }
        ];

        await postDiscordChannelMessage(
          GUILD_MANAGEMENT_CHANNEL_ID,
          {
            embeds: [
              {
                title: `⚔️ Job Change Approved — ${jobReq.ign}`,
                description: `<@${jobReq.discord_id}> (\`${jobReq.ign}\`) changed their Ragnarok Job Class.`,
                color: 0x10b981,
                fields: auditFields,
                timestamp: new Date().toISOString(),
                footer: { text: "LUNARIS Guild Portal • Officer Approval" }
              }
            ]
          },
          { botToken: DISCORD_BOT_TOKEN }
        );
      } catch (logErr) {
        console.warn("Discord audit log notice:", logErr);
      }
    }

    // 5. Update and archive Discord thread if present
    if (DISCORD_BOT_TOKEN && jobReq.thread_id) {
      try {
        await postDiscordChannelMessage(
          jobReq.thread_id,
          {
            content: `✅ **Job Change Approved** by **${reviewerName}**! Class has been updated to **${jobReq.requested_class}** in the Guild Database & Website.`
          },
          { botToken: DISCORD_BOT_TOKEN }
        );
        // Archive thread
        await modifyDiscordChannel(
          jobReq.thread_id,
          { archived: true, locked: true },
          { botToken: DISCORD_BOT_TOKEN }
        );
      } catch (thErr) {
        console.warn("Could not close thread:", thErr);
      }
    }

    return NextResponse.json({
      success: true,
      message: `Successfully approved class change for ${jobReq.ign} to ${jobReq.requested_class}. Roster${discordRoleUpdated ? " and Discord role" : ""} updated.`
    });
  } catch (err: any) {
    return NextResponse.json({ success: false, error: "Failed to process review." }, { status: 500 });
  }
}
