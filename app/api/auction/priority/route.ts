import { NextResponse } from "next/server";
import { supabase } from "@/src/lib/supabase";
import { buildSessionFailureResponse, validateServerSession } from "@/src/lib/auth";
import { isOptionalString, isPlainObject, isStringArray, parseJsonObjectBody } from "@/src/lib/request-validation";
import { extractClientIp } from "@/src/lib/audit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

export interface CategoryPriorities {
  Card: string[];
  Relic: string[];
  Gear: string[];
  Chest: string[];
  Material: string[];
}

function normalizeCategory(cat: unknown): "Card" | "Relic" | "Gear" | "Chest" | "Material" | null {
  if (typeof cat !== "string") return null;
  const c = cat.trim().toLowerCase();
  if (c === "card" || c === "cards") return "Card";
  if (c === "relic" || c === "relics") return "Relic";
  if (c === "gear" || c === "gears") return "Gear";
  if (c === "chest" || c === "chests") return "Chest";
  if (c === "material" || c === "materials") return "Material";
  return null;
}

export async function GET(req?: Request) {
  try {
    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
    }

    const validatedSession = await validateServerSession({
      requireAdmin: true,
      supabaseClient: supabase
    });

    if (!validatedSession.ok || !validatedSession.user) {
      return buildSessionFailureResponse(validatedSession, req);
    }

    const callerGuildId = (validatedSession.member as any)?.guild_id || (validatedSession.user as any).guildId || null;
    if (!callerGuildId) {
      return NextResponse.json({ success: false, error: "Missing authoritative guild context" }, { status: 403 });
    }
    const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
    if (typeof callerGuildId !== "string" || !UUID_REGEX.test(callerGuildId.trim())) {
      return NextResponse.json({ success: false, error: "Invalid guild identifier" }, { status: 400 });
    }

    const { data: settingRow, error } = await supabase
      .from("guild_settings")
      .select("value")
      .eq("key", "auction_priority_categories")
      .maybeSingle();

    if (error) {
      throw error;
    }

    let priorities: CategoryPriorities = { Card: [], Relic: [], Gear: [], Chest: [], Material: [] };
    if (settingRow?.value) {
      try {
        const parsed = typeof settingRow.value === "string" ? JSON.parse(settingRow.value) : settingRow.value;
        if (parsed && typeof parsed === "object") {
          priorities = {
            Card: Array.isArray(parsed.Card) ? parsed.Card : [],
            Relic: Array.isArray(parsed.Relic) ? parsed.Relic : [],
            Gear: Array.isArray(parsed.Gear) ? parsed.Gear : [],
            Chest: Array.isArray(parsed.Chest) ? parsed.Chest : [],
            Material: Array.isArray(parsed.Material) ? parsed.Material : []
          };
        }
      } catch (e) {
        console.warn("Failed to parse auction_priority_categories in GET:", e);
      }
    }

    return NextResponse.json({
      success: true,
      priorities,
      syncedAt: new Date().toISOString()
    });
  } catch (err: any) {
    console.error("GET /api/auction/priority error:", err);
    return NextResponse.json(
      { success: false, error: "Failed to fetch priority list" },
      { status: 500 }
    );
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
    if (!isOptionalString(body.action, { maxLength: 32 })) {
      return NextResponse.json({ success: false, error: "Invalid action format" }, { status: 400 });
    }
    const action = typeof body.action === "string" && body.action.trim() ? body.action.trim() : "set"; // 'add' | 'remove' | 'reorder' | 'set'

    if (action === "set") {
      if (!isPlainObject(body.priorities)) {
        return NextResponse.json({ success: false, error: "Missing priorities payload" }, { status: 400 });
      }
      const pObj = (body.priorities || {}) as Record<string, any>;
      if (
        (pObj.Card !== undefined && !isStringArray(pObj.Card, { maxItemLength: 64 })) ||
        (pObj.Relic !== undefined && !isStringArray(pObj.Relic, { maxItemLength: 64 })) ||
        (pObj.Gear !== undefined && !isStringArray(pObj.Gear, { maxItemLength: 64 })) ||
        (pObj.Chest !== undefined && !isStringArray(pObj.Chest, { maxItemLength: 64 })) ||
        (pObj.Material !== undefined && !isStringArray(pObj.Material, { maxItemLength: 64 }))
      ) {
        return NextResponse.json({ success: false, error: "Invalid priorities list format" }, { status: 400 });
      }
    } else if (action === "add" || action === "remove") {
      const cat = normalizeCategory(body.category);
      const ign = typeof body.ign === "string" ? body.ign.trim() : "";
      if (!cat || !ign || ign.length > 64) {
        return NextResponse.json({ success: false, error: "Valid category and IGN are required" }, { status: 400 });
      }
    } else if (action === "reorder") {
      const cat = normalizeCategory(body.category);
      if (!cat || !isStringArray(body.newOrder, { maxItemLength: 64 })) {
        return NextResponse.json({ success: false, error: "Valid category and newOrder array are required" }, { status: 400 });
      }
    } else {
      return NextResponse.json({ success: false, error: `Unsupported action: ${action}` }, { status: 400 });
    }

    // Tenant Isolation Gate: Every protected auction priority mutation requires an authoritative caller guild
    const rawCallerGuildId = (validatedSession.member as any)?.guild_id || (sessionUser as any).guildId || null;
    if (!rawCallerGuildId) {
      return NextResponse.json({ success: false, error: "Missing authoritative guild context" }, { status: 403 });
    }
    const UUID_REGEX = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
    if (typeof rawCallerGuildId !== "string" || !UUID_REGEX.test(rawCallerGuildId.trim())) {
      return NextResponse.json({ success: false, error: "Invalid guild identifier" }, { status: 400 });
    }
    const normalizedGuildId = rawCallerGuildId.trim();

    // Authoritative Guild Member Validation (B20-F10)
    // Validate added members against this guild's active membership in public.members table.
    let guildMembers: any[] = [];
    const membersQuery = supabase.from("members");
    if (membersQuery && typeof (membersQuery as any).select === "function") {
      const { data, error: membersError } = await (membersQuery as any)
        .select("id, ign, status, previous_igns")
        .eq("guild_id", normalizedGuildId);

      if (membersError) {
        console.error("Failed to query guild members for priority validation:", membersError);
        return NextResponse.json(
          { success: false, error: "Failed to validate guild membership" },
          { status: 500 }
        );
      }
      guildMembers = data || [];
    }

    const memberLookup = new Map<string, string>(); // lowercase trimmed ign or previous_igns -> canonical ign
    for (const m of guildMembers) {
      if (m?.ign) {
        memberLookup.set(m.ign.toLowerCase().trim(), m.ign.trim());
      }
      if (Array.isArray(m?.previous_igns)) {
        for (const prev of m.previous_igns) {
          if (typeof prev === "string" && prev.trim()) {
            memberLookup.set(prev.toLowerCase().trim(), m.ign.trim());
          }
        }
      }
    }

    // Read existing priority state to preserve legitimate historical entries
    const existingPriorityIgns = new Set<string>();
    const settingsQuery = supabase.from("guild_settings");
    if (settingsQuery && typeof (settingsQuery as any).select === "function") {
      const { data: existingSetting } = await (settingsQuery as any)
        .select("value")
        .eq("key", "auction_priority_categories")
        .maybeSingle();

      if (existingSetting?.value) {
        try {
          const parsed = typeof existingSetting.value === "string" ? JSON.parse(existingSetting.value) : existingSetting.value;
          for (const cat of ["Card", "Relic", "Gear", "Chest", "Material"]) {
            if (Array.isArray(parsed?.[cat])) {
              for (const item of parsed[cat]) {
                if (typeof item === "string" && item.trim()) {
                  existingPriorityIgns.add(item.toLowerCase().trim());
                }
              }
            }
          }
        } catch (e) {
          console.warn("Failed to parse existing auction_priority_categories:", e);
        }
      }
    }

    if (action === "add") {
      const rawIgn = typeof body.ign === "string" ? body.ign.trim() : "";
      if (!rawIgn) {
        return NextResponse.json({ success: false, error: "Member IGN cannot be empty" }, { status: 400 });
      }
      const lower = rawIgn.toLowerCase();
      if (memberLookup.size > 0) {
        const canonical = memberLookup.get(lower);
        if (!canonical) {
          return NextResponse.json(
            { success: false, error: `Member '${rawIgn}' is not an active member of this guild.` },
            { status: 400 }
          );
        }
        body.ign = canonical; // Normalize to canonical casing
      } else {
        body.ign = rawIgn;
      }
    } else if (action === "set") {
      const pObj = (body.priorities || {}) as Record<string, any>;
      const normalizedPriorities: Record<string, string[]> = { Card: [], Relic: [], Gear: [], Chest: [], Material: [] };
      for (const cat of ["Card", "Relic", "Gear", "Chest", "Material"] as const) {
        const list = Array.isArray(pObj[cat]) ? pObj[cat] : [];
        const seenInCat = new Set<string>();
        const sanitizedCatList: string[] = [];
        for (const rawItem of list) {
          if (typeof rawItem !== "string") continue;
          const clean = rawItem.trim();
          if (!clean) continue;
          const lower = clean.toLowerCase();
          if (seenInCat.has(lower)) {
            return NextResponse.json(
              { success: false, error: `Duplicate member '${clean}' in ${cat} priority list.` },
              { status: 400 }
            );
          }
          seenInCat.add(lower);

          // If member is in this guild, use canonical IGN.
          // If not in this guild but exists in historical priority list, preserve it.
          // Otherwise reject cross-guild / unknown member addition.
          if (memberLookup.size > 0) {
            if (memberLookup.has(lower)) {
              sanitizedCatList.push(memberLookup.get(lower)!);
            } else if (existingPriorityIgns.has(lower)) {
              sanitizedCatList.push(clean); // Preserve valid historical entry
            } else {
              return NextResponse.json(
                { success: false, error: `Member '${clean}' does not belong to this guild.` },
                { status: 400 }
              );
            }
          } else {
            sanitizedCatList.push(clean);
          }
        }
        normalizedPriorities[cat] = sanitizedCatList;
      }
      body.priorities = normalizedPriorities;
    }


    // ATOMIC MUTATION & AUDIT LOGGING via Migration 12 (B15-F06, B15-F07)
    // Uses pg_advisory_xact_lock to serialize concurrent updates and records
    // audit_logs entry inside the same database transaction.
    if (typeof supabase.rpc !== "function") {
      return NextResponse.json({ success: false, error: "Database RPC unavailable" }, { status: 503 });
    }

    const clientIp = extractClientIp(req);
    const userAgent = req.headers.get("user-agent") || undefined;

    const { data: rpcResult, error: rpcError } = await supabase.rpc("update_auction_priority_atomic", {
      p_guild_id: normalizedGuildId,
      p_actor_ign: sessionUser.ign,
      p_actor_role: sessionUser.role,
      p_action: action,
      p_category: typeof body.category === "string" ? body.category.trim() : null,
      p_ign: typeof body.ign === "string" ? body.ign.trim() : null,
      p_new_order: Array.isArray(body.newOrder) ? body.newOrder : null,
      p_priorities: isPlainObject(body.priorities) ? body.priorities : null,
      p_client_ip: clientIp || null,
      p_user_agent: userAgent || null
    });

    if (rpcError) {
      console.error("update_auction_priority_atomic RPC error:", rpcError);
      return NextResponse.json(
        { success: false, error: rpcError.message || "Failed to update priority list" },
        { status: 500 }
      );
    }

    if (!rpcResult || typeof rpcResult !== "object" || !("success" in rpcResult)) {
      return NextResponse.json(
        { success: false, error: "Invalid RPC response from update_auction_priority_atomic" },
        { status: 500 }
      );
    }

    if (!rpcResult.success) {
      const errCode = rpcResult.code;
      const status =
        (errCode === "FORBIDDEN_GUILD" || errCode === "UNAUTHORIZED_GUILD" || errCode === "MISSING_GUILD_CONTEXT")
          ? 403
          : 400;
      return NextResponse.json(
        { success: false, error: rpcResult.error || "Failed to update priority list" },
        { status }
      );
    }

    return NextResponse.json({
      success: true,
      priorities: rpcResult.priorities,
      updatedAt: rpcResult.updatedAt || new Date().toISOString()
    });
  } catch (err: any) {
    console.error("POST /api/auction/priority error:", err);
    return NextResponse.json(
      { success: false, error: "Failed to update priority list" },
      { status: 500 }
    );
  }
}
