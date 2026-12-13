import { NextResponse } from "next/server";
import crypto from "crypto";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { isNonEmptyString, parseJsonObjectBody } from "@/src/lib/request-validation";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { postDiscordChannelMessage } from "@/src/lib/discord-rest";
import { supabase } from "@/src/lib/supabase";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import { validateAuctionItemForCategory } from "@/src/data/auction-catalog";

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
      return NextResponse.json({ success: false, error: "Database unconfigured." }, { status: 500 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: false,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, request);
    }

    const user = validatedSession.user;
    if (!user.ign) {
      return NextResponse.json({ success: false, error: "Invalid session." }, { status: 401 });
    }

    if (typeof (supabase as { rpc?: unknown }).rpc === "function" || process.env.NODE_ENV !== "test") {
      const clientSource = resolveRateLimitClientSource(request);
      const rateLimit = await enforceAuthRateLimit(supabase, [
        {
          scope: "member_auction_request_user",
          discriminator: `user:${user.id || user.discordId || user.ign}`,
          maxAttempts: 15,
          windowSeconds: 900,
          blockSeconds: 900
        },
        {
          scope: "member_auction_request_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 30,
          windowSeconds: 900,
          blockSeconds: 900
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(
          rateLimit,
          "Too many auction requests. Please wait 15 minutes before submitting more items."
        );
      }
    }

    const parsedBody = await parseJsonObjectBody(request);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const { category, itemName, quantity } = parsedBody.data;

    if (!isNonEmptyString(category, { maxLength: 32 }) || !isNonEmptyString(itemName, { maxLength: 128 })) {
      return NextResponse.json(
        { success: false, error: "Category and Item Name are required." },
        { status: 400 }
      );
    }

    const validCategories = ["Card", "Gear", "Relic", "Chest", "Material"];
    const matchedCategory = validCategories.find(
      (c) => c.toLowerCase() === category.trim().toLowerCase()
    );

    if (!matchedCategory) {
      return NextResponse.json(
        { success: false, error: "Invalid category. Must be Card, Gear, Relic, Chest, or Material." },
        { status: 400 }
      );
    }

    const cleanItem = itemName.trim();
    if (cleanItem.length < 2) {
      return NextResponse.json(
        { success: false, error: "Item name is too short." },
        { status: 400 }
      );
    }

    // Cross-validate the free-text item against the selected category (prevents e.g. a
    // Chest item being filed as a Relic, or a Ymir relic carrying a non PHY/Magic tier).
    const itemValidation = validateAuctionItemForCategory(matchedCategory, cleanItem);
    if (!itemValidation.ok) {
      return NextResponse.json({ success: false, error: itemValidation.error }, { status: 400 });
    }
    const canonicalItem = itemValidation.canonicalItem || cleanItem;

    let parsedQty = 1;
    if (quantity !== undefined && quantity !== null && quantity !== "") {
      if (typeof quantity === "number" && Number.isInteger(quantity)) {
        parsedQty = quantity;
      } else if (typeof quantity === "string" && /^\d+$/.test(quantity.trim())) {
        parsedQty = parseInt(quantity.trim(), 10);
      } else {
        return NextResponse.json(
          { success: false, error: "Invalid quantity." },
          { status: 400 }
        );
      }
    }
    const qty = Math.max(1, Math.min(5, parsedQty));

    // Construct unit records
    const now = Date.now();
    const nowIso = new Date().toISOString();
    const sheetTimestamp = new Date().toISOString().replace("T", " ").substring(0, 19);

    const callerGuildId = (validatedSession.member as any)?.guild_id || (validatedSession.user as any)?.guildId || null;
    const callerMemberId = (validatedSession.member as any)?.id || null;

    const unitsToInsert = [];
    for (let i = 1; i <= qty; i++) {
      const randomHex = crypto.randomBytes(3).toString("hex");
      const requestId = `web-${now}-${i}-${randomHex}`;
      const createdAt = new Date(now + (i - 1) * 1000).toISOString();

      unitsToInsert.push({
        request_id: requestId,
        guild_id: callerGuildId,
        member_id: callerMemberId,
        user_id: user.discordId ? String(user.discordId).trim() : null,
        ign: user.ign,
        category: matchedCategory,
        item: cleanItem,
        canonical_item: canonicalItem,
        unit_label: `${i}/${qty}`,
        status: "Pending",
        message_link: "",
        sheet_timestamp: sheetTimestamp,
        created_at: createdAt,
        updated_at: nowIso
      });
    }

    // Insert into Supabase
    const { error: insertErr } = await supabase
      .from("auction_requests")
      .insert(unitsToInsert);

    if (insertErr) {
      console.error("Supabase auction request insert error:", insertErr);
      return NextResponse.json(
        { success: false, error: "Failed to submit auction request" },
        { status: 500 }
      );
    }

    // Dispatch announcement to Discord #guild-auction
    if (DISCORD_BOT_TOKEN && GUILD_AUCTION_CHANNEL_ID) {
      try {
        const userMention = user.discordId ? `<@${user.discordId}>` : `**${user.ign}**`;
        await postDiscordChannelMessage(
          GUILD_AUCTION_CHANNEL_ID,
          {
            allowed_mentions: { parse: [] },
            embeds: [
              {
                title: "📦 New Auction Request (Web Portal)",
                description:
                  `**Member:** ${userMention} (\`${user.ign}\`)\n` +
                  `**Item:** **${cleanItem}** (${matchedCategory})\n` +
                  `**Requested:** \`${qty} unit(s)\`\n` +
                  `**Status:** Placed in auction queue (member priority ranking, then request time).`,
                color: 0xf59e0b, // Amber
                footer: {
                  text: "LUNARIS Guild Auction • Member Self-Service"
                },
                timestamp: nowIso
              }
            ]
          },
          { botToken: DISCORD_BOT_TOKEN }
        ).catch((discordErr) => {
          console.warn("Discord post announcement warning:", discordErr);
        });
      } catch (discordCatchErr) {
        console.warn("Discord fetch exception:", discordCatchErr);
      }
    }

    return NextResponse.json({
      success: true,
      message: `Successfully requested ${qty} unit(s) of ${cleanItem}.`,
      count: qty
    });
  } catch (error: any) {
    console.error("Error submitting auction request:", error);
    return NextResponse.json(
      { success: false, error: error?.message || "Failed to submit auction request" },
      { status: 500 }
    );
  }
}
