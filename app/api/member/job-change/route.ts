import { NextResponse } from "next/server";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { escapeIlikePattern, resolveAuthenticatedMemberRecord } from "@/src/lib/auth-policy";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { parseJsonObjectBody } from "@/src/lib/request-validation";
import { supabase } from "@/src/lib/supabase";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import { CANONICAL_CLASS_NAMES, getClassBuildType, getClassRole, type ClassName } from "@/src/lib/class-names";
import {
  createDiscordThread,
  postDiscordChannelMessage
} from "@/src/lib/discord-rest";

export const dynamic = "force-dynamic";

const GUILD_ID = process.env.GUILD_ID || "1313387745241989181";
const DISCORD_BOT_TOKEN = process.env.DISCORD_BOT_TOKEN || "";
const CHANGE_JOB_IGN_CHANNEL_ID =
  process.env.CHANGE_JOB_IGN_CHANNEL_ID ||
  process.env.JOB_AND_NAME_CHANGE_CHANNEL_ID ||
  "1556069573168726096"; // #change-job-ign
const GUILD_MANAGEMENT_CHANNEL_ID =
  process.env.GUILD_MANAGEMENT_CHANNEL_ID || "1556057601622544415"; // #guild-management
const JOB_CHANGE_REVIEWER_ROLE_ID =
  process.env.JOB_CHANGE_REVIEWER_ROLE_ID || "1559808903665946634";

const VALID_CLASSES = new Set<string>(CANONICAL_CLASS_NAMES);

function isUltReason(reason: string): boolean {
  return /\b(ult|ultimate|ult\s*skill|ultimate\s*skill|for\s*ult|revert)\b/i.test(reason);
}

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
      return NextResponse.json({ success: false, error: "Invalid session" }, { status: 401 });
    }

    if (typeof (supabase as { rpc?: unknown }).rpc === "function" || process.env.NODE_ENV !== "test") {
      const clientSource = resolveRateLimitClientSource(req);
      const rateLimit = await enforceAuthRateLimit(supabase, [
        {
          scope: "member_job_change_user",
          discriminator: `user:${sessionUser.id || sessionUser.discordId || sessionUser.ign}`,
          maxAttempts: 15,
          windowSeconds: 900,
          blockSeconds: 900
        },
        {
          scope: "member_job_change_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 30,
          windowSeconds: 900,
          blockSeconds: 900
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(
          rateLimit,
          "Too many job change requests. Please wait 15 minutes before trying again."
        );
      }
    }

    const parsedBody = await parseJsonObjectBody(req);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const { requestedClass: rawRequestedClass, reason } = parsedBody.data;
    const requestedClass = typeof rawRequestedClass === "string" && rawRequestedClass.trim().toLowerCase() === "clown" ? "Bard" : rawRequestedClass;

    if (!requestedClass || typeof requestedClass !== "string" || !VALID_CLASSES.has(requestedClass)) {
      return NextResponse.json({ success: false, error: "Invalid Ragnarok Job Class specified." }, { status: 400 });
    }

    if (!reason || typeof reason !== "string" || reason.trim().length < 3 || reason.trim().length > 500) {
      return NextResponse.json({ success: false, error: "Please provide a valid reason (at least 3 characters)." }, { status: 400 });
    }

    const discordId = sessionUser.discordId;

    // Fetch current member record prioritizing immutable discordId (B01-F05)
    const memberLookup = await resolveAuthenticatedMemberRecord<{
      id: string;
      ign: string;
      main_class: string;
      discord_id?: string | null;
    }>({
      supabaseClient: supabase,
      selectColumns: "id, ign, main_class, discord_id",
      sessionUser
    });

    if (memberLookup.conflict || memberLookup.ambiguous) {
      return NextResponse.json(
        { success: false, error: "Access Denied: Member profile is bound to a conflicting identity." },
        { status: 403 }
      );
    }

    const member = memberLookup.member;
    if (memberLookup.error || !member) {
      return NextResponse.json({ success: false, error: "Member profile not found." }, { status: 404 });
    }

    const ign = typeof member.ign === "string" && member.ign.trim() ? member.ign.trim() : sessionUser.ign.trim();

    const currentClass = member.main_class;
    if (currentClass.toLowerCase() === requestedClass.toLowerCase()) {
      return NextResponse.json({ success: false, error: `You are already registered as a ${currentClass}.` }, { status: 400 });
    }

    const isUlt = isUltReason(reason);

    // CASE A: Instant Ult Skill Auto-Approval
    if (isUlt) {
      // 1. Update public.members with canonical role & build type
      const targetClass = requestedClass as ClassName;
      const targetRole = getClassRole(targetClass);
      const targetBuild = getClassBuildType(targetClass);

      await supabase
        .from("members")
        .update({
          main_class: targetClass,
          role: targetRole,
          build_type: targetBuild,
          has_ultimate: true,
          updated_at: new Date().toISOString()
        })
        .eq("id", member.id);

      // 2. Insert audit record in job_change_requests
      await supabase
        .from("job_change_requests")
        .insert({
          discord_id: discordId || member.discord_id || "",
          ign: ign,
          current_class: currentClass,
          requested_class: requestedClass,
          reason: reason.trim(),
          status: "auto_approved_ult",
          reviewed_by: "Automatic (temporary change requested)",
          reviewed_at: new Date().toISOString()
        });

      // 3. Audit Log to #guild-management
      if (DISCORD_BOT_TOKEN && GUILD_MANAGEMENT_CHANNEL_ID) {
        try {
          await postDiscordChannelMessage(
            GUILD_MANAGEMENT_CHANNEL_ID,
            {
              embeds: [
                {
                  title: `⚡ Ult Skill Job Change — ${ign}`,
                  description: `<@${discordId || member.discord_id}> (\`${ign}\`) switched class for Ultimate Skill usage.`,
                  color: 0xf59e0b,
                  fields: [
                    { name: "Previous Job", value: `\`${currentClass}\``, inline: true },
                    { name: "Active Job", value: `**\`${requestedClass}\`**`, inline: true },
                    { name: "Type", value: "⚡ `Ultimate Skill Usage`", inline: true },
                    { name: "Reason", value: `_${reason.trim()}_`, inline: false }
                  ],
                  timestamp: new Date().toISOString(),
                  footer: { text: "LUNARIS Guild Portal • Ultimate Skill Change" }
                }
              ]
            },
            { botToken: DISCORD_BOT_TOKEN }
          );
        } catch (logErr) {
          console.warn("Discord audit log notice:", logErr);
        }
      }

      return NextResponse.json({
        success: true,
        autoApproved: true,
        message: `Class changed to ${requestedClass} for temporary skill use.`
      });
    }

    // CASE B: Permanent Respec -> Enters Officer Approval Queue
    // Check if an existing pending request is already open (escaped literal ILIKE)
    const { data: existingPending } = await supabase
      .from("job_change_requests")
      .select("id, thread_id")
      .ilike("ign", escapeIlikePattern(ign))
      .eq("status", "pending")
      .limit(1)
      .maybeSingle();

    if (existingPending) {
      return NextResponse.json({
        success: false,
        error: "You already have an active class change request awaiting Officer review."
      }, { status: 409 });
    }

    // Interactive Action Row Buttons matching cogs/profile.py JobChangeThreadApprovalView
    const actionRowComponents = [
      {
        type: 1, // Action Row
        components: [
          {
            type: 2, // Button
            style: 3, // Success / Green
            label: "Approve Job Change",
            emoji: { name: "✅" },
            custom_id: "lunaris:job_change_approve"
          },
          {
            type: 2, // Button
            style: 2, // Secondary / Gray
            label: "Close & Discard Request",
            emoji: { name: "🔒" },
            custom_id: "lunaris:job_change_close"
          }
        ]
      }
    ];

    // 1. Open discussion thread in Discord #change-job-ign and post approval card inside it
    let threadId: string | null = null;
    if (DISCORD_BOT_TOKEN && CHANGE_JOB_IGN_CHANNEL_ID) {
      try {
        const threadName = `⚔️-job-${ign.slice(0, 15)}-${requestedClass.slice(0, 12)}`;
        const threadRes = await createDiscordThread(
          CHANGE_JOB_IGN_CHANNEL_ID,
          {
            name: threadName,
            auto_archive_duration: 1440,
            type: 12, // GUILD_PRIVATE_THREAD (suppresses channel broadcast, private to officers & applicant)
            invitable: false
          },
          { botToken: DISCORD_BOT_TOKEN }
        );

        if (threadRes.ok) {
          const threadData = await threadRes.json();
          threadId = threadData.id;

          // Post notification embed with interactive buttons INSIDE the thread
          if (threadId) {
            await postDiscordChannelMessage(
              threadId,
              {
                content: `<@&${JOB_CHANGE_REVIEWER_ROLE_ID}> <@${discordId || member.discord_id}>`,
                embeds: [
                  {
                    title: `⚔️ Class Respec Request — ${ign}`,
                    description: `**Applicant**: <@${discordId || member.discord_id}> (\`${ign}\`)\n**Requested Change**: \`${currentClass}\` ➔ **\`${requestedClass}\`**\n\n**Stated Reason**:\n> ${reason.trim()}\n\n💬 *Officers and applicant may discuss lineup and squad balance in this thread before approving or discarding.*`,
                    color: 0xf59e0b,
                    fields: [
                      { name: "Current Class", value: `\`${currentClass}\``, inline: true },
                      { name: "Requested Class", value: `**\`${requestedClass}\`**`, inline: true },
                      { name: "Status", value: "⏳ `Awaiting Officer Review`", inline: true }
                    ],
                    timestamp: new Date().toISOString(),
                    footer: { text: "LUNARIS Guild Management • Review in Guild Portal or Discord" }
                  }
                ],
                components: actionRowComponents
              },
              {
                botToken: DISCORD_BOT_TOKEN,
                allowedMentions: {
                  parse: ["users"],
                  roles: [JOB_CHANGE_REVIEWER_ROLE_ID]
                }
              }
            ).catch((err) => console.warn("Could not post inner thread card:", err));
          }
        }
      } catch (threadErr) {
        console.warn("Could not dispatch Discord thread:", threadErr);
      }
    }

    // 2. Insert into public.job_change_requests (Supabase)
    const { data: newReq, error: insertErr } = await supabase
      .from("job_change_requests")
      .insert({
        discord_id: discordId || member.discord_id || "",
        ign: ign,
        current_class: currentClass,
        requested_class: requestedClass,
        reason: reason.trim(),
        status: "pending",
        thread_id: threadId
      })
      .select()
      .single();

    if (insertErr) {
      console.error("Job change insert error:", insertErr);
      return NextResponse.json({ success: false, error: "Failed to create class change request." }, { status: 500 });
    }

    return NextResponse.json({
      success: true,
      autoApproved: false,
      message: `Your class respec request to ${requestedClass} has been submitted for Officer review.`,
      request: newReq
    });
  } catch (err: any) {
    console.error("Job change exception:", err);
    return NextResponse.json({ success: false, error: "Failed to submit class change request." }, { status: 500 });
  }
}
