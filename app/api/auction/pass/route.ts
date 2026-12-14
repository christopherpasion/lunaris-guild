import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, isAtLeastAdmin, validateServerSession } from "@/src/lib/auth";
import { escapeIlikePattern, isExactCaseInsensitiveMatch } from "@/src/lib/auth-policy";
import { isNonEmptyString, isOptionalString, parseJsonObjectBody } from "@/src/lib/request-validation";
import { extractClientIp } from "@/src/lib/audit";
import { postDiscordChannelMessage } from "@/src/lib/discord-rest";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

const DISCORD_BOT_TOKEN = process.env.DISCORD_BOT_TOKEN || "";
const GUILD_AUCTION_CHANNEL_ID = process.env.GUILD_AUCTION_CHANNEL_ID || "1556068360784191588";

export async function POST(request: Request) {
  const originCheck = validateRequestOrigin(request);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Supabase client unconfigured" }, { status: 500 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: false,
      revalidateDiscord: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, request);
    }

    const sessionUser = validatedSession.user;

    if (!isAtLeastAdmin(sessionUser.role)) {
      return NextResponse.json(
        { success: false, error: "Forbidden: Only Admins and SuperAdmins can pass/skip auction bidders." },
        { status: 403 }
      );
    }

    const rawCallerGuildId =
      (validatedSession.member as any)?.guild_id ||
      (sessionUser as any).guildId ||
      (sessionUser as any).guild_id ||
      null;
    const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
    const callerGuildId =
      typeof rawCallerGuildId === "string" && UUID_REGEX.test(rawCallerGuildId.trim())
        ? rawCallerGuildId.trim()
        : null;

    const parsedBody = await parseJsonObjectBody(request);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;
    const { itemName, ign, category, requestId: rawRequestId, discordId: rawDiscordId } = body;

    if (
      !isNonEmptyString(itemName, { maxLength: 128 }) ||
      !isNonEmptyString(ign, { maxLength: 64 }) ||
      !isOptionalString(category, { maxLength: 32 }) ||
      !isOptionalString(rawRequestId, { maxLength: 128 }) ||
      !isOptionalString(rawDiscordId, { maxLength: 64 })
    ) {
      return NextResponse.json(
        { success: false, error: "Missing required fields: itemName and ign" },
        { status: 400 }
      );
    }

    if (!rawCallerGuildId) {
      return NextResponse.json(
        { success: false, error: "Missing authoritative guild context for auction pass" },
        { status: 403 }
      );
    }
    if (!callerGuildId) {
      return NextResponse.json(
        { success: false, error: "Invalid guild identifier" },
        { status: 400 }
      );
    }
    const normalizedGuildId = callerGuildId;

    let requestId: string = typeof rawRequestId === "string" ? rawRequestId.trim() : "";
    let discordId: string = typeof rawDiscordId === "string" ? rawDiscordId.trim() : "";

    const escapedItemName = escapeIlikePattern(itemName.trim());
    const escapedIgn = escapeIlikePattern(ign.trim());

    if (!requestId) {
      const { data: pendingRows } = await supabase
        .from("auction_requests")
        .select("request_id, member_id, user_id, ign, canonical_item, category")
        .eq("guild_id", normalizedGuildId)
        .ilike("canonical_item", escapedItemName)
        .ilike("ign", escapedIgn)
        .eq("status", "Pending")
        .order("created_at", { ascending: true })
        .limit(1);

      if (pendingRows && pendingRows.length > 0) {
        requestId = pendingRows[0].request_id;
        if (!discordId && pendingRows[0].user_id) {
          discordId = String(pendingRows[0].user_id);
        }
      } else {
        try {
          const memberTable: any = supabase.from("members");
          if (typeof memberTable?.select === "function") {
            let memQ = memberTable.select("id, ign, discord_id");
            if (typeof memQ?.eq === "function") memQ = memQ.eq("guild_id", normalizedGuildId);
            if (typeof memQ?.ilike === "function") memQ = memQ.ilike("ign", escapedIgn);
            if (typeof memQ?.limit === "function") memQ = memQ.limit(2);
            const memRes = typeof memQ?.maybeSingle === "function" ? await memQ.maybeSingle() : await memQ;
            const matchedMember = memRes?.data;
            if (
              matchedMember?.id &&
              (matchedMember.ign === undefined || isExactCaseInsensitiveMatch(matchedMember.ign, ign))
            ) {
              if (!discordId && matchedMember.discord_id) {
                discordId = String(matchedMember.discord_id);
              }
              const { data: memberPendingRows } = await supabase
                .from("auction_requests")
                .select("request_id, member_id, user_id, ign, canonical_item, category")
                .eq("guild_id", normalizedGuildId)
                .eq("member_id", matchedMember.id)
                .ilike("canonical_item", escapedItemName)
                .eq("status", "Pending")
                .order("created_at", { ascending: true })
                .limit(1);

              if (memberPendingRows && memberPendingRows.length > 0) {
                requestId = memberPendingRows[0].request_id;
                if (!discordId && memberPendingRows[0].user_id) {
                  discordId = String(memberPendingRows[0].user_id);
                }
              }
            }
          }
        } catch (aliasErr) {
          console.warn("Member-ID fallback lookup for pass request notice:", aliasErr);
        }
      }
    }

    if (!requestId) {
      return NextResponse.json(
        { success: false, error: `No pending request found for ${ign} - ${itemName}` },
        { status: 404 }
      );
    }

    if (typeof supabase.rpc !== "function") {
      return NextResponse.json(
        { success: false, error: "Database RPC unavailable" },
        { status: 503 }
      );
    }

    const clientIp = extractClientIp(request);
    const userAgent = request.headers.get("user-agent") || undefined;

    const { data: rpcResult, error: rpcError } = await supabase.rpc(
      "pass_auction_request_atomic",
      {
        p_guild_id: normalizedGuildId,
        p_request_id: requestId,
        p_actor_ign: sessionUser.ign,
        p_actor_role: sessionUser.role,
        p_expected_ign: ign.trim(),
        p_expected_item: itemName.trim(),
        p_remove_from_priority: Boolean(body.removeFromPriority),
        p_category: category ? String(category).trim() : null,
        p_client_ip: clientIp || null,
        p_user_agent: userAgent || null
      }
    );

    if (rpcError) {
      console.error("Pass auction request RPC error:", rpcError);
      return NextResponse.json(
        { success: false, error: rpcError.message || "Failed to process pass" },
        { status: 500 }
      );
    }

    if (!rpcResult || typeof rpcResult !== "object" || !("success" in rpcResult)) {
      return NextResponse.json(
        { success: false, error: "Invalid RPC response from pass_auction_request_atomic" },
        { status: 500 }
      );
    }

    if (!rpcResult.success) {
      const errCode = rpcResult.code;
      const status =
        errCode === "ALREADY_PROCESSED" ? 409 :
        errCode === "NOT_FOUND" ? 404 :
        (errCode === "FORBIDDEN_GUILD" || errCode === "MISSING_GUILD_CONTEXT" || errCode === "UNAUTHORIZED_GUILD") ? 403 :
        400;

      return NextResponse.json(
        {
          success: false,
          error: rpcResult.error || "Auction request is no longer pending."
        },
        { status }
      );
    }

    const passedPayload = {
      requestId: rpcResult.requestId || requestId,
      ign: rpcResult.ign || ign.trim(),
      itemName: rpcResult.itemName || itemName.trim(),
      category: rpcResult.category || category || "Gear",
      passedAt: rpcResult.passedAt || new Date().toISOString(),
      rotatedCount: typeof rpcResult.rotatedCount === "number" ? rpcResult.rotatedCount : 1,
      removedFromPriority: Boolean(rpcResult.removedFromPriority)
    };

    // Non-blocking Discord channel notice for queue transparency
    if (DISCORD_BOT_TOKEN && GUILD_AUCTION_CHANNEL_ID) {
      try {
        const mention =
          discordId && /^\d{17,20}$/.test(discordId) && !discordId.startsWith("88000")
            ? `<@${discordId}> (**${passedPayload.ign}**)`
            : `**${passedPayload.ign}**`;
        await postDiscordChannelMessage(
          GUILD_AUCTION_CHANNEL_ID,
          {
            embeds: [
              {
                title: "⏭️ Auction Pass / Skip",
                description:
                  `${mention} passed on **${passedPayload.itemName}**.\n` +
                  `All **${passedPayload.rotatedCount}** pending unit(s) were rotated to the bottom of the queue.`,
                color: 0xf59e0b,
                fields: [
                  { name: "Category", value: String(passedPayload.category), inline: true },
                  { name: "Processed By", value: String(sessionUser.ign), inline: true },
                  ...(passedPayload.removedFromPriority
                    ? [{ name: "Priority List", value: "Removed from category priority", inline: false }]
                    : [])
                ],
                footer: { text: "LUNARIS Guild Auction • Queue Rotation" },
                timestamp: new Date().toISOString()
              }
            ]
          },
          { botToken: DISCORD_BOT_TOKEN }
        );
      } catch (discordErr) {
        console.warn("Discord pass announcement non-fatal error:", discordErr);
      }
    }

    return NextResponse.json({
      success: true,
      passed: passedPayload
    });
  } catch (err: any) {
    console.error("Auction Pass API error:", err);
    return NextResponse.json(
      { success: false, error: err?.message || "Internal server error" },
      { status: 500 }
    );
  }
}
