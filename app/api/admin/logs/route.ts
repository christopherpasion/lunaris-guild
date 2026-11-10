import { NextResponse } from "next/server";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { supabase } from "@/src/lib/supabase";
import { isGodAdminAccount } from "@/src/lib/godadmin";

export const dynamic = "force-dynamic";

const IP_KEY_PATTERN = /^(?:client_?ip|ip|ip_?address|x_?forwarded_?for|x_?real_?ip)$/i;

function scrubIpData<T>(data: T): T {
  if (data === null || data === undefined) return data;
  if (typeof data !== "object") return data;
  if (Array.isArray(data)) {
    return data.map((item) => scrubIpData(item)) as unknown as T;
  }
  const scrubbed: Record<string, any> = {};
  for (const [key, val] of Object.entries(data as Record<string, any>)) {
    if (IP_KEY_PATTERN.test(key)) {
      continue;
    } else if (typeof val === "object" && val !== null) {
      scrubbed[key] = scrubIpData(val);
    } else {
      scrubbed[key] = val;
    }
  }
  return scrubbed as T;
}

export async function GET(request: Request) {
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "The service is unavailable. Try again later." }, { status: 503 });
    }

    // 1. Authenticate & live-revalidate officer/admin session (B01-F02)
    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, request);
    }

    const isCallerGodAdmin = isGodAdminAccount(validatedSession.account || validatedSession.user);

    // 2. Parse query parameters
    const { searchParams } = new URL(request.url);
    const category = (searchParams.get("category") || "ALL").trim();
    const search = (searchParams.get("search") || "").trim().slice(0, 128);
    const timeRange = (searchParams.get("timeRange") || "7d").trim();
    const rawLimit = parseInt(searchParams.get("limit") || "50", 10);
    const rawOffset = parseInt(searchParams.get("offset") || "0", 10);
    const rawPage = parseInt(searchParams.get("page") || "1", 10);
    const limit = Number.isFinite(rawLimit) ? Math.min(Math.max(rawLimit, 10), 200) : 50;
    const page = Number.isFinite(rawPage) ? Math.max(rawPage, 1) : 1;
    const offset = searchParams.has("offset") && Number.isFinite(rawOffset)
      ? Math.max(rawOffset, 0)
      : (page - 1) * limit;

    // Calculate time threshold in exact UTC boundaries (B21-F04)
    const now = new Date();
    let sinceDate: Date | null = null;
    if (timeRange === "today") {
      sinceDate = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 0, 0, 0, 0));
    } else if (timeRange === "7d") {
      sinceDate = new Date(now.getTime() - 7 * 24 * 60 * 60 * 1000);
    } else if (timeRange === "30d") {
      sinceDate = new Date(now.getTime() - 30 * 24 * 60 * 60 * 1000);
    }

    // 3. Build main query for paginated logs with unique tie-breaker (B21-F02)
    let query = supabase
      .from("audit_logs")
      .select("*", { count: "exact" })
      .order("created_at", { ascending: false })
      .order("id", { ascending: false });

    if (category !== "ALL") {
      if (category === "SECURITY") {
        query = query.or("category.eq.SECURITY,action.ilike.LOGIN_FAILED%,action.ilike.LOGIN_BLOCKED%");
      } else {
        query = query.eq("category", category);
      }
    } else {
      // Exclude cosmetic activity telemetry from general audit views
      query = query.neq("category", "ACTIVITY");
    }

    if (sinceDate) {
      query = query.gte("created_at", sinceDate.toISOString());
    }

    if (search) {
      const cleanSearch = search.replace(/[,().%*]/g, "").trim();
      if (cleanSearch) {
        if (isCallerGodAdmin) {
          query = query.or(
            `actor_ign.ilike.%${cleanSearch}%,target_name.ilike.%${cleanSearch}%,action.ilike.%${cleanSearch}%,client_ip.ilike.%${cleanSearch}%`
          );
        } else {
          // Non-GodAdmin callers cannot probe client_ip via blind search oracle
          query = query.or(
            `actor_ign.ilike.%${cleanSearch}%,target_name.ilike.%${cleanSearch}%,action.ilike.%${cleanSearch}%`
          );
        }
      }
    }

    query = query.range(offset, offset + limit - 1);

    const { data: logs, count: totalCount, error: logsError } = await query;
    if (logsError) throw logsError;

    // 4. Analytics: Top Logins & Security Alerts Aggregations
    const todayMidnight = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), 0, 0, 0, 0)).toISOString();

    // Fetch recent auth/security/activity records for analytics (last 30 days, B13-F04, B13-F05)
    // Uses batched pagination (.range) to ensure full 30-day analytics completeness without silent truncation
    const thirtyDaysAgo = new Date(now.getTime() - 30 * 24 * 60 * 60 * 1000).toISOString();
    const analyticsLogs: any[] = [];
    const ANALYTICS_PAGE_SIZE = 1000;
    let analyticsOffset = 0;
    let hasReachedCap = false;
    while (true) {
      const { data: pageChunk, error: pageError } = await supabase
        .from("audit_logs")
        .select("category, action, actor_ign, actor_role, target_name, client_ip, details, created_at")
        .gte("created_at", thirtyDaysAgo)
        .order("created_at", { ascending: false })
        .range(analyticsOffset, analyticsOffset + ANALYTICS_PAGE_SIZE - 1);

      if (pageError) throw pageError;
      if (!pageChunk || pageChunk.length === 0) break;
      analyticsLogs.push(...pageChunk);
      if (pageChunk.length < ANALYTICS_PAGE_SIZE) break;
      analyticsOffset += ANALYTICS_PAGE_SIZE;
      if (analyticsOffset >= 20000) {
        hasReachedCap = true;
        break; // Bounded safety limit against unbounded memory (report incomplete metrics per B14 requirement)
      }
    }

    const loginMap = new Map<string, { count: number; lastLogin: string; role: string }>();
    const failedMap = new Map<string, { targetIgn: string; clientIp: string; reason: string; count: number; lastAttempt: string }>();

    let totalLoginsToday = 0;
    let totalFailedAttemptsToday = 0;
    let totalRosterChangesToday = 0;
    let totalAuctionActionsToday = 0;
    let totalActivityToday = 0;
    const memberActivityMap = new Map<string, { ign: string; role: string; lastAction: string; target?: string; lastActive: string }>();

    for (const row of analyticsLogs || []) {
      const isToday = row.created_at >= todayMidnight;
      const act = row.action || "";
      const cat = row.category || "";

      if (act === "LOGIN_SUCCESS") {
        if (isToday) totalLoginsToday++;
        const ign = row.actor_ign || "Unknown";
        const current = loginMap.get(ign) || { count: 0, lastLogin: row.created_at, role: row.actor_role || "member" };
        current.count++;
        if (new Date(row.created_at) > new Date(current.lastLogin)) {
          current.lastLogin = row.created_at;
          current.role = row.actor_role || current.role;
        }
        loginMap.set(ign, current);
      } else if (cat === "SECURITY" || act.startsWith("LOGIN_FAILED") || act.startsWith("LOGIN_BLOCKED")) {
        if (isToday) totalFailedAttemptsToday++;
        const target = row.target_name || row.actor_ign || "Unknown";
        const ip = row.client_ip || "127.0.0.1";
        const reason = (row.details && row.details.reason) || act;
        // Group by target__ip for GodAdmin; group by target__reason for non-GodAdmin to prevent IP cardinality leak
        const key = isCallerGodAdmin ? `${target}__${ip}` : `${target}__${reason}`;
        const current = failedMap.get(key) || {
          targetIgn: target,
          clientIp: isCallerGodAdmin ? ip : "",
          reason,
          count: 0,
          lastAttempt: row.created_at
        };
        current.count++;
        if (new Date(row.created_at) > new Date(current.lastAttempt)) {
          current.lastAttempt = row.created_at;
          current.reason = reason;
        }
        failedMap.set(key, current);
      } else if (cat === "ROSTER" || act.includes("ROSTER") || act.includes("SLOT")) {
        if (isToday) totalRosterChangesToday++;
      } else if (cat === "AUCTION" || act.includes("AUCTION")) {
        if (isToday) totalAuctionActionsToday++;
      } else if (cat === "ACTIVITY") {
        if (isToday) totalActivityToday++;
        const ign = row.actor_ign || "Guest";
        if (ign !== "Guest" && ign !== "System") {
          const existing = memberActivityMap.get(ign);
          if (!existing || new Date(row.created_at) > new Date(existing.lastActive)) {
            memberActivityMap.set(ign, {
              ign,
              role: row.actor_role || "member",
              lastAction: act,
              target: row.target_name || undefined,
              lastActive: row.created_at
            });
          }
        }
      }
    }

    // Sort Top Logins Leaderboard
    const topLogins = Array.from(loginMap.entries())
      .map(([ign, stats]) => ({
        ign,
        count: stats.count,
        lastLogin: stats.lastLogin,
        role: stats.role
      }))
      .sort((a, b) => b.count - a.count)
      .slice(0, 10);

    // Sort Failed / Blocked Login Attempts (high frequency first, then most recent)
    const securityAlerts = Array.from(failedMap.values())
      .sort((a, b) => new Date(b.lastAttempt).getTime() - new Date(a.lastAttempt).getTime())
      .slice(0, 15);

    // Sort Recent Active Members (most recent actions first)
    const recentActiveMembers = Array.from(memberActivityMap.values())
      .sort((a, b) => new Date(b.lastActive).getTime() - new Date(a.lastActive).getTime())
      .slice(0, 10);

    // Sanitize logs for non-GodAdmin callers: redact client_ip and scrub nested JSONB payload IP keys
    const sanitizedLogs = (logs || []).map((row: any) => {
      if (isCallerGodAdmin) {
        return row;
      }
      return {
        ...row,
        client_ip: null,
        details: scrubIpData(row.details),
        before_state: scrubIpData(row.before_state),
        after_state: scrubIpData(row.after_state)
      };
    });

    return NextResponse.json({
      success: true,
      logs: sanitizedLogs,
      total: totalCount || 0,
      offset,
      limit,
      page: Math.floor(offset / limit) + 1,
      totalPages: Math.ceil((totalCount || 0) / limit),
      analytics: {
        isComplete: !hasReachedCap,
        notice: hasReachedCap
          ? "Metrics calculated from the latest 20,000 records. Full 30-day log volume exceeds collection threshold."
          : undefined,
        topLogins,
        securityAlerts,
        recentActiveMembers,
        totalLoginsToday,
        totalFailedAttemptsToday,
        totalRosterChangesToday,
        totalAuctionActionsToday,
        totalActivityToday
      }
    });
  } catch (err: any) {
    console.error("Audit logs API error:", err);
    return NextResponse.json(
      { success: false, error: "Failed to retrieve audit logs" },
      { status: 500 }
    );
  }
}
