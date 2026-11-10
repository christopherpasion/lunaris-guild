import { NextResponse } from "next/server";
import { buildSessionFailureResponse, isAtLeastAdmin, validateServerSession } from "@/src/lib/auth";
import { parseJsonObjectBody, isPlainObject, isOptionalString } from "@/src/lib/request-validation";
import { supabase } from "@/src/lib/supabase";
import { logAuditEvent } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";
import { DEFAULT_CLASS_BENCHMARKS, SUPPORTED_BENCHMARK_METRICS } from "@/src/lib/benchmarks";
import type { BenchmarkRequirement, ClassBenchmark, ClassName } from "@/src/types";

export const dynamic = "force-dynamic";

const VALID_CLASS_NAMES = new Set<ClassName>([
  "Lord Knight",
  "Paladin",
  "High Wizard",
  "Professor",
  "Druid",
  "High Priest",
  "Champion",
  "Whitesmith",
  "Creator",
  "Sniper",
  "Bard",
  "Dancer",
  "Assassin X",
  "Stalker",
  "Rebel"
]);

const VALID_PRIORITIES = new Set(["Critical", "High", "Medium"]);
const VALID_METRIC_KEYS = new Set(SUPPORTED_BENCHMARK_METRICS.map((m) => m.key));

const CANONICAL_GUILD_ID = "43b55ccb-50e0-4482-8cb4-63670be1ebb7";

async function resolveGuildId(validatedSession: any): Promise<string> {
  const memberGuildId = (validatedSession?.member as any)?.guild_id || (validatedSession?.user as any)?.guildId;
  if (memberGuildId && typeof memberGuildId === "string") return memberGuildId;

  if (supabase) {
    let query: any = supabase.from("guilds").select("id");
    if (typeof query.not === "function") {
      query = query.not("name", "ilike", "%__duplicate_%");
    }
    if (typeof query.order === "function") {
      query = query.order("created_at", { ascending: true });
    }
    const { data: guild } = await query.limit(1).maybeSingle();
    if (guild?.id) return guild.id;
  }
  return CANONICAL_GUILD_ID;
}

export async function GET(req: Request) {
  try {
    if (!supabase) {
      // In offline/unconfigured dev mode, return DEFAULT_CLASS_BENCHMARKS
      return NextResponse.json({ success: true, benchmarks: DEFAULT_CLASS_BENCHMARKS });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: false,
      supabaseClient: supabase
    });

    const guildId = await resolveGuildId(validatedSession);

    const { data: dbBenchmarks, error } = await supabase
      .from("class_benchmarks")
      .select("*")
      .eq("guild_id", guildId);

    if (error) {
      console.error("[GET /api/benchmarks] Error fetching from class_benchmarks:", error.message);
      // Fallback cleanly to default baseline benchmarks
      return NextResponse.json({ success: true, benchmarks: DEFAULT_CLASS_BENCHMARKS });
    }

    // Merge DB records over defaults for all 15 classes
    const benchmarkMap = new Map<ClassName, ClassBenchmark>();
    DEFAULT_CLASS_BENCHMARKS.forEach((def) => benchmarkMap.set(def.className, def));

    if (Array.isArray(dbBenchmarks)) {
      dbBenchmarks.forEach((row) => {
        const resolvedClassName: ClassName | null =
          row.class_name?.toLowerCase() === "clown"
            ? "Bard"
            : VALID_CLASS_NAMES.has(row.class_name as ClassName)
            ? (row.class_name as ClassName)
            : null;
        if (resolvedClassName) {
          benchmarkMap.set(resolvedClassName, {
            id: row.id,
            className: resolvedClassName,
            buildType: row.build_type || "Standard",
            role: row.role || "All-Rounder",
            requirements: Array.isArray(row.requirements) ? row.requirements : [],
            isApproved: true
          });
        }
      });
    }

    return NextResponse.json(
      {
        success: true,
        benchmarks: Array.from(benchmarkMap.values())
      },
      {
        headers: {
          "Cache-Control": "public, s-maxage=300, stale-while-revalidate=600"
        }
      }
    );
  } catch (err: any) {
    console.error("[GET /api/benchmarks] Unexpected error:", err);
    return NextResponse.json({ success: true, benchmarks: DEFAULT_CLASS_BENCHMARKS });
  }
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

    const user = validatedSession.user;

    // Strict role check: only GodAdmin, SuperAdmin, and Admin can edit standards
    if (!isAtLeastAdmin(user.role)) {
      return NextResponse.json(
        { success: false, error: "Forbidden: only administrators can edit class standards" },
        { status: 403 }
      );
    }

    const parsedBody = await parseJsonObjectBody(req);
    if (!parsedBody.ok) {
      return parsedBody.response;
    }

    const body = parsedBody.data;
    const {
      className: rawClassName,
      buildType: rawBuildType = "Standard",
      role: rawRole = "All-Rounder",
      requirements: rawRequirements,
      expectedUpdatedAt
    } = body;

    const normalizedRawClass = typeof rawClassName === "string" && rawClassName.toLowerCase() === "clown" ? "Bard" : rawClassName;

    if (!normalizedRawClass || typeof normalizedRawClass !== "string" || !VALID_CLASS_NAMES.has(normalizedRawClass as ClassName)) {
      return NextResponse.json(
        { success: false, error: `Invalid or unsupported class name: '${rawClassName}'` },
        { status: 400 }
      );
    }
    const className = normalizedRawClass as ClassName;

    if (!Array.isArray(rawRequirements)) {
      return NextResponse.json(
        { success: false, error: "Requirements must be an array" },
        { status: 400 }
      );
    }

    const validatedRequirements: BenchmarkRequirement[] = [];

    for (let i = 0; i < rawRequirements.length; i++) {
      const item = rawRequirements[i];
      if (!isPlainObject(item)) {
        return NextResponse.json(
          { success: false, error: `Requirement at index ${i} must be an object` },
          { status: 400 }
        );
      }

      const key = String(item.key || "").trim();
      const label = String(item.label || "").trim();
      const min = Number(item.min);
      const recommended = Number(item.recommended);
      const weight = Number(item.weight);
      const priority = String(item.priority || "Medium").trim();

      if (!key || (!VALID_METRIC_KEYS.has(key) && !/^[a-zA-Z0-9_]{2,40}$/.test(key))) {
        return NextResponse.json(
          { success: false, error: `Requirement #${i + 1} has invalid metric key '${key}'` },
          { status: 400 }
        );
      }

      if (!label || label.length > 64) {
        return NextResponse.json(
          { success: false, error: `Requirement #${i + 1} label must be 1-64 characters` },
          { status: 400 }
        );
      }

      if (!Number.isFinite(min) || min < 0) {
        return NextResponse.json(
          { success: false, error: `Requirement #${i + 1} (${label}) min threshold must be a non-negative number` },
          { status: 400 }
        );
      }

      if (!Number.isFinite(recommended) || recommended < 0) {
        return NextResponse.json(
          { success: false, error: `Requirement #${i + 1} (${label}) recommended threshold must be a non-negative number` },
          { status: 400 }
        );
      }

      if (recommended < min) {
        return NextResponse.json(
          {
            success: false,
            error: `Requirement #${i + 1} (${label}) recommended value (${recommended}) cannot be less than minimum threshold (${min})`
          },
          { status: 400 }
        );
      }

      if (!Number.isFinite(weight) || weight < 0 || weight > 100) {
        return NextResponse.json(
          { success: false, error: `Requirement #${i + 1} (${label}) weight must be between 0 and 100` },
          { status: 400 }
        );
      }

      if (!VALID_PRIORITIES.has(priority)) {
        return NextResponse.json(
          { success: false, error: `Requirement #${i + 1} (${label}) priority must be Critical, High, or Medium` },
          { status: 400 }
        );
      }

      validatedRequirements.push({
        key,
        label,
        min: Math.round(min * 1000) / 1000,
        recommended: Math.round(recommended * 1000) / 1000,
        weight: Math.round(weight),
        priority: priority as "Critical" | "High" | "Medium"
      });
    }

    const guildId = await resolveGuildId(validatedSession);
    const buildType = String(rawBuildType).slice(0, 64) || "Standard";
    const role = String(rawRole).slice(0, 32) || "All-Rounder";

    // Concurrency Check (Optimistic Locking)
    const { data: existingRow } = await supabase
      .from("class_benchmarks")
      .select("*")
      .eq("guild_id", guildId)
      .eq("class_name", className)
      .eq("build_type", buildType)
      .maybeSingle();

    if (expectedUpdatedAt && existingRow?.updated_at) {
      const existingTime = new Date(existingRow.updated_at).getTime();
      const expectedTime = new Date(String(expectedUpdatedAt)).getTime();
      if (!Number.isNaN(existingTime) && !Number.isNaN(expectedTime) && Math.abs(existingTime - expectedTime) > 1000) {
        return NextResponse.json(
          {
            success: false,
            error: "Concurrency conflict: standards have been modified by another administrator. Please refresh before saving."
          },
          { status: 409 }
        );
      }
    }

    const nowIso = new Date().toISOString();

    const { data: savedRecord, error: upsertError } = await supabase
      .from("class_benchmarks")
      .upsert(
        {
          guild_id: guildId,
          class_name: className,
          build_type: buildType,
          role,
          requirements: validatedRequirements,
          updated_at: nowIso
        },
        { onConflict: "guild_id,class_name,build_type" }
      )
      .select("*")
      .single();

    if (upsertError || !savedRecord) {
      console.error("[POST /api/benchmarks] Upsert failed:", upsertError?.message);
      return NextResponse.json(
        { success: false, error: "Failed to persist class benchmark" },
        { status: 500 }
      );
    }

    // Authoritative Audit Logging
    await logAuditEvent({
      action: "update_class_benchmark",
      category: "ADMIN",
      actorIgn: user.ign,
      guildId,
      beforeState: existingRow || null,
      afterState: savedRecord,
      details: {
        className,
        buildType,
        requirementCount: validatedRequirements.length,
        updatedBy: user.ign,
        role: user.role
      },
      mandatory: true,
      request: req
    });

    const responseBenchmark: ClassBenchmark = {
      id: savedRecord.id,
      className: savedRecord.class_name as ClassName,
      buildType: savedRecord.build_type,
      role: savedRecord.role,
      requirements: savedRecord.requirements,
      isApproved: true
    };

    return NextResponse.json({
      success: true,
      benchmark: responseBenchmark
    });
  } catch (err: any) {
    console.error("[POST /api/benchmarks] Unhandled exception:", err);
    return NextResponse.json(
      { success: false, error: "Internal server error" },
      { status: 500 }
    );
  }
}
