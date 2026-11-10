import { NextResponse } from "next/server";
import {
  buildSessionFailureResponse,
  invalidateGuildRevalidationCache,
  isGodAdminAccount,
  normalizeRoleOverride,
  recordAccountSessionVersionFloor,
  validateServerSession,
  PortalRole,
  PortalRoleSource
} from "@/src/lib/auth";
import { supabase } from "@/src/lib/supabase";
import { logAuditEvent } from "@/src/lib/audit";
import { parseJsonObjectBody } from "@/src/lib/request-validation";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

function isValidSnowflake(raw: unknown): raw is string {
  if (typeof raw !== "string") return false;
  const clean = raw.trim();
  return /^\d{5,22}$/.test(clean) && !clean.startsWith("88000");
}

export async function GET(request: Request) {
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
    }

    const session = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!session.ok || !session.user) {
      return buildSessionFailureResponse(session, request);
    }

    // Enforce SuperAdmin/GodAdmin check server-side
    const isGodAdmin = isGodAdminAccount(session.account || session.user);
    const isSuperAdmin = session.user.role === "superadmin" || isGodAdmin;
    if (!isSuperAdmin) {
      return NextResponse.json(
        { success: false, error: "Access Denied: Only SuperAdmins can access administrator management." },
        { status: 403 }
      );
    }

    const callerGuildId =
      (session.member && typeof (session.member as any).guild_id === "string" && (session.member as any).guild_id.trim()) ||
      (typeof session.user.guildId === "string" && session.user.guildId.trim()) ||
      "";

    // 1. Fetch web accounts
    const { data: accounts, error: accErr } = await supabase
      .from("web_accounts")
      .select(
        "id, username, ign, discord_name, discord_id, member_id, role, role_override, role_override_by, role_override_at, created_at, last_login_at, session_version"
      )
      .order("created_at", { ascending: true });

    if (accErr) {
      console.error("GET /api/admin/roles error:", accErr);
      return NextResponse.json({ success: false, error: "Failed to load accounts" }, { status: 500 });
    }

    // 2. Fetch guild-scoped members to correlate strict Discord identity and find unregistered active roster members
    const { data: rawMembers } = await supabase
      .from("members")
      .select("id, ign, discord_id, discord_name, main_class, rank, status, guild_id");

    const scopedMembers = (rawMembers || []).filter((m: any) => {
      if (!callerGuildId || !m?.guild_id) return true;
      return String(m.guild_id).trim() === callerGuildId;
    });

    const memberById = new Map<string, any>();
    const memberByDiscord = new Map<string, any>();
    const activeMemberByIgn = new Map<string, any>();

    for (const m of scopedMembers) {
      if (m.id) {
        memberById.set(String(m.id).trim(), m);
      }
      if (typeof m.discord_id === "string" && m.discord_id.trim()) {
        const cleanDid = m.discord_id.trim();
        const existing = memberByDiscord.get(cleanDid);
        if (!existing || (m.status === "Active" && existing.status !== "Active")) {
          memberByDiscord.set(cleanDid, m);
        }
      }
      if (typeof m.ign === "string" && m.ign.trim() && m.status === "Active") {
        activeMemberByIgn.set(m.ign.trim().toLowerCase(), m);
      }
    }

    const registeredDiscordIds = new Set<string>();
    const registeredMemberIds = new Set<string>();

    // 3. Format response: GodAdmin is presented as SuperAdmin with isOwner flag
    const formattedAccounts = (accounts || []).map((acc: any) => {
      const isOwner = isGodAdminAccount(acc);
      const cleanAccDiscordId = typeof acc.discord_id === "string" ? acc.discord_id.trim() : "";
      const cleanAccMemberId = typeof acc.member_id === "string" ? acc.member_id.trim() : "";

      if (cleanAccDiscordId) {
        registeredDiscordIds.add(cleanAccDiscordId);
      }

      // Match STRICTLY by immutable discord_id (or FK member_id when discord_id matches) — never mask mismatches via IGN
      const byDiscord = cleanAccDiscordId ? memberByDiscord.get(cleanAccDiscordId) || null : null;
      const byFk = !byDiscord && cleanAccMemberId ? memberById.get(cleanAccMemberId) || null : null;
      const linkedMember =
        byDiscord ||
        (byFk && typeof byFk.discord_id === "string" && byFk.discord_id.trim() === cleanAccDiscordId ? byFk : null);

      if (linkedMember?.id) {
        registeredMemberIds.add(String(linkedMember.id).trim());
      }

      let identityMismatch: {
        memberId: string;
        memberIgn: string;
        memberDiscordId: string;
      } | null = null;

      if (!isOwner && !linkedMember && typeof acc.ign === "string" && acc.ign.trim()) {
        const ignCandidate = activeMemberByIgn.get(acc.ign.trim().toLowerCase());
        const candDid =
          ignCandidate && typeof ignCandidate.discord_id === "string"
            ? ignCandidate.discord_id.trim()
            : "";
        if (ignCandidate && candDid && candDid !== cleanAccDiscordId) {
          identityMismatch = {
            memberId: String(ignCandidate.id),
            memberIgn: String(ignCandidate.ign),
            memberDiscordId: candDid
          };
        }
      }

      const roleOverride = normalizeRoleOverride(acc.role_override);
      let visibleRole: PortalRole;
      let roleSource: PortalRoleSource;

      if (isOwner) {
        visibleRole = "superadmin";
        roleSource = "owner";
      } else if (acc.role === "superadmin") {
        visibleRole = "superadmin";
        roleSource = "superadmin";
      } else if (roleOverride === "admin") {
        visibleRole = "admin";
        roleSource = "manual_admin";
      } else if (roleOverride === "member") {
        visibleRole = "member";
        roleSource = "manual_revoked";
      } else if (acc.role === "admin") {
        visibleRole = "admin";
        roleSource = "discord_officer";
      } else {
        visibleRole = "member";
        roleSource = "roster_member";
      }

      return {
        id: acc.id,
        username: acc.username,
        ign: acc.ign || linkedMember?.ign || "",
        discordName: acc.discord_name || linkedMember?.discord_name || "",
        discordId: cleanAccDiscordId,
        role: visibleRole,
        roleOverride,
        roleOverrideBy: acc.role_override_by || null,
        roleOverrideAt: acc.role_override_at || null,
        roleSource,
        isOwner,
        hasSignedIn: Boolean(acc.last_login_at),
        rosterLinked: Boolean(linkedMember),
        identityMismatch,
        memberClass: linkedMember?.main_class || null,
        memberStatus: linkedMember?.status || null,
        createdAt: acc.created_at,
        lastLoginAt: acc.last_login_at || null
      };
    });

    // 4. Collect Active guild roster members who have not yet registered/signed into public.web_accounts
    const unregisteredMembers = scopedMembers
      .filter((m: any) => {
        if (m.status !== "Active") return false;
        const mId = m.id ? String(m.id).trim() : "";
        const mDid = typeof m.discord_id === "string" ? m.discord_id.trim() : "";
        if (mId && registeredMemberIds.has(mId)) return false;
        if (mDid && registeredDiscordIds.has(mDid)) return false;
        return true;
      })
      .map((m: any) => ({
        memberId: String(m.id),
        ign: String(m.ign || ""),
        discordId: typeof m.discord_id === "string" ? m.discord_id.trim() : "",
        discordName: typeof m.discord_name === "string" ? m.discord_name.trim() : "",
        memberClass: m.main_class || null,
        memberRank: m.rank || "Member",
        memberStatus: m.status || "Active"
      }))
      .sort((a, b) => a.ign.localeCompare(b.ign));

    const activeRosterTotal = scopedMembers.filter((m: any) => m.status === "Active").length;
    const superAdminsCount = formattedAccounts.filter((a) => a.role === "superadmin").length;
    const adminsCount = formattedAccounts.filter((a) => a.role === "admin").length;
    const membersCount = formattedAccounts.filter((a) => a.role === "member").length;
    const mismatchCount = formattedAccounts.filter((a) => Boolean(a.identityMismatch)).length;
    const preAppointedPending = formattedAccounts.filter((a) => !a.hasSignedIn).length;

    return NextResponse.json({
      success: true,
      accounts: formattedAccounts,
      unregisteredMembers,
      summary: {
        superAdmins: superAdminsCount,
        admins: adminsCount,
        members: membersCount,
        totalAccounts: formattedAccounts.length,
        preAppointedPending,
        activeRosterTotal,
        activeRosterRegistered: Math.max(0, activeRosterTotal - unregisteredMembers.length),
        notSignedInCount: unregisteredMembers.length,
        mismatchCount
      }
    });
  } catch (err: any) {
    console.error("GET /api/admin/roles error:", err);
    return NextResponse.json({ success: false, error: "Internal server error" }, { status: 500 });
  }
}

export async function POST(request: Request) {
  const originCheck = validateRequestOrigin(request);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
    }

    const session = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!session.ok || !session.user) {
      return buildSessionFailureResponse(session, request);
    }

    // Enforce SuperAdmin/GodAdmin check server-side
    const isCallerGodAdmin = isGodAdminAccount(session.account || session.user);
    const isCallerSuperAdmin = session.user.role === "superadmin" || isCallerGodAdmin;
    if (!isCallerSuperAdmin) {
      return NextResponse.json(
        { success: false, error: "Access Denied: Only SuperAdmins can modify administrator privileges." },
        { status: 403 }
      );
    }

    const parsedBody = await parseJsonObjectBody(request);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }

    const { targetAccountId, targetMemberId, newRole } = parsedBody.data;
    const hasAccountId = typeof targetAccountId === "string" && Boolean(targetAccountId.trim());
    const hasMemberId = typeof targetMemberId === "string" && Boolean(targetMemberId.trim());

    if (!hasAccountId && !hasMemberId) {
      return NextResponse.json(
        { success: false, error: "targetAccountId or targetMemberId is required" },
        { status: 400 }
      );
    }

    const VALID_ACTIONS = ["superadmin", "admin", "member", "discord_sync"];
    if (typeof newRole !== "string" || !VALID_ACTIONS.includes(newRole)) {
      return NextResponse.json(
        { success: false, error: "newRole must be 'superadmin', 'admin', 'member', or 'discord_sync'" },
        { status: 400 }
      );
    }

    // Only GodAdmin can appoint SuperAdmins
    if (newRole === "superadmin" && !isCallerGodAdmin) {
      return NextResponse.json(
        { success: false, error: "Access Denied: Only the system owner can appoint SuperAdmins." },
        { status: 403 }
      );
    }

    const nowIso = new Date().toISOString();

    // Flow B: Pre-Appointing an Active Roster Member Before Their First Web Login
    if (!hasAccountId && hasMemberId) {
      if (newRole !== "admin" && newRole !== "superadmin") {
        return NextResponse.json(
          { success: false, error: "Pre-appointment only supports 'admin' or 'superadmin'." },
          { status: 400 }
        );
      }

      const cleanMemberId = (targetMemberId as string).trim();
      const { data: rosterMember, error: memberErr } = await supabase
        .from("members")
        .select("id, ign, discord_id, discord_name, status, guild_id")
        .eq("id", cleanMemberId)
        .maybeSingle();

      if (memberErr || !rosterMember) {
        return NextResponse.json({ success: false, error: "Target roster member not found." }, { status: 404 });
      }

      const callerGuildId =
        (session.member && typeof (session.member as any).guild_id === "string" && (session.member as any).guild_id.trim()) ||
        (typeof session.user.guildId === "string" && session.user.guildId.trim()) ||
        "";
      if (callerGuildId && rosterMember.guild_id && String(rosterMember.guild_id).trim() !== callerGuildId) {
        return NextResponse.json(
          { success: false, error: "Access Denied: Cross-guild pre-appointment is not allowed." },
          { status: 403 }
        );
      }

      if (rosterMember.status !== "Active") {
        return NextResponse.json(
          { success: false, error: "Only Active guild roster members can be pre-appointed." },
          { status: 400 }
        );
      }

      if (!isValidSnowflake(rosterMember.discord_id)) {
        return NextResponse.json(
          {
            success: false,
            error: "This member does not have a mapped Discord ID yet. Run /roster map first."
          },
          { status: 400 }
        );
      }

      const cleanDiscordId = rosterMember.discord_id.trim();
      const cleanIgn = String(rosterMember.ign || "").trim();

      // Check if they concurrently created an account for this discord_id
      const { data: existingAcc } = await supabase
        .from("web_accounts")
        .select("id, username, ign, discord_id, role, role_override, session_version")
        .eq("discord_id", cleanDiscordId)
        .maybeSingle();

      if (existingAcc) {
        if (isGodAdminAccount(existingAcc)) {
          return NextResponse.json(
            { success: false, error: "Cannot modify system owner permissions or privileges." },
            { status: 400 }
          );
        }
        if (existingAcc.role === "superadmin" && !isCallerGodAdmin) {
          return NextResponse.json(
            { success: false, error: "Access Denied: Only the system owner can modify SuperAdmin privileges." },
            { status: 403 }
          );
        }

        const nextSessionVersion = (existingAcc.session_version || 1) + 1;
        const nextOverride = newRole === "admin" ? "admin" : null;
        const { error: upgradeErr } = await supabase
          .from("web_accounts")
          .update({
            member_id: rosterMember.id,
            role: newRole,
            role_override: nextOverride,
            role_override_by: session.user.ign,
            role_override_at: nowIso,
            session_version: nextSessionVersion,
            revoked_jtis: []
          })
          .eq("id", existingAcc.id);

        if (upgradeErr) {
          console.error("Pre-appointment existing account upgrade error:", upgradeErr);
          return NextResponse.json({ success: false, error: "Failed to update role in database" }, { status: 500 });
        }

        recordAccountSessionVersionFloor({
          accountId: existingAcc.id,
          discordId: cleanDiscordId,
          minSessionVersion: nextSessionVersion
        });
        invalidateGuildRevalidationCache(cleanDiscordId);

        await logAuditEvent({
          category: "SECURITY",
          action: "ROLE_CHANGE",
          actorIgn: session.user.ign,
          actorRole: "superadmin",
          targetName: cleanIgn || existingAcc.username,
          details: {
            targetAccountId: existingAcc.id,
            previousRole: existingAcc.role,
            newRole,
            roleOverride: nextOverride,
            sessionVersion: nextSessionVersion
          },
          request
        });

        return NextResponse.json({
          success: true,
          preProvisioned: false,
          message: `${cleanIgn} appointed as ${newRole}.`,
          targetAccountId: existingAcc.id,
          newRole
        });
      }

      const baseUsername =
        cleanIgn.toLowerCase().replace(/[^a-z0-9_]/g, "") || `user_${cleanDiscordId.slice(-4)}`;
      let candidateUsername = baseUsername;

      const { data: collidingUser } = await supabase
        .from("web_accounts")
        .select("id")
        .eq("username", candidateUsername)
        .maybeSingle();

      if (collidingUser) {
        candidateUsername = `${baseUsername}_${cleanDiscordId.slice(-6)}`;
      }

      const nextOverride = newRole === "admin" ? "admin" : null;
      const { data: insertedAcc, error: insertErr } = await supabase
        .from("web_accounts")
        .insert({
          username: candidateUsername,
          ign: cleanIgn,
          discord_id: cleanDiscordId,
          discord_name:
            typeof rosterMember.discord_name === "string" && rosterMember.discord_name.trim()
              ? rosterMember.discord_name.trim()
              : null,
          member_id: rosterMember.id,
          password_hash: null,
          role: newRole,
          role_override: nextOverride,
          role_override_by: session.user.ign,
          role_override_at: nowIso,
          last_login_at: null
        })
        .select("id, username, session_version")
        .single();

      if (insertErr || !insertedAcc) {
        console.error("Pre-appointment insert error:", insertErr);
        return NextResponse.json(
          { success: false, error: "Failed to pre-appoint member account." },
          { status: 500 }
        );
      }

      await logAuditEvent({
        category: "SECURITY",
        action: "ROLE_PREPROVISION",
        actorIgn: session.user.ign,
        actorRole: "superadmin",
        targetName: cleanIgn,
        details: {
          targetAccountId: insertedAcc.id,
          targetMemberId: rosterMember.id,
          targetUsername: insertedAcc.username,
          discordId: cleanDiscordId,
          newRole,
          roleOverride: nextOverride
        },
        request
      });

      return NextResponse.json({
        success: true,
        preProvisioned: true,
        message: `${cleanIgn} pre-appointed as ${newRole}. Their role will activate automatically on first sign-in.`,
        targetAccountId: insertedAcc.id,
        newRole
      });
    }

    // Flow A: Modify Existing web_accounts Row
    const cleanTargetId = (targetAccountId as string).trim();
    const { data: targetAccount, error: fetchErr } = await supabase
      .from("web_accounts")
      .select("id, username, ign, discord_id, role, role_override, session_version")
      .eq("id", cleanTargetId)
      .maybeSingle();

    if (fetchErr || !targetAccount) {
      return NextResponse.json({ success: false, error: "Target account not found" }, { status: 404 });
    }

    // Prevent modifying GodAdmin account
    if (isGodAdminAccount(targetAccount)) {
      return NextResponse.json(
        { success: false, error: "Cannot modify system owner permissions or privileges." },
        { status: 400 }
      );
    }

    // Only GodAdmin can modify or demote an existing SuperAdmin
    if (targetAccount.role === "superadmin" && !isCallerGodAdmin) {
      return NextResponse.json(
        { success: false, error: "Access Denied: Only the system owner can modify SuperAdmin privileges." },
        { status: 403 }
      );
    }

    const previousRole = targetAccount.role || "member";
    const previousOverride = normalizeRoleOverride(targetAccount.role_override);

    let dbRole: PortalRole;
    let nextOverride: "admin" | "member" | null;
    let overrideBy: string | null = session.user.ign;
    let overrideAt: string | null = nowIso;

    if (newRole === "superadmin") {
      dbRole = "superadmin";
      nextOverride = null;
    } else if (newRole === "admin") {
      dbRole = "admin";
      nextOverride = "admin";
    } else if (newRole === "member") {
      dbRole = "member";
      nextOverride = "member";
    } else {
      // newRole === "discord_sync"
      dbRole = "member";
      nextOverride = null;
      overrideBy = null;
      overrideAt = null;
    }

    if (previousRole === dbRole && previousOverride === nextOverride) {
      return NextResponse.json({ success: true, message: "Account already has this role configuration." });
    }

    const nextSessionVersion = (targetAccount.session_version || 1) + 1;
    const { error: updateErr } = await supabase
      .from("web_accounts")
      .update({
        role: dbRole,
        role_override: nextOverride,
        role_override_by: overrideBy,
        role_override_at: overrideAt,
        session_version: nextSessionVersion,
        revoked_jtis: []
      })
      .eq("id", cleanTargetId);

    if (updateErr) {
      console.error("Role update error:", updateErr);
      return NextResponse.json({ success: false, error: "Failed to update role in database" }, { status: 500 });
    }

    recordAccountSessionVersionFloor({
      accountId: targetAccount.id,
      discordId: targetAccount.discord_id,
      minSessionVersion: nextSessionVersion
    });
    invalidateGuildRevalidationCache(targetAccount.discord_id);

    await logAuditEvent({
      category: "SECURITY",
      action: "ROLE_CHANGE",
      actorIgn: session.user.ign,
      actorRole: "superadmin",
      targetName: targetAccount.ign || targetAccount.username,
      details: {
        targetAccountId: targetAccount.id,
        targetUsername: targetAccount.username,
        previousRole,
        previousOverride,
        newRole: dbRole,
        requestedAction: newRole,
        roleOverride: nextOverride,
        sessionVersion: nextSessionVersion
      },
      request
    });

    return NextResponse.json({
      success: true,
      message:
        newRole === "discord_sync"
          ? "Account reset to live Discord role synchronization."
          : `Account role updated from ${previousRole} to ${dbRole}.`,
      targetAccountId: targetAccount.id,
      newRole: dbRole,
      roleOverride: nextOverride
    });
  } catch (err: any) {
    console.error("POST /api/admin/roles error:", err);
    return NextResponse.json({ success: false, error: "Internal server error" }, { status: 500 });
  }
}

export async function PATCH(request: Request) {
  const originCheck = validateRequestOrigin(request);
  if (!originCheck.ok) {
    return originCheck.response!;
  }
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
    }

    const session = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!session.ok || !session.user) {
      return buildSessionFailureResponse(session, request);
    }

    const isCallerGodAdmin = isGodAdminAccount(session.account || session.user);
    const isCallerSuperAdmin = session.user.role === "superadmin" || isCallerGodAdmin;
    if (!isCallerSuperAdmin) {
      return NextResponse.json(
        { success: false, error: "Access Denied: Only SuperAdmins can merge or rebind member identities." },
        { status: 403 }
      );
    }

    const parsedBody = await parseJsonObjectBody(request);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }

    const { targetAccountId } = parsedBody.data;
    if (typeof targetAccountId !== "string" || !targetAccountId.trim()) {
      return NextResponse.json({ success: false, error: "targetAccountId is required" }, { status: 400 });
    }

    const cleanTargetId = targetAccountId.trim();
    const { data: targetAccount, error: accErr } = await supabase
      .from("web_accounts")
      .select("id, username, ign, discord_id, discord_name, role, session_version")
      .eq("id", cleanTargetId)
      .maybeSingle();

    if (accErr || !targetAccount) {
      return NextResponse.json({ success: false, error: "Target account not found" }, { status: 404 });
    }

    if (isGodAdminAccount(targetAccount)) {
      return NextResponse.json(
        { success: false, error: "Cannot rebind system owner account." },
        { status: 400 }
      );
    }

    if (targetAccount.role === "superadmin" && !isCallerGodAdmin) {
      return NextResponse.json(
        { success: false, error: "Access Denied: Only the system owner can rebind a SuperAdmin account." },
        { status: 403 }
      );
    }

    const callerGuildId =
      (session.member && typeof (session.member as any).guild_id === "string" && (session.member as any).guild_id.trim()) ||
      (typeof session.user.guildId === "string" && session.user.guildId.trim()) ||
      "";

    const { data: rawMembers } = await supabase
      .from("members")
      .select("id, ign, discord_id, discord_name, status, guild_id");

    const cleanIgn = String(targetAccount.ign || "").trim().toLowerCase();
    const activeMatch = (rawMembers || []).find((m: any) => {
      if (callerGuildId && m?.guild_id && String(m.guild_id).trim() !== callerGuildId) return false;
      return m?.status === "Active" && String(m.ign || "").trim().toLowerCase() === cleanIgn;
    });

    if (!activeMatch || !isValidSnowflake(activeMatch.discord_id)) {
      return NextResponse.json(
        {
          success: false,
          error: "No Active roster member with a valid mapped Discord ID matched this account's IGN."
        },
        { status: 404 }
      );
    }

    const oldDiscordId = typeof targetAccount.discord_id === "string" ? targetAccount.discord_id.trim() : "";
    const newDiscordId = activeMatch.discord_id.trim();

    if (oldDiscordId === newDiscordId) {
      return NextResponse.json({ success: true, message: "Account is already bound to the active roster Discord ID." });
    }

    // Check if a secondary web_accounts row already holds newDiscordId
    const { data: duplicateAcc } = await supabase
      .from("web_accounts")
      .select("id, username, role, session_version")
      .eq("discord_id", newDiscordId)
      .maybeSingle();

    if (duplicateAcc && duplicateAcc.id !== targetAccount.id) {
      if (isGodAdminAccount(duplicateAcc) || (duplicateAcc.role === "superadmin" && !isCallerGodAdmin)) {
        return NextResponse.json(
          { success: false, error: "Cannot merge over a protected SuperAdmin account." },
          { status: 403 }
        );
      }
      recordAccountSessionVersionFloor({
        accountId: duplicateAcc.id,
        discordId: newDiscordId,
        minSessionVersion: (duplicateAcc.session_version || 1) + 1
      });
      const { error: delErr } = await supabase.from("web_accounts").delete().eq("id", duplicateAcc.id);
      if (delErr) {
        console.error("Failed to remove duplicate shell during identity merge:", delErr);
        return NextResponse.json({ success: false, error: "Failed to merge duplicate account row." }, { status: 500 });
      }
    }

    // Anti-takeover reset: clear password_hash, reset role/override to member, and bump session_version
    const nextSessionVersion = (targetAccount.session_version || 1) + 1;
    const { error: rebindErr } = await supabase
      .from("web_accounts")
      .update({
        member_id: activeMatch.id,
        discord_id: newDiscordId,
        discord_name:
          (typeof activeMatch.discord_name === "string" && activeMatch.discord_name.trim()) ||
          targetAccount.discord_name ||
          null,
        ign: String(activeMatch.ign).trim(),
        password_hash: null,
        role: "member",
        role_override: null,
        role_override_by: null,
        role_override_at: null,
        session_version: nextSessionVersion,
        revoked_jtis: []
      })
      .eq("id", targetAccount.id);

    if (rebindErr) {
      console.error("PATCH /api/admin/roles rebind error:", rebindErr);
      return NextResponse.json({ success: false, error: "Failed to rebind account to active roster Discord ID." }, { status: 500 });
    }

    recordAccountSessionVersionFloor({
      accountId: targetAccount.id,
      discordId: oldDiscordId,
      minSessionVersion: nextSessionVersion
    });
    recordAccountSessionVersionFloor({
      accountId: targetAccount.id,
      discordId: newDiscordId,
      minSessionVersion: nextSessionVersion
    });
    invalidateGuildRevalidationCache(oldDiscordId);
    invalidateGuildRevalidationCache(newDiscordId);

    await logAuditEvent({
      category: "SECURITY",
      action: "ACCOUNT_IDENTITY_MERGED",
      actorIgn: session.user.ign,
      actorRole: "superadmin",
      targetName: String(activeMatch.ign).trim(),
      details: {
        targetAccountId: targetAccount.id,
        mergedDuplicateAccountId: duplicateAcc?.id || null,
        previousDiscordId: oldDiscordId,
        newDiscordId,
        memberId: activeMatch.id,
        passwordCleared: true,
        sessionVersion: nextSessionVersion
      },
      request
    });

    return NextResponse.json({
      success: true,
      message: `Account '${targetAccount.username}' merged and bound to active roster Discord ID (${newDiscordId}).`,
      targetAccountId: targetAccount.id,
      newDiscordId
    });
  } catch (err: any) {
    console.error("PATCH /api/admin/roles error:", err);
    return NextResponse.json({ success: false, error: "Internal server error" }, { status: 500 });
  }
}
