import { NextRequest, NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import {
  applySessionValidationCookies,
  buildSessionFailureResponse,
  validateServerSession
} from "@/src/lib/auth";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import {
  CalamityCoRunner,
  CalamityDifficulty,
  CalamityQueueEntry,
  CalamityRunnerLeaderboardEntry,
  canUserCompleteCalamityRun,
  expandBossSelection,
  getStartOfCurrentWeekUtc8Iso,
  parseCalamityCoRunnersFromNotes
} from "@/src/lib/calamity-zone";
import { logAuditEvent } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

function mapDbRowToQueueEntry(
  row: Record<string, any>,
  weeklyClearsMap?: Map<string, number>
): CalamityQueueEntry {
  const discordId = String(row.discord_id || "");
  const ign = String(row.ign || "");
  const clears =
    (discordId ? weeklyClearsMap?.get(`did:${discordId}`) : undefined) ??
    (ign ? weeklyClearsMap?.get(`ign:${ign.toLowerCase()}`) : undefined) ??
    0;
  const coRunners = parseCalamityCoRunnersFromNotes(row.notes);

  return {
    id: String(row.id || ""),
    discordId,
    ign,
    mainClass: String(row.main_class || "Adventurer"),
    difficulty: (row.difficulty || "Nightmare") as CalamityDifficulty,
    bossScope: String(row.boss_scope || "Amon Ra"),
    aggressiveStat: Number(row.aggressive_stat || 0),
    defensiveStat: Number(row.defensive_stat || 0),
    eabTier: "",
    gearRating: Number(row.gear_rating || 0),
    status: (row.status || "Queued") as CalamityQueueEntry["status"],
    notes: typeof row.notes === "string" ? row.notes : "",
    runnerIgn: row.runner_ign ? String(row.runner_ign) : null,
    runnerDiscordId: row.runner_discord_id ? String(row.runner_discord_id) : null,
    coRunners,
    source: row.source === "web" ? "web" : "discord",
    createdAt: String(row.created_at || new Date().toISOString()),
    updatedAt: String(row.updated_at || row.created_at || new Date().toISOString()),
    completedAt: row.completed_at ? String(row.completed_at) : null,
    weeklyClears: clears
  };
}

export async function GET(request: NextRequest) {
  try {
    const session = await validateServerSession({
      includeDiscordRoles: true,
      cacheTtlMs: 60_000
    });
    if (!session.ok || !session.user) {
      return buildSessionFailureResponse(session, request);
    }

    if (!supabase) {
      return NextResponse.json(
        { success: false, error: "Database service unavailable" },
        { status: 503 }
      );
    }

    const user = session.user;
    const member = session.member;
    const canCompleteRuns = canUserCompleteCalamityRun(user.role, session.discordRoles);
    const weekStartIso = getStartOfCurrentWeekUtc8Iso();

    const [activeRes, completedRes, statRes, rosterRes] = await Promise.all([
      supabase
        .from("calamity_zone_queue")
        .select("*")
        .in("status", ["Queued", "In Run"])
        .order("created_at", { ascending: true }),
      supabase
        .from("calamity_zone_queue")
        .select("*")
        .eq("status", "Completed")
        .order("completed_at", { ascending: false })
        .limit(2500),
      member?.id
        ? supabase
            .from("member_stats")
            .select("stats, captured_at")
            .eq("member_id", member.id)
            .order("captured_at", { ascending: false })
            .limit(1)
            .maybeSingle()
        : Promise.resolve({ data: null, error: null }),
      supabase
        .from("members")
        .select("ign, discord_id, main_class")
        .eq("status", "Active")
        .order("ign", { ascending: true })
    ]);

    if (activeRes.error) {
      throw activeRes.error;
    }

    const guildMembers: CalamityCoRunner[] = [];
    const rosterByIgn = new Map<string, CalamityCoRunner>();
    const rosterByDid = new Map<string, CalamityCoRunner>();
    const seenRosterKeys = new Set<string>();

    for (const mRow of rosterRes.data || []) {
      const mIgn = String(mRow.ign || "").trim();
      if (!mIgn) continue;
      const mDid = String(mRow.discord_id || "").trim();
      const mClass = String(mRow.main_class || "Adventurer").trim() || "Adventurer";
      const key = mDid ? `did:${mDid}` : `ign:${mIgn.toLowerCase()}`;
      if (seenRosterKeys.has(key)) continue;
      seenRosterKeys.add(key);

      const entry: CalamityCoRunner = {
        ign: mIgn,
        discordId: mDid,
        mainClass: mClass
      };
      guildMembers.push(entry);
      rosterByIgn.set(mIgn.toLowerCase(), entry);
      if (mDid) {
        rosterByDid.set(mDid, entry);
      }
    }

    type RunnerAggEntry = {
      ign: string;
      discordId: string;
      mainClass: string;
      leadClears: number;
      assistClears: number;
      helpedMembersSet: Set<string>;
    };

    const weeklyClearsMap = new Map<string, number>();
    const runnerAggMapThisWeek = new Map<string, RunnerAggEntry>();
    const runnerAggMapAllTime = new Map<string, RunnerAggEntry>();

    const recordRunnerContribution = (
      targetMap: Map<string, RunnerAggEntry>,
      rawIgn: string,
      rawDid: string,
      rawClass: string,
      isLead: boolean,
      carriedKey: string
    ) => {
      const cleanIgn = rawIgn.trim();
      const cleanDid = rawDid.trim();
      if (!cleanIgn && !cleanDid) return;

      const matched =
        (cleanDid ? rosterByDid.get(cleanDid) : undefined) ||
        (cleanIgn ? rosterByIgn.get(cleanIgn.toLowerCase()) : undefined);

      const resolvedIgn = matched?.ign || cleanIgn || "Runner";
      const resolvedDid = matched?.discordId || cleanDid || "";
      const resolvedClass = matched?.mainClass || rawClass || "Adventurer";
      const runnerKey = resolvedDid
        ? `did:${resolvedDid}`
        : `ign:${resolvedIgn.toLowerCase()}`;

      // Do not credit someone for carrying themselves
      if (runnerKey === carriedKey) return;

      const existing = targetMap.get(runnerKey);
      if (!existing) {
        const set = new Set<string>();
        if (carriedKey) set.add(carriedKey);
        targetMap.set(runnerKey, {
          ign: resolvedIgn,
          discordId: resolvedDid,
          mainClass: resolvedClass,
          leadClears: isLead ? 1 : 0,
          assistClears: isLead ? 0 : 1,
          helpedMembersSet: set
        });
      } else {
        if (isLead) {
          existing.leadClears += 1;
        } else {
          existing.assistClears += 1;
        }
        if (carriedKey) {
          existing.helpedMembersSet.add(carriedKey);
        }
      }
    };

    const weekStartMs = new Date(weekStartIso).getTime();

    for (const cRow of completedRes.data || []) {
      const did = String(cRow.discord_id || "").trim();
      const ign = String(cRow.ign || "").trim();
      const lowerIgn = ign.toLowerCase();
      const completedAtMs = cRow.completed_at ? new Date(cRow.completed_at).getTime() : 0;
      const isThisWeek = completedAtMs >= weekStartMs;

      if (isThisWeek) {
        if (did) {
          weeklyClearsMap.set(`did:${did}`, (weeklyClearsMap.get(`did:${did}`) || 0) + 1);
        }
        if (lowerIgn) {
          weeklyClearsMap.set(
            `ign:${lowerIgn}`,
            (weeklyClearsMap.get(`ign:${lowerIgn}`) || 0) + 1
          );
        }
      }

      const carriedKey = did ? `did:${did}` : lowerIgn ? `ign:${lowerIgn}` : "";
      const leadIgn = String(cRow.runner_ign || "").trim();
      const leadDid = String(cRow.runner_discord_id || "").trim();
      if (leadIgn || leadDid) {
        if (isThisWeek) {
          recordRunnerContribution(runnerAggMapThisWeek, leadIgn, leadDid, "Adventurer", true, carriedKey);
        }
        recordRunnerContribution(runnerAggMapAllTime, leadIgn, leadDid, "Adventurer", true, carriedKey);
      }

      const coRunners = parseCalamityCoRunnersFromNotes(cRow.notes);
      const seenCoKeys = new Set<string>();
      for (const co of coRunners) {
        const coKey = co.discordId
          ? `did:${co.discordId}`
          : `ign:${co.ign.toLowerCase()}`;
        if (seenCoKeys.has(coKey)) continue;
        seenCoKeys.add(coKey);
        if (isThisWeek) {
          recordRunnerContribution(
            runnerAggMapThisWeek,
            co.ign,
            co.discordId,
            co.mainClass,
            false,
            carriedKey
          );
        }
        recordRunnerContribution(
          runnerAggMapAllTime,
          co.ign,
          co.discordId,
          co.mainClass,
          false,
          carriedKey
        );
      }
    }

    const sortLeaderboard = (
      aggMap: Map<string, RunnerAggEntry>
    ): CalamityRunnerLeaderboardEntry[] =>
      Array.from(aggMap.values())
        .map((r) => ({
          ign: r.ign,
          discordId: r.discordId,
          mainClass: r.mainClass,
          totalBossesHelped: r.leadClears + r.assistClears,
          leadClears: r.leadClears,
          assistClears: r.assistClears,
          uniqueMembersHelped: r.helpedMembersSet.size
        }))
        .sort(
          (a, b) =>
            b.totalBossesHelped - a.totalBossesHelped ||
            b.uniqueMembersHelped - a.uniqueMembersHelped ||
            b.leadClears - a.leadClears ||
            a.ign.localeCompare(b.ign)
        );

    const runnerLeaderboardThisWeek = sortLeaderboard(runnerAggMapThisWeek);
    const runnerLeaderboardAllTime = sortLeaderboard(runnerAggMapAllTime);
    const runnerLeaderboard = runnerLeaderboardThisWeek;

    const activeQueue = (activeRes.data || []).map((row) =>
      mapDbRowToQueueEntry(row, weeklyClearsMap)
    );
    const recentCompletions = (completedRes.data || [])
      .slice(0, 50)
      .map((row) => mapDbRowToQueueEntry(row, weeklyClearsMap));

    const latestStatsObj =
      statRes.data && typeof statRes.data.stats === "object" && statRes.data.stats !== null
        ? (statRes.data.stats as Record<string, any>)
        : {};

    const callerActiveEntries = activeQueue.filter(
      (entry) =>
        (user.discordId && entry.discordId === user.discordId) ||
        (user.ign && entry.ign.trim().toLowerCase() === user.ign.trim().toLowerCase())
    );
    const callerActiveEntry = callerActiveEntries[0] || null;

    const sanitizeEntryForCaller = (entry: CalamityQueueEntry): CalamityQueueEntry => {
      if (canCompleteRuns) return entry;
      const isSelf = Boolean(
        (user.discordId && entry.discordId && entry.discordId === user.discordId) ||
          (user.ign && entry.ign.trim().toLowerCase() === user.ign.trim().toLowerCase())
      );
      return {
        ...entry,
        discordId: isSelf ? entry.discordId : "",
        runnerDiscordId: null,
        coRunners: (entry.coRunners || []).map((co) => ({
          ...co,
          discordId: ""
        }))
      };
    };

    const sanitizedActiveQueue = activeQueue.map(sanitizeEntryForCaller);
    const sanitizedRecentCompletions = recentCompletions.map(sanitizeEntryForCaller);
    const sanitizeLeaderboard = (
      list: CalamityRunnerLeaderboardEntry[]
    ): CalamityRunnerLeaderboardEntry[] =>
      canCompleteRuns
        ? list
        : list.map((r) => ({
            ...r,
            discordId: user.discordId && r.discordId === user.discordId ? r.discordId : ""
          }));

    const sanitizedLeaderboard = sanitizeLeaderboard(runnerLeaderboard);
    const sanitizedLeaderboardThisWeek = sanitizeLeaderboard(runnerLeaderboardThisWeek);
    const sanitizedLeaderboardAllTime = sanitizeLeaderboard(runnerLeaderboardAllTime);

    const callerStats = {
      ign: String(member?.ign || user.ign || callerActiveEntry?.ign || "Member"),
      aggressive: Number(
        latestStatsObj.aggressive || callerActiveEntry?.aggressiveStat || 0
      ),
      defensive: Number(
        latestStatsObj.defensive || callerActiveEntry?.defensiveStat || 0
      ),
      eab: "",
      gearRating: Number(
        latestStatsObj.gearRating || callerActiveEntry?.gearRating || 0
      ),
      mainClass: String(member?.main_class || callerActiveEntry?.mainClass || "Adventurer"),
      updatedAt: statRes.data?.captured_at || null
    };

    const response = NextResponse.json({
      success: true,
      canCompleteRuns,
      callerStats,
      myStats: callerStats,
      myEntries: callerActiveEntries,
      myEntry: callerActiveEntry,
      callerActiveEntry,
      entries: sanitizedActiveQueue,
      activeQueue: sanitizedActiveQueue,
      recentCompletions: sanitizedRecentCompletions,
      guildMembers: canCompleteRuns ? guildMembers : [],
      runnerLeaderboard: sanitizedLeaderboard,
      runnerLeaderboardThisWeek: sanitizedLeaderboardThisWeek,
      runnerLeaderboardAllTime: sanitizedLeaderboardAllTime
    });
    return applySessionValidationCookies(response, session, request);
  } catch (err: any) {
    console.error("GET /api/cz/queue error:", err);
    return NextResponse.json(
      { success: false, error: err?.message || "Failed to load Calamity Zone queue" },
      { status: 500 }
    );
  }
}

export async function POST(request: NextRequest) {
  try {
    const originCheck = validateRequestOrigin(request);
    if (!originCheck.ok) {
      return originCheck.response!;
    }
    const session = await validateServerSession({ includeDiscordRoles: true });
    if (!session.ok || !session.user) {
      return buildSessionFailureResponse(session, request);
    }

    if (!supabase) {
      return NextResponse.json(
        { success: false, error: "Database service unavailable" },
        { status: 503 }
      );
    }

    const user = session.user;
    const member = session.member;

    if (typeof (supabase as { rpc?: unknown }).rpc === "function" || process.env.NODE_ENV !== "test") {
      const clientSource = resolveRateLimitClientSource(request);
      const rateLimit = await enforceAuthRateLimit(supabase, [
        {
          scope: "cz_queue_post_user",
          discriminator: `user:${user.id || user.discordId || user.ign || "anon"}`,
          maxAttempts: 20,
          windowSeconds: 600,
          blockSeconds: 600
        },
        {
          scope: "cz_queue_post_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 40,
          windowSeconds: 600,
          blockSeconds: 600
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(
          rateLimit,
          "Too many Calamity Zone queue requests. Please wait a few minutes before trying again."
        );
      }
    }
    const memberId: string | null = member?.id ? String(member.id) : null;
    const targetIgn = String(member?.ign || user.ign || "Member");
    const targetMainClass = String(member?.main_class || "Adventurer");
    const targetGuildId = member?.guild_id || user.guildId || null;

    let body: Record<string, any>;
    try {
      body = await request.json();
    } catch {
      return applySessionValidationCookies(
        NextResponse.json({ success: false, error: "Invalid JSON request body" }, { status: 400 }),
        session,
        request
      );
    }

    const action = body.action === "update_stats" ? "update_stats" : "join_queue";

    const { data: latestStatRow, error: statFetchErr } = memberId
      ? await supabase
          .from("member_stats")
          .select("stats, captured_at, screenshot_url")
          .eq("member_id", memberId)
          .order("captured_at", { ascending: false })
          .limit(1)
          .maybeSingle()
      : { data: null, error: null };

    if (statFetchErr) {
      throw statFetchErr;
    }

    const previousStats: Record<string, any> =
      latestStatRow && typeof latestStatRow.stats === "object" && latestStatRow.stats !== null
        ? { ...latestStatRow.stats }
        : {};

    const parseOptionalPositiveInt = (raw: unknown): number | null => {
      if (raw === undefined || raw === null || String(raw).trim() === "") {
        return null;
      }
      const cleaned = String(raw).replace(/,/g, "").trim();
      if (!/^\d+$/.test(cleaned)) {
        return NaN;
      }
      const parsed = Number.parseInt(cleaned, 10);
      if (!Number.isInteger(parsed) || parsed < 0 || parsed > 100000) {
        return NaN;
      }
      return parsed;
    };

    const suppliedAggressive = parseOptionalPositiveInt(body.aggressive);
    const suppliedDefensive = parseOptionalPositiveInt(body.defensive);

    if (Number.isNaN(suppliedAggressive) || Number.isNaN(suppliedDefensive)) {
      return applySessionValidationCookies(
        NextResponse.json(
          {
            success: false,
            error: "Aggressive (A) and Defensive (D) must be whole numbers between 1 and 100,000."
          },
          { status: 400 }
        ),
        session,
        request
      );
    }

    const effectiveAggressive =
      suppliedAggressive !== null ? suppliedAggressive : Number(previousStats.aggressive || 0);
    const effectiveDefensive =
      suppliedDefensive !== null ? suppliedDefensive : Number(previousStats.defensive || 0);

    if (effectiveAggressive <= 0 || effectiveDefensive <= 0) {
      return applySessionValidationCookies(
        NextResponse.json(
          {
            success: false,
            error:
              "Please enter your Aggressive (A) and Defensive (D) stats (> 0) before queueing for Calamity Zone."
          },
          { status: 400 }
        ),
        session,
        request
      );
    }

    const nowIso = new Date().toISOString();
    const statsChanged =
      effectiveAggressive !== Number(previousStats.aggressive || 0) ||
      effectiveDefensive !== Number(previousStats.defensive || 0);

    if (statsChanged || action === "update_stats") {
      if (memberId) {
        const updatedStatsPayload: Record<string, any> = {
          ...previousStats,
          aggressive: effectiveAggressive,
          defensive: effectiveDefensive,
          submitted_at: nowIso
        };

        const insertPayload: Record<string, any> = {
          member_id: memberId,
          stats: updatedStatsPayload,
          captured_at: nowIso,
          screenshot_url: latestStatRow?.screenshot_url || previousStats.screenshot_url || null,
          source: "cz_quick_update"
        };

        let { error: statInsertErr } = await supabase.from("member_stats").insert(insertPayload);
        if (statInsertErr && /column.*does not exist/i.test(statInsertErr.message || "")) {
          const retry = await supabase.from("member_stats").insert({
            member_id: memberId,
            stats: updatedStatsPayload,
            captured_at: nowIso
          });
          statInsertErr = retry.error;
        }
        if (statInsertErr) {
          throw statInsertErr;
        }
      }

      // Live propagation into any active queue row for this member
      await supabase
        .from("calamity_zone_queue")
        .update({
          aggressive_stat: effectiveAggressive,
          defensive_stat: effectiveDefensive,
          bot_notified_status: "Pending",
          updated_at: nowIso
        })
        .eq("discord_id", user.discordId)
        .in("status", ["Queued", "In Run"]);
    }

    if (action === "update_stats") {
      await logAuditEvent({
        category: "MEMBER",
        action: "CZ_STATS_UPDATED",
        actorIgn: user.ign,
        actorRole: user.role,
        targetName: targetIgn,
        details: {
          memberId,
          aggressive: effectiveAggressive,
          defensive: effectiveDefensive
        },
        request
      });

      return applySessionValidationCookies(
        NextResponse.json({
          success: true,
          message: "Aggressive and Defensive stats updated.",
          callerStats: {
            aggressive: effectiveAggressive,
            defensive: effectiveDefensive,
            eab: "",
            gearRating: Number(previousStats.gearRating || 0),
            mainClass: targetMainClass,
            updatedAt: nowIso
          }
        }),
        session,
        request
      );
    }

    // Action === "join_queue"
    const targetBosses = expandBossSelection(body.bosses ?? body.bossScope);
    const difficulty: CalamityDifficulty = "Nightmare";

    const { data: existingActiveRows, error: existingErr } = await supabase
      .from("calamity_zone_queue")
      .select("*")
      .eq("discord_id", user.discordId)
      .eq("difficulty", difficulty)
      .in("status", ["Queued", "In Run"]);

    if (existingErr) {
      throw existingErr;
    }

    const existingList = Array.isArray(existingActiveRows)
      ? existingActiveRows
      : existingActiveRows
        ? [existingActiveRows]
        : [];
    const existingByBoss = new Map<string, Record<string, any>>();
    for (const r of existingList) {
      if (r && r.boss_scope) {
        existingByBoss.set(String(r.boss_scope), r);
      }
    }

    const resultingEntries: CalamityQueueEntry[] = [];
    let addedCount = 0;
    let removedCount = 0;

    if (Array.isArray(body.bosses)) {
      const targetBossSet = new Set(targetBosses.map((b) => b.toLowerCase()));
      const deselectedIds = existingList
        .filter(
          (r) =>
            r &&
            r.id &&
            r.status === "Queued" &&
            !targetBossSet.has(String(r.boss_scope || "").toLowerCase())
        )
        .map((r) => String(r.id));

      if (deselectedIds.length > 0) {
        await supabase
          .from("calamity_zone_queue")
          .update({
            status: "Cancelled",
            bot_notified_status: "Pending",
            updated_at: nowIso
          })
          .in("id", deselectedIds)
          .eq("status", "Queued");
        removedCount = deselectedIds.length;
      }
    }

    for (const boss of targetBosses) {
      const existing = existingByBoss.get(boss);
      if (existing) {
        const { data: updatedRow, error: updErr } = await supabase
          .from("calamity_zone_queue")
          .update({
            ign: targetIgn,
            main_class: targetMainClass,
            aggressive_stat: effectiveAggressive,
            defensive_stat: effectiveDefensive,
            gear_rating: Number(previousStats.gearRating || 0),
            bot_notified_status: "Pending",
            updated_at: nowIso
          })
          .eq("id", existing.id)
          .select("*")
          .single();

        if (updErr) {
          throw updErr;
        }
        if (updatedRow) {
          resultingEntries.push(mapDbRowToQueueEntry(updatedRow));
        }
      } else {
        const { data: insertedRow, error: insErr } = await supabase
          .from("calamity_zone_queue")
          .insert({
            guild_id: targetGuildId,
            member_id: memberId,
            discord_id: user.discordId,
            ign: targetIgn,
            main_class: targetMainClass,
            difficulty,
            boss_scope: boss,
            aggressive_stat: effectiveAggressive,
            defensive_stat: effectiveDefensive,
            eab_tier: "",
            gear_rating: Number(previousStats.gearRating || 0),
            status: "Queued",
            notes: "",
            source: "web",
            bot_notified_status: "Pending",
            created_at: nowIso,
            updated_at: nowIso
          })
          .select("*")
          .single();

        if (insErr) {
          throw insErr;
        }
        addedCount++;
        if (insertedRow) {
          resultingEntries.push(mapDbRowToQueueEntry(insertedRow));
        }
      }
    }

    await logAuditEvent({
      category: "MEMBER",
      action: "CZ_QUEUE_JOINED",
      actorIgn: user.ign,
      actorRole: user.role,
      targetName: targetIgn,
      details: {
        difficulty,
        bosses: targetBosses,
        addedCount,
        removedCount,
        aggressive: effectiveAggressive,
        defensive: effectiveDefensive
      },
      request
    });

    const bossLabel =
      targetBosses.length === 5 ? "All Bosses" : targetBosses.join(", ");

    return applySessionValidationCookies(
      NextResponse.json({
        success: true,
        updatedExisting: addedCount === 0,
        message:
          addedCount > 0
            ? `Queued for ${bossLabel}.`
            : `Updated stats for ${bossLabel}.`,
        entries: resultingEntries,
        entry: resultingEntries[0] || null
      }),
      session,
      request
    );
  } catch (err: any) {
    console.error("POST /api/cz/queue error:", err);
    return NextResponse.json(
      { success: false, error: err?.message || "Failed to join Calamity Zone queue" },
      { status: 500 }
    );
  }
}
