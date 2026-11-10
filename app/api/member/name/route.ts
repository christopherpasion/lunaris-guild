import { NextResponse } from "next/server";
import { cookies } from "next/headers";
import {
  SESSION_COOKIE_NAME,
  buildSessionFailureResponse,
  createSessionToken,
  validateServerSession
} from "@/src/lib/auth";
import {
  escapeIlikePattern,
  isExactCaseInsensitiveMatch,
  isSecureCookieRequest,
  resolveAuthenticatedMemberRecord
} from "@/src/lib/auth-policy";
import { parseJsonObjectBody } from "@/src/lib/request-validation";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { supabase } from "@/src/lib/supabase";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import { logAuditEvent } from "@/src/lib/audit";
import {
  postDiscordChannelMessage,
  updateDiscordGuildMemberNickname
} from "@/src/lib/discord-rest";

export const dynamic = "force-dynamic";

const GUILD_ID = process.env.GUILD_ID || "1313387745241989181";
const DISCORD_BOT_TOKEN = process.env.DISCORD_BOT_TOKEN || "";
const GUILD_MANAGEMENT_CHANNEL_ID =
  process.env.GUILD_MANAGEMENT_CHANNEL_ID || "1556057601622544415";

export async function POST(req: Request) {
  const originCheck = validateRequestOrigin(req);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: false,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const sessionUser = validatedSession.user;
    if (!sessionUser.ign) {
      return NextResponse.json({ success: false, error: "Invalid session or unassigned character" }, { status: 401 });
    }

    if (typeof (supabase as { rpc?: unknown }).rpc === "function" || process.env.NODE_ENV !== "test") {
      const clientSource = resolveRateLimitClientSource(req);
      const rateLimit = await enforceAuthRateLimit(supabase, [
        {
          scope: "member_name_change_user",
          discriminator: `user:${sessionUser.id || sessionUser.discordId || sessionUser.ign}`,
          maxAttempts: 15,
          windowSeconds: 900,
          blockSeconds: 900
        },
        {
          scope: "member_name_change_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 30,
          windowSeconds: 900,
          blockSeconds: 900
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(
          rateLimit,
          "Too many character rename requests. Please wait 15 minutes before trying again."
        );
      }
    }

    const cookieStore = await cookies();

    const parsedBody = await parseJsonObjectBody(req);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const { newIgn } = parsedBody.data;

    if (!newIgn || typeof newIgn !== "string" || newIgn.trim().length < 2 || newIgn.trim().length > 32) {
      return NextResponse.json({ success: false, error: "New IGN must be between 2 and 32 characters." }, { status: 400 });
    }

    const oldIgn = sessionUser.ign.trim();
    const cleanNewIgn = newIgn.trim();

    if (oldIgn.toLowerCase() === cleanNewIgn.toLowerCase()) {
      return NextResponse.json({ success: false, error: `Character name is already set to ${cleanNewIgn}.` }, { status: 400 });
    }

    // 1. Check if cleanNewIgn is already registered by another member (escaped literal ILIKE + exact comparison)
    const { data: existing, error: existingErr } = await supabase
      .from("members")
      .select("id, ign")
      .ilike("ign", escapeIlikePattern(cleanNewIgn))
      .neq("ign", oldIgn)
      .limit(2)
      .maybeSingle();

    if (existingErr?.code === "PGRST116" || (existing && isExactCaseInsensitiveMatch(existing.ign, cleanNewIgn))) {
      return NextResponse.json({
        success: false,
        error: `The In-Game Name '${cleanNewIgn}' is already registered by another guild member.`
      }, { status: 409 });
    }

    // 2. Fetch current member record prioritizing immutable discordId (B01-F05)
    const memberLookup = await resolveAuthenticatedMemberRecord<{
      id: string;
      ign: string;
      previous_igns?: string[];
      discord_id?: string | null;
    }>({
      supabaseClient: supabase,
      selectColumns: "id, ign, previous_igns, discord_id",
      sessionUser
    });

    if (memberLookup.conflict || memberLookup.ambiguous) {
      return NextResponse.json(
        {
          success: false,
          error: "Access Denied: Member profile is bound to a conflicting identity."
        },
        { status: 403 }
      );
    }

    const currentMember = memberLookup.member;
    if (memberLookup.error || !currentMember) {
      return NextResponse.json({ success: false, error: "Member profile not found." }, { status: 404 });
    }

    const authoritativeOldIgn =
      typeof currentMember.ign === "string" && currentMember.ign.trim()
        ? currentMember.ign.trim()
        : oldIgn;

    const updatedPreviousIgns = Array.isArray(currentMember.previous_igns)
      ? [...currentMember.previous_igns, authoritativeOldIgn]
      : [authoritativeOldIgn];

    // 3. Update public.members
    const { error: memberUpdateErr } = await supabase
      .from("members")
      .update({
        ign: cleanNewIgn,
        previous_igns: updatedPreviousIgns,
        updated_at: new Date().toISOString()
      })
      .eq("id", currentMember.id);

    if (memberUpdateErr) {
      console.error("Member update error:", memberUpdateErr);
      return NextResponse.json({ success: false, error: "Failed to update member IGN record." }, { status: 500 });
    }

    // 4. Update public.web_accounts prioritizing immutable discord_id or account id
    const targetDiscordId = sessionUser.discordId || currentMember.discord_id;
    if (targetDiscordId) {
      await supabase
        .from("web_accounts")
        .update({
          ign: cleanNewIgn,
          previous_igns: updatedPreviousIgns,
          updated_at: new Date().toISOString()
        })
        .eq("discord_id", targetDiscordId);
    } else if (sessionUser.id) {
      await supabase
        .from("web_accounts")
        .update({
          ign: cleanNewIgn,
          previous_igns: updatedPreviousIgns,
          updated_at: new Date().toISOString()
        })
        .eq("id", sessionUser.id);
    } else {
      await supabase
        .from("web_accounts")
        .update({
          ign: cleanNewIgn,
          previous_igns: updatedPreviousIgns,
          updated_at: new Date().toISOString()
        })
        .ilike("ign", escapeIlikePattern(authoritativeOldIgn));
    }

    // 5. Safely Update Discord Nickname via Bot REST API
    let discordNickUpdated = false;
    if (DISCORD_BOT_TOKEN && GUILD_ID && targetDiscordId) {
      try {
        const patchRes = await updateDiscordGuildMemberNickname(
          GUILD_ID,
          targetDiscordId,
          cleanNewIgn,
          { botToken: DISCORD_BOT_TOKEN }
        );
        discordNickUpdated = patchRes.ok;
      } catch (nickErr) {
        console.warn("Discord nickname update notice (role hierarchy or permissions):", nickErr);
      }
    }

    // 7. Post Discord Audit Embed to #guild-management
    if (DISCORD_BOT_TOKEN && GUILD_MANAGEMENT_CHANNEL_ID) {
      try {
        await postDiscordChannelMessage(
          GUILD_MANAGEMENT_CHANNEL_ID,
          {
            embeds: [
              {
                title: "🏷️ Member Name Change (Web Self-Service)",
                description: `<@${targetDiscordId}> updated their In-Game Name via Member Portal.`,
                color: 0x3b82f6,
                fields: [
                  { name: "Previous IGN", value: `\`${authoritativeOldIgn}\``, inline: true },
                  { name: "New IGN", value: `**\`${cleanNewIgn}\`**`, inline: true },
                  { name: "Discord Nickname", value: discordNickUpdated ? "✅ Synchronized" : "—", inline: true }
                ],
                timestamp: new Date().toISOString(),
                footer: { text: "LUNARIS Member Management" }
              }
            ]
          },
          { botToken: DISCORD_BOT_TOKEN }
        );
      } catch (logErr) {
        console.warn("Discord audit log notice:", logErr);
      }
    }

    // 8. Log identity change to audit logs
    const auditRes = await logAuditEvent({
      category: "MEMBER",
      action: "IGN_CHANGE",
      actorIgn: authoritativeOldIgn,
      actorRole: sessionUser.role,
      targetName: cleanNewIgn,
      guildId: (validatedSession.member as any)?.guild_id || (sessionUser as any)?.guildId || (memberLookup.member as any)?.guild_id,
      mandatory: true,
      details: {
        oldIgn: authoritativeOldIgn,
        newIgn: cleanNewIgn,
        previousIgns: updatedPreviousIgns
      },
      request: req
    });
    if (auditRes && !auditRes.success) {
      console.warn(`[Audit Notice] IGN change recorded but audit log failed: ${auditRes.error}`);
    }

    // 9. Re-issue updated session token with new IGN
    const updatedUser = { ...sessionUser, ign: cleanNewIgn };
    const newSessionToken = createSessionToken(updatedUser);

    const response = NextResponse.json({
      success: true,
      message: `IGN successfully updated from '${authoritativeOldIgn}' to '${cleanNewIgn}'.`,
      ign: cleanNewIgn,
      previousIgns: updatedPreviousIgns
    });

    response.cookies.set(SESSION_COOKIE_NAME, newSessionToken, {
      httpOnly: true,
      secure: isSecureCookieRequest(req),
      sameSite: "lax",
      path: "/",
      maxAge: 14 * 24 * 60 * 60
    });

    return response;
  } catch (err: any) {
    console.error("Member name update exception:", err);
    return NextResponse.json({ success: false, error: "Failed to update IGN." }, { status: 500 });
  }
}
