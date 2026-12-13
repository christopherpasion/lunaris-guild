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

    // 0. Authorization check: Live-Revalidated Admin, SuperAdmin, or GodAdmin (TASK-AUCTION-AWARD-AUTH)
    const validatedSession = await validateServerSession({
      requireAdmin: false,
      revalidateDiscord: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, request);
    }

    const sessionUser = validatedSession.user;

    // Enforce permission hierarchy: GodAdmin, SuperAdmin, and Admin are allowed.
    // Raid Leaders (raid_leaders), Officers, and Members without website admin role are strictly forbidden.
    if (!isAtLeastAdmin(sessionUser.role)) {
      return NextResponse.json(
        { success: false, error: "Forbidden: Only Admins and SuperAdmins can execute loot awards." },
        { status: 403 }
      );
    }

    // Resolve authoritative caller guild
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

    // Tenant Isolation Gate: Every protected auction award must have an authoritative caller guild
    if (!rawCallerGuildId) {
      return NextResponse.json(
        { success: false, error: "Missing authoritative guild context for auction award" },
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

    // 1. Locate the exact pending auction request in Supabase if requestId not passed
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
        // Fallback for renamed members: resolve member_id from members and locate pending bid by member_id
        try {
          const memberTable: any = supabase.from("members");
          if (typeof memberTable?.select === "function") {
            let memQ = memberTable.select("id, ign, discord_id");
            if (typeof memQ?.eq === "function") {
              memQ = memQ.eq("guild_id", normalizedGuildId);
            }
            if (typeof memQ?.ilike === "function") {
              memQ = memQ.ilike("ign", escapedIgn);
            }
            if (typeof memQ?.limit === "function") {
              memQ = memQ.limit(2);
            }
            const memRes =
              typeof memQ?.maybeSingle === "function" ? await memQ.maybeSingle() : await memQ;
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
          console.warn("Member-ID fallback lookup for pending auction request notice:", aliasErr);
        }
      }
    }

    if (!requestId) {
      return NextResponse.json(
        { success: false, error: `No pending request found for ${ign} - ${itemName}` },
        { status: 404 }
      );
    }

    // If discordId still missing, attempt to resolve from members table
    if (!discordId) {
      try {
        const memberQuery = supabase.from("members");
        if (typeof memberQuery?.select === "function") {
          const selectFilter = memberQuery.select("discord_id, ign");
          const ilikeFilter =
            typeof (selectFilter as any)?.ilike === "function"
              ? (selectFilter as any).ilike("ign", escapedIgn)
              : selectFilter;
          const limitFilter =
            typeof (ilikeFilter as any)?.limit === "function"
              ? (ilikeFilter as any).limit(2)
              : ilikeFilter;
          const { data: memberRow } =
            typeof (limitFilter as any)?.maybeSingle === "function"
              ? await (limitFilter as any).maybeSingle()
              : await limitFilter;

          if (
            memberRow?.discord_id &&
            (memberRow.ign === undefined || isExactCaseInsensitiveMatch(memberRow.ign, ign))
          ) {
            discordId = memberRow.discord_id;
          }
        }
      } catch (err) {
        console.warn("Could not resolve discordId from members table:", err);
      }
    }

    // 2. ATOMIC AWARD MUTATION via Migration 12 Stored Procedure (B15-F04, B15-F14)
    // Enforces row locking, identity check, status verification, FIFO push-back,
    // priority removal, and audit logging in a single database transaction.
    if (typeof supabase.rpc !== "function") {
      return NextResponse.json(
        { success: false, error: "Database RPC unavailable" },
        { status: 503 }
      );
    }

    const clientIp = extractClientIp(request);
    const userAgent = request.headers.get("user-agent") || undefined;

    const { data: rpcResult, error: rpcError } = await supabase.rpc(
      "award_auction_request_atomic",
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
      console.error("Award auction request RPC error:", rpcError);
      return NextResponse.json(
        { success: false, error: rpcError.message || "Failed to process award" },
        { status: 500 }
      );
    }

    if (!rpcResult || typeof rpcResult !== "object" || !("success" in rpcResult)) {
      return NextResponse.json(
        { success: false, error: "Invalid RPC response from award_auction_request_atomic" },
        { status: 500 }
      );
    }

    if (!rpcResult.success) {
      const errCode = rpcResult.code;
      const status =
        errCode === "ALREADY_PROCESSED" ? 409 :
        errCode === "NOT_FOUND" ? 404 :
        (errCode === "FORBIDDEN_GUILD" || errCode === "MISSING_GUILD_CONTEXT" || errCode === "UNAUTHORIZED_GUILD") ? 403 :
        (errCode === "IGN_MISMATCH" || errCode === "ITEM_MISMATCH") ? 400 : 400;

      return NextResponse.json(
        {
          success: false,
          error: rpcResult.error || "Auction request is no longer pending or was already awarded."
        },
        { status }
      );
    }

    const awardedPayload = {
      requestId: rpcResult.requestId || requestId,
      ign: rpcResult.ign || ign,
      itemName: rpcResult.itemName || itemName,
      category: rpcResult.category || category,
      awardedAt: rpcResult.awardedAt || new Date().toISOString(),
      remainingCount: typeof rpcResult.remainingCount === "number" ? rpcResult.remainingCount : 0,
      rotatedToBottom: Boolean(rpcResult.rotatedToBottom),
      removedFromPriority: Boolean(rpcResult.removedFromPriority)
    };

    if (!discordId && rpcResult.userId) {
      discordId = String(rpcResult.userId);
    }

    // 3. Find the NEXT person in line for this item in Supabase (priority-aware + FIFO tie-breaker)
    let nextBidder: { ign: string; discordId?: string } | null = null;
    try {
      const CANONICAL_LUNARIS_GUILD_ID = "0ffee6ae-2ae3-49bf-a826-bd6844e04cf0";
      let pendingQuery: any = supabase
        .from("auction_requests")
        .select("ign, user_id, member_id, category, created_at");
      if (normalizedGuildId === CANONICAL_LUNARIS_GUILD_ID && typeof pendingQuery?.or === "function") {
        pendingQuery = pendingQuery.or(`guild_id.eq.${normalizedGuildId},guild_id.is.null`);
      } else {
        pendingQuery = pendingQuery.eq("guild_id", normalizedGuildId);
      }

      const { data: nextRows } = await pendingQuery
        .ilike("canonical_item", escapedItemName)
        .eq("status", "Pending")
        .order("created_at", { ascending: true })
        .limit(50);

      if (nextRows && nextRows.length > 0) {
        let chosenRow = nextRows[0];

        if (nextRows.length > 1) {
          const rawCat = String(awardedPayload.category || nextRows[0].category || "").trim().toLowerCase();
          const normCat: "Card" | "Relic" | "Gear" | "Chest" | "Material" | null =
            rawCat === "card" || rawCat === "cards"
              ? "Card"
              : rawCat === "relic" || rawCat === "relics"
                ? "Relic"
                : rawCat === "gear" || rawCat === "gears"
                  ? "Gear"
                  : rawCat === "chest" || rawCat === "chests"
                    ? "Chest"
                    : rawCat === "material" || rawCat === "materials"
                      ? "Material"
                      : null;

          if (normCat) {
            try {
              const settingsTable: any = supabase.from("guild_settings");
              const settingRes =
                typeof settingsTable?.select === "function"
                  ? await settingsTable.select("value").eq("key", "auction_priority_categories").maybeSingle()
                  : null;
              const rawVal = settingRes?.data?.value;
              const parsedPrio =
                typeof rawVal === "string" ? JSON.parse(rawVal) : rawVal && typeof rawVal === "object" ? rawVal : null;
              const catList: string[] = Array.isArray(parsedPrio?.[normCat]) ? parsedPrio[normCat] : [];

              if (catList.length > 0) {
                const aliasGroupMap = new Map<string, string[]>();
                try {
                  const memTable: any = supabase.from("members");
                  if (typeof memTable?.select === "function") {
                    let mQ = memTable.select("ign, previous_igns");
                    if (typeof mQ?.eq === "function") {
                      mQ = mQ.eq("status", "Active");
                    }
                    if (normalizedGuildId === CANONICAL_LUNARIS_GUILD_ID && typeof mQ?.or === "function") {
                      mQ = mQ.or(`guild_id.eq.${normalizedGuildId},guild_id.is.null`);
                    } else if (typeof mQ?.eq === "function") {
                      mQ = mQ.eq("guild_id", normalizedGuildId);
                    }
                    const memRes = typeof mQ?.then === "function" ? await mQ : null;
                    for (const m of Array.isArray(memRes?.data) ? memRes.data : []) {
                      const names: string[] = [];
                      if (typeof m?.ign === "string" && m.ign.trim()) {
                        names.push(m.ign.trim().toLowerCase());
                      }
                      if (Array.isArray(m?.previous_igns)) {
                        for (const p of m.previous_igns) {
                          if (typeof p === "string" && p.trim()) {
                            names.push(p.trim().toLowerCase());
                          }
                        }
                      }
                      for (const n of names) {
                        aliasGroupMap.set(n, names);
                      }
                    }
                  }
                } catch {
                  // Optional alias enrichment is non-fatal
                }

                const prioMap = new Map<string, number>();
                catList.forEach((pIgn, idx) => {
                  if (typeof pIgn === "string" && pIgn.trim()) {
                    const lower = pIgn.trim().toLowerCase();
                    if (!prioMap.has(lower)) prioMap.set(lower, idx);
                    for (const alias of aliasGroupMap.get(lower) || []) {
                      if (!prioMap.has(alias)) prioMap.set(alias, idx);
                    }
                  }
                });

                const ranked = nextRows.map((row: any, fifoIdx: number) => {
                  const rowIgnLower = String(row?.ign || "").trim().toLowerCase();
                  const rank = prioMap.has(rowIgnLower) ? prioMap.get(rowIgnLower)! : Number.MAX_SAFE_INTEGER;
                  return { row, rank, fifoIdx };
                });
                ranked.sort((a: any, b: any) => (a.rank !== b.rank ? a.rank - b.rank : a.fifoIdx - b.fifoIdx));
                chosenRow = ranked[0].row;
              }
            } catch {
              // Fall back to FIFO order if guild_settings is unavailable or mocked without priority
            }
          }
        }

        const nextIgn = chosenRow.ign;
        let nextUid = chosenRow.user_id ? String(chosenRow.user_id) : "";
        if (!nextUid && nextIgn) {
          const { data: mRow } = await supabase
            .from("members")
            .select("discord_id, ign")
            .ilike("ign", escapeIlikePattern(String(nextIgn).trim()))
            .limit(2)
            .maybeSingle();
          if (
            mRow?.discord_id &&
            (mRow.ign === undefined || isExactCaseInsensitiveMatch(mRow.ign, nextIgn))
          ) {
            nextUid = mRow.discord_id;
          }
        }
        nextBidder = { ign: nextIgn, discordId: nextUid || undefined };
      }
    } catch (nextErr) {
      console.warn("Failed to query next bidder:", nextErr);
    }

    // 4. Post-Commit Discord Announcement via Bot REST API (Idempotent)
    let discordNotified = false;
    if (DISCORD_BOT_TOKEN) {
      try {
        const winnerMention = discordId ? `<@${discordId}>` : `**${ign}**`;
        const winnerDisplay = `${winnerMention} (\`${ign}\`)`;

        const embedFields: Array<{ name: string; value: string; inline?: boolean }> = [
          { name: "🏆 Winner", value: winnerDisplay, inline: true },
          { name: "📦 Item", value: `**${itemName}**`, inline: true },
          { name: "🏷️ Category", value: awardedPayload.category || "Loot", inline: true },
          { name: "📊 Quantity", value: "1 Unit Awarded", inline: true }
        ];

        if (awardedPayload.remainingCount > 0) {
          embedFields.push({
            name: "🔄 Round-Robin Rotation",
            value: `${winnerMention} has **${awardedPayload.remainingCount}** remaining unit(s) requested and was moved to the end of the queue for the next cycle.`,
            inline: false
          });
        }

        // Announcement Embed
        const embedPayload = {
          allowed_mentions: { parse: [] as string[] },
          embeds: [
            {
              title: "🎉 Auction Loot Awarded!",
              description: `**1 unit of ${itemName}** was awarded through the guild portal.`,
              color: 0x10b981, // Emerald Green
              fields: embedFields,
              footer: {
                text: "LUNARIS Guild Auction • Item Distribution Ledger"
              },
              timestamp: awardedPayload.awardedAt
            }
          ]
        };

        const postRes = await postDiscordChannelMessage(
          GUILD_AUCTION_CHANNEL_ID,
          embedPayload,
          { botToken: DISCORD_BOT_TOKEN }
        );

        if (postRes.ok) {
          discordNotified = true;

          // Queue Notification if someone else is now next in line
          if (nextBidder && nextBidder.ign.toLowerCase() !== ign.toLowerCase()) {
            const nextMention = nextBidder.discordId ? `<@${nextBidder.discordId}>` : `**${nextBidder.ign}**`;
            const advancePayload = {
              content: nextBidder.discordId ? `<@${nextBidder.discordId}>` : undefined,
              allowed_mentions: {
                parse: [] as string[],
                users: nextBidder.discordId ? [nextBidder.discordId] : []
              },
              embeds: [
                {
                  title: "📢 Auction Update: You are next in line!",
                  description: `${nextMention} (\`${nextBidder.ign}\`), you are now **first in line** for **${itemName}**!\nPrepare your resources for the drop.`,
                  color: 0x3b82f6, // Blue
                  footer: {
                    text: "LUNARIS Guild Auction • Priority Update"
                  },
                  timestamp: awardedPayload.awardedAt
                }
              ]
            };

            await postDiscordChannelMessage(
              GUILD_AUCTION_CHANNEL_ID,
              advancePayload,
              { botToken: DISCORD_BOT_TOKEN }
            );
          }
        } else {
          console.warn("Discord message post returned non-OK:", postRes.status, await postRes.text());
        }
      } catch (dcErr) {
        console.warn("Failed to dispatch Discord announcement:", dcErr);
      }
    }

    return NextResponse.json({
      success: true,
      awarded: awardedPayload,
      nextBidder,
      discordNotified
    });
  } catch (error: any) {
    console.error("Auction award route error:", error);
    return NextResponse.json(
      { success: false, error: "Failed to process award" },
      { status: 500 }
    );
  }
}
