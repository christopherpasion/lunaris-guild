/**
 * Symmetric Discord Role Lifecycle Helper for RONW Member Status Transitions
 *
 * Enforces:
 * 1. Inactive / Retired -> Active:
 *    - Re-adds @Member - RONW (1526892371487227924) unless user holds @ROMC Member (1340143822113476650)
 *    - Removes @Visitor (1356638905910296749) if present
 *    - Syncs the member's current RONW Class Role (ignoring ROMC/managed roles)
 * 2. Active -> Inactive / Retired:
 *    - Removes @Member - RONW (1526892371487227924) if present
 *    - Removes any RONW Class Roles held by the user
 *    - Adds @Visitor (1356638905910296749) unless user holds @ROMC Member or a Unified Officer role
 */

import { invalidateGuildRevalidationCache } from "@/src/lib/auth";
import { CANONICAL_CLASS_NAMES, legacyClassNames, normalizeSavedClassName } from "@/src/lib/class-names";
import {
  addDiscordMemberRole,
  getDiscordGuildMember,
  getDiscordGuildRoles,
  purgeDiscordBotDmsForUser,
  removeDiscordMemberRole,
} from "@/src/lib/discord-rest";

export const DEFAULT_DISCORD_GUILD_ID = "1313387745241989181";
export const DEFAULT_MEMBER_RONW_ROLE_ID = "1526892371487227924";
export const DEFAULT_MEMBER_ROMC_ROLE_ID = "1340143822113476650";
export const DEFAULT_VISITOR_ROLE_ID = "1356638905910296749";

export const UNIFIED_OFFICER_ROLE_IDS = new Set([
  "1313389172643463209", // Primary Officer
  "1559808903665946634", // Recruiter / Job Change Reviewer
  "1559809488637268029", // Bot Moderator
  "1527203718595088434", // Legacy ROW Officer
  "1533493352043909395", // Legacy ROW Warden
  "1556059862348202077", // Legacy ROW Officer
]);

export interface DiscordGuildRole {
  id: string;
  name: string;
  managed?: boolean;
}

export interface DiscordRoleSyncOutcome {
  attempted: boolean;
  synced: boolean;
  reason?: string;
  rolesAdded: string[];
  rolesRemoved: string[];
  dmsPurgedCount?: number;
  skippedForRomcExclusivity?: boolean;
}

function getRoleSyncConfig() {
  return {
    guildId: (process.env.DISCORD_GUILD_ID || process.env.GUILD_ID || DEFAULT_DISCORD_GUILD_ID).trim(),
    botToken: (process.env.DISCORD_BOT_TOKEN || "").trim(),
    ronwRoleId: (process.env.MEMBER_RONW_ROLE_ID || process.env.MEMBER_ROLE_ID || DEFAULT_MEMBER_RONW_ROLE_ID).trim(),
    romcRoleId: (process.env.MEMBER_ROMC_ROLE_ID || DEFAULT_MEMBER_ROMC_ROLE_ID).trim(),
    visitorRoleId: (process.env.VISITOR_ROLE_ID || DEFAULT_VISITOR_ROLE_ID).trim(),
  };
}

function isValidSnowflake(val?: string | null): val is string {
  return typeof val === "string" && /^\d{5,22}$/.test(val.trim());
}

/**
 * Builds the set of lowercase search terms for a canonical class (plus its legacy aliases).
 */
function buildClassSearchTerms(className: string): string[] {
  const canonical = normalizeSavedClassName(className) || className.trim();
  const terms = new Set<string>([canonical.toLowerCase()]);
  for (const [legacyKey, mappedCanonical] of Object.entries(legacyClassNames)) {
    if (mappedCanonical.toLowerCase() === canonical.toLowerCase()) {
      terms.add(legacyKey.toLowerCase());
    }
  }
  return Array.from(terms);
}

/**
 * Returns true if a guild role represents ANY RONW class role (excluding ROMC and division/managed roles).
 */
function isAnyRonwClassRole(
  role: DiscordGuildRole,
  protectedRoleIds: Set<string>
): boolean {
  if (!role || role.managed || protectedRoleIds.has(role.id)) return false;
  const rName = (role.name || "").trim().toLowerCase();
  if (!rName || rName.includes("romc")) return false;

  for (const canonical of CANONICAL_CLASS_NAMES) {
    const terms = buildClassSearchTerms(canonical);
    for (const term of terms) {
      if (
        rName === term ||
        rName === `${term} - ronw` ||
        rName === `${term} - row` ||
        rName === `${term} (ronw)` ||
        rName === `${term} (row)` ||
        rName === `ronw - ${term}` ||
        rName === `row - ${term}`
      ) {
        return true;
      }
    }
  }
  return false;
}

/**
 * Resolves the Discord guild role for a specific RONW class name, preferring explicit RONW-scoped role names
 * before falling back to exact canonical/legacy class names (matching cogs/lunaris_onboarding.py).
 */
export function findTargetRonwClassRole(
  guildRoles: DiscordGuildRole[],
  className: string,
  protectedRoleIds: Set<string>
): DiscordGuildRole | null {
  const trimmed = (className || "").trim();
  if (!trimmed) return null;

  const terms = buildClassSearchTerms(trimmed);
  const scopedPatterns: string[] = [];
  for (const term of terms) {
    scopedPatterns.push(
      `${term} - ronw`,
      `${term} - row`,
      `${term} (ronw)`,
      `${term} (row)`,
      `ronw - ${term}`,
      `row - ${term}`
    );
  }

  for (const r of guildRoles) {
    if (!r || r.managed || protectedRoleIds.has(r.id)) continue;
    const rLow = (r.name || "").trim().toLowerCase();
    if (!rLow || rLow.includes("romc")) continue;
    if (scopedPatterns.includes(rLow)) {
      return r;
    }
  }

  for (const r of guildRoles) {
    if (!r || r.managed || protectedRoleIds.has(r.id)) continue;
    const rLow = (r.name || "").trim().toLowerCase();
    if (!rLow || rLow.includes("romc")) continue;
    if (terms.includes(rLow)) {
      return r;
    }
  }

  return null;
}

export async function fetchDiscordGuildRolesSafe(
  guildId?: string,
  botToken?: string
): Promise<DiscordGuildRole[] | null> {
  const cfg = getRoleSyncConfig();
  const effectiveGuild = guildId || cfg.guildId;
  const effectiveToken = botToken ?? cfg.botToken;
  if (!effectiveGuild || !effectiveToken) return null;

  try {
    const res = await getDiscordGuildRoles(effectiveGuild, { botToken: effectiveToken });
    if (!res.ok) return null;
    const data = await res.json();
    return Array.isArray(data) ? data : null;
  } catch {
    return null;
  }
}

/**
 * Re-adds @Member - RONW, removes @Visitor, and syncs the member's RONW Class Role
 * when transitioning from Inactive/Retired -> Active.
 */
export async function syncMemberReactivationRoles(params: {
  discordId?: string | null;
  ign: string;
  mainClass?: string | null;
  actorIgn?: string;
  guildRolesCache?: DiscordGuildRole[] | null;
}): Promise<DiscordRoleSyncOutcome> {
  const cfg = getRoleSyncConfig();
  const cleanDiscordId = typeof params.discordId === "string" ? params.discordId.trim() : "";

  if (!isValidSnowflake(cleanDiscordId) || !cfg.botToken || !cfg.guildId) {
    return {
      attempted: false,
      synced: false,
      reason: "unconfigured_or_missing_discord_id",
      rolesAdded: [],
      rolesRemoved: [],
    };
  }

  const rolesAdded: string[] = [];
  const rolesRemoved: string[] = [];
  const actorLabel = params.actorIgn || "Admin";

  try {
    const memberRes = await getDiscordGuildMember(cfg.guildId, cleanDiscordId, {
      botToken: cfg.botToken,
    });
    if (!memberRes.ok) {
      return {
        attempted: true,
        synced: false,
        reason: `member_lookup_${memberRes.status}`,
        rolesAdded,
        rolesRemoved,
      };
    }

    const memberData: { roles?: string[] } = await memberRes.json();
    const heldRoles = new Set(memberData.roles || []);
    const hasRomc = Boolean(cfg.romcRoleId && heldRoles.has(cfg.romcRoleId));

    // 1. Re-add @Member - RONW (strictly respecting ROMC 1-division exclusivity)
    if (!hasRomc && cfg.ronwRoleId && !heldRoles.has(cfg.ronwRoleId)) {
      const addRonwRes = await addDiscordMemberRole(
        cfg.guildId,
        cleanDiscordId,
        cfg.ronwRoleId,
        `LUNARIS Reactivated to Active (${params.ign}) by ${actorLabel}`,
        { botToken: cfg.botToken }
      );
      if (addRonwRes.ok) {
        rolesAdded.push(cfg.ronwRoleId);
        heldRoles.add(cfg.ronwRoleId);
      }
    }

    // 2. Remove @Visitor if present
    if (cfg.visitorRoleId && heldRoles.has(cfg.visitorRoleId)) {
      const remVisRes = await removeDiscordMemberRole(
        cfg.guildId,
        cleanDiscordId,
        cfg.visitorRoleId,
        `LUNARIS Reactivated from Visitor (${params.ign}) by ${actorLabel}`,
        { botToken: cfg.botToken }
      );
      if (remVisRes.ok) {
        rolesRemoved.push(cfg.visitorRoleId);
        heldRoles.delete(cfg.visitorRoleId);
      }
    }

    // 3. Sync RONW Class Role (only when not holding @ROMC Member)
    if (!hasRomc && params.mainClass) {
      const guildRoles =
        params.guildRolesCache !== undefined
          ? params.guildRolesCache
          : await fetchDiscordGuildRolesSafe(cfg.guildId, cfg.botToken);

      if (guildRoles && guildRoles.length > 0) {
        const protectedIds = new Set(
          [cfg.ronwRoleId, cfg.romcRoleId, cfg.visitorRoleId, ...Array.from(UNIFIED_OFFICER_ROLE_IDS)].filter(Boolean)
        );
        const targetClassRole = findTargetRonwClassRole(guildRoles, params.mainClass, protectedIds);

        for (const r of guildRoles) {
          if (
            heldRoles.has(r.id) &&
            isAnyRonwClassRole(r, protectedIds) &&
            (!targetClassRole || r.id !== targetClassRole.id)
          ) {
            const remClsRes = await removeDiscordMemberRole(
              cfg.guildId,
              cleanDiscordId,
              r.id,
              `LUNARIS Reactivation Class Sync (${params.ign}): Removing ${r.name}`,
              { botToken: cfg.botToken }
            );
            if (remClsRes.ok) {
              rolesRemoved.push(r.id);
              heldRoles.delete(r.id);
            }
          }
        }

        if (targetClassRole && !heldRoles.has(targetClassRole.id)) {
          const addClsRes = await addDiscordMemberRole(
            cfg.guildId,
            cleanDiscordId,
            targetClassRole.id,
            `LUNARIS Reactivation Class Sync (${params.ign}): Assigning ${targetClassRole.name}`,
            { botToken: cfg.botToken }
          );
          if (addClsRes.ok) {
            rolesAdded.push(targetClassRole.id);
            heldRoles.add(targetClassRole.id);
          }
        }
      }
    }

    try {
      invalidateGuildRevalidationCache(cleanDiscordId);
    } catch {
      // Ignore in mocked test environments
    }

    return {
      attempted: true,
      synced: true,
      rolesAdded,
      rolesRemoved,
      skippedForRomcExclusivity: hasRomc,
    };
  } catch (err: any) {
    console.warn(`[DiscordRoleSync] Failed to sync reactivation roles for ${params.ign} (${cleanDiscordId}):`, err);
    return {
      attempted: true,
      synced: false,
      reason: err?.message || "discord_sync_exception",
      rolesAdded,
      rolesRemoved,
    };
  }
}

/**
 * Removes @Member - RONW and RONW Class Roles, and adds @Visitor (unless user holds @ROMC Member or an Officer role)
 * when transitioning from Active -> Inactive/Retired.
 */
export async function syncMemberDeactivationRoles(params: {
  discordId?: string | null;
  ign: string;
  actorIgn?: string;
  guildRolesCache?: DiscordGuildRole[] | null;
}): Promise<DiscordRoleSyncOutcome> {
  const cfg = getRoleSyncConfig();
  const cleanDiscordId = typeof params.discordId === "string" ? params.discordId.trim() : "";

  if (!isValidSnowflake(cleanDiscordId) || !cfg.botToken || !cfg.guildId) {
    return {
      attempted: false,
      synced: false,
      reason: "unconfigured_or_missing_discord_id",
      rolesAdded: [],
      rolesRemoved: [],
    };
  }

  const rolesAdded: string[] = [];
  const rolesRemoved: string[] = [];
  const actorLabel = params.actorIgn || "Admin";

  try {
    const memberRes = await getDiscordGuildMember(cfg.guildId, cleanDiscordId, {
      botToken: cfg.botToken,
    });
    if (!memberRes.ok) {
      let dmsPurgedCount = 0;
      if (memberRes.status === 404) {
        // User already left the Discord server -> still purge bot DMs
        dmsPurgedCount = await purgeDiscordBotDmsForUser(cleanDiscordId, {
          botToken: cfg.botToken,
        });
      }
      return {
        attempted: true,
        synced: memberRes.status === 404 && dmsPurgedCount > 0,
        reason: `member_lookup_${memberRes.status}`,
        rolesAdded,
        rolesRemoved,
        dmsPurgedCount,
      };
    }

    const memberData: { roles?: string[] } = await memberRes.json();
    const heldRoles = new Set(memberData.roles || []);

    // 1. Remove @Member - RONW if held
    if (cfg.ronwRoleId && heldRoles.has(cfg.ronwRoleId)) {
      const remRonwRes = await removeDiscordMemberRole(
        cfg.guildId,
        cleanDiscordId,
        cfg.ronwRoleId,
        `LUNARIS Marked Inactive (${params.ign}) by ${actorLabel}`,
        { botToken: cfg.botToken }
      );
      if (remRonwRes.ok) {
        rolesRemoved.push(cfg.ronwRoleId);
        heldRoles.delete(cfg.ronwRoleId);
      }
    }

    // 2. Remove held RONW Class Roles
    const guildRoles =
      params.guildRolesCache !== undefined
        ? params.guildRolesCache
        : await fetchDiscordGuildRolesSafe(cfg.guildId, cfg.botToken);

    if (guildRoles && guildRoles.length > 0) {
      const protectedIds = new Set(
        [cfg.ronwRoleId, cfg.romcRoleId, cfg.visitorRoleId, ...Array.from(UNIFIED_OFFICER_ROLE_IDS)].filter(Boolean)
      );
      for (const r of guildRoles) {
        if (heldRoles.has(r.id) && isAnyRonwClassRole(r, protectedIds)) {
          const remClsRes = await removeDiscordMemberRole(
            cfg.guildId,
            cleanDiscordId,
            r.id,
            `LUNARIS Marked Inactive (${params.ign}): Removing ${r.name}`,
            { botToken: cfg.botToken }
          );
          if (remClsRes.ok) {
            rolesRemoved.push(r.id);
            heldRoles.delete(r.id);
          }
        }
      }
    }

    // 3. Assign @Visitor and purge bot DMs only if member does not hold @ROMC Member or any Officer role
    const hasRomc = Boolean(cfg.romcRoleId && heldRoles.has(cfg.romcRoleId));
    const hasOfficer = Array.from(UNIFIED_OFFICER_ROLE_IDS).some((id) => heldRoles.has(id));
    let dmsPurgedCount = 0;
    if (!hasRomc && !hasOfficer) {
      if (cfg.visitorRoleId && !heldRoles.has(cfg.visitorRoleId)) {
        const addVisRes = await addDiscordMemberRole(
          cfg.guildId,
          cleanDiscordId,
          cfg.visitorRoleId,
          `LUNARIS Demoted to Visitor after Inactive transition (${params.ign}) by ${actorLabel}`,
          { botToken: cfg.botToken }
        );
        if (addVisRes.ok) {
          rolesAdded.push(cfg.visitorRoleId);
          heldRoles.add(cfg.visitorRoleId);
        }
      }

      dmsPurgedCount = await purgeDiscordBotDmsForUser(cleanDiscordId, {
        botToken: cfg.botToken,
      });
    }

    try {
      invalidateGuildRevalidationCache(cleanDiscordId);
    } catch {
      // Ignore in mocked test environments
    }

    return {
      attempted: true,
      synced: true,
      rolesAdded,
      rolesRemoved,
      dmsPurgedCount,
      skippedForRomcExclusivity: hasRomc,
    };
  } catch (err: any) {
    console.warn(`[DiscordRoleSync] Failed to sync deactivation roles for ${params.ign} (${cleanDiscordId}):`, err);
    return {
      attempted: true,
      synced: false,
      reason: err?.message || "discord_sync_exception",
      rolesAdded,
      rolesRemoved,
    };
  }
}
