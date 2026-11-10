import { NextResponse } from "next/server";
import { buildSessionFailureResponse, isAtLeastAdmin, validateServerSession } from "@/src/lib/auth";
import { resolveAuthenticatedMemberRecord } from "@/src/lib/auth-policy";
import { isOptionalBoolean, isOptionalString, isPlainObject, parseJsonObjectBody } from "@/src/lib/request-validation";
import { parseStrictNumeric } from "@/src/lib/numeric-stats";
import { isTrailblazerOrHigherTitle } from "@/src/lib/guild-import";
import { supabase } from "@/src/lib/supabase";
import { logAuditEvent } from "@/src/lib/audit";
import {
  buildRateLimitFailureResponse,
  enforceAuthRateLimit,
  resolveRateLimitClientSource
} from "@/src/lib/rate-limit";
import { validateRequestOrigin } from "@/src/lib/origin-validation";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  try {
    const originCheck = validateRequestOrigin(request);
    if (!originCheck.ok) {
      return originCheck.response!;
    }

    if (!supabase) {
      return NextResponse.json({ success: false, error: "Database unconfigured" }, { status: 500 });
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
      return NextResponse.json({ success: false, error: "Invalid session" }, { status: 401 });
    }

    if (typeof (supabase as { rpc?: unknown }).rpc === "function" || process.env.NODE_ENV !== "test") {
      const clientSource = resolveRateLimitClientSource(request);
      const rateLimit = await enforceAuthRateLimit(supabase, [
        {
          scope: "member_stats_post_user",
          discriminator: `user:${user.id || user.discordId || user.ign}`,
          maxAttempts: 20,
          windowSeconds: 900,
          blockSeconds: 900
        },
        {
          scope: "member_stats_post_ip",
          discriminator: clientSource.sourceId,
          maxAttempts: 40,
          windowSeconds: 900,
          blockSeconds: 900
        }
      ]);
      if (!rateLimit.ok) {
        return buildRateLimitFailureResponse(
          rateLimit,
          "Too many combat statistics update attempts. Please wait 15 minutes before submitting again."
        );
      }
    }

    const parsedBody = await parseJsonObjectBody(request, { maxBytes: 25 * 1024 * 1024 });
    if (!parsedBody.ok) {
      return parsedBody.response;
    }
    const body = parsedBody.data;
    const {
      memberId: rawMemberId,
      stats: rawStats = {},
      screenshotUrl,
      screenshotUrls,
      attachments,
      buildType,
      hasUltimate,
      hasHydra,
      hasSkelWorker,
      censusResponse
    } = body;

    // Field-specific top-level validation (TASK-STATS-PROOF-FIX)
    if (!isPlainObject(rawStats)) {
      return NextResponse.json({ success: false, error: "stats must be a valid object." }, { status: 400 });
    }
    if (!isOptionalString(rawMemberId, { maxLength: 64 })) {
      return NextResponse.json({ success: false, error: "memberId must be a valid string identifier (max 64 characters)." }, { status: 400 });
    }
    if (!isOptionalString(buildType, { maxLength: 64 })) {
      return NextResponse.json({ success: false, error: "buildType must be a string (max 64 characters)." }, { status: 400 });
    }
    if (!isOptionalString(censusResponse, { maxLength: 64 })) {
      return NextResponse.json({ success: false, error: "censusResponse must be a string (max 64 characters)." }, { status: 400 });
    }
    if (!isOptionalBoolean(hasUltimate)) {
      return NextResponse.json({ success: false, error: "hasUltimate must be a boolean." }, { status: 400 });
    }
    if (!isOptionalBoolean(hasHydra)) {
      return NextResponse.json({ success: false, error: "hasHydra must be a boolean." }, { status: 400 });
    }
    if (!isOptionalBoolean(hasSkelWorker)) {
      return NextResponse.json({ success: false, error: "hasSkelWorker must be a boolean." }, { status: 400 });
    }

    // Collect candidate screenshots (supporting multi-screenshot proofs and single screenshot backward-compatibility)
    const candidateScreenshots: string[] = [];
    if (Array.isArray(screenshotUrls)) {
      for (const item of screenshotUrls) {
        if (typeof item === "string" && item.trim()) {
          candidateScreenshots.push(item.trim());
        }
      }
    } else if (Array.isArray(attachments)) {
      for (const item of attachments) {
        if (typeof item === "string" && item.trim()) {
          candidateScreenshots.push(item.trim());
        } else if (item && typeof item === "object") {
          const u = (item as any).url || (item as any).dataUrl || (item as any).previewUrl || (item as any).base64;
          if (typeof u === "string" && u.trim()) {
            candidateScreenshots.push(u.trim());
          }
        }
      }
    } else if (screenshotUrl !== undefined && screenshotUrl !== null && screenshotUrl !== "") {
      if (typeof screenshotUrl !== "string") {
        return NextResponse.json({ success: false, error: "screenshotUrl must be a string." }, { status: 400 });
      }
      if (screenshotUrl.trim()) {
        candidateScreenshots.push(screenshotUrl.trim());
      }
    }

    if (typeof screenshotUrl === "string" && screenshotUrl.trim() && !candidateScreenshots.includes(screenshotUrl.trim())) {
      candidateScreenshots.unshift(screenshotUrl.trim());
    }

    if (candidateScreenshots.length > 10) {
      return NextResponse.json(
        { success: false, error: "A proof submission may include at most 10 screenshots." },
        { status: 400 }
      );
    }

    // Validate each candidate screenshot attachment
    for (const shot of candidateScreenshots) {
      if (typeof shot !== "string") {
        return NextResponse.json({ success: false, error: "screenshotUrl must be a string." }, { status: 400 });
      }
      if (shot.length > 15 * 1024 * 1024) {
        return NextResponse.json({ success: false, error: "screenshotUrl exceeds the maximum allowed size of 15MB." }, { status: 400 });
      }
      const isHttp = /^https?:\/\/.+/i.test(shot);
      const isDataUrl = /^data:image\/(?:png|jpeg|jpg|webp);base64,/i.test(shot);
      const isStoragePath = typeof shot === "string" && shot.startsWith("proofs/");

      if (isStoragePath) {
        if (shot.includes("..") || shot.includes("//") || shot.includes("\\")) {
          return NextResponse.json({ success: false, error: "Invalid screenshot path parameter." }, { status: 400 });
        }
      }

      if (!isHttp && !isDataUrl && !isStoragePath) {
        return NextResponse.json(
          { success: false, error: "screenshotUrl must be a valid HTTP(S) URL or base64 image data URL (PNG, JPEG, WEBP)." },
          { status: 400 }
        );
      }

      // If base64 data URL, validate image signature (magic bytes) to prevent malicious or malformed uploads
      if (isDataUrl) {
        const commaIdx = shot.indexOf(",");
        if (commaIdx === -1) {
          return NextResponse.json({ success: false, error: "Malformed screenshot data URL." }, { status: 400 });
        }
        const mimeMatch = shot.slice(0, commaIdx).match(/data:image\/(png|jpeg|jpg|webp)/i);
        const declaredMime = mimeMatch ? mimeMatch[1].toLowerCase() : "";
        const base64Content = shot.slice(commaIdx + 1);
        const headerBuffer = Buffer.from(base64Content.slice(0, 64), "base64");

        let signatureValid = false;
        if (declaredMime === "jpeg" || declaredMime === "jpg") {
          signatureValid = headerBuffer.length >= 3 && headerBuffer[0] === 0xff && headerBuffer[1] === 0xd8 && headerBuffer[2] === 0xff;
        } else if (declaredMime === "png") {
          signatureValid = headerBuffer.length >= 4 && headerBuffer[0] === 0x89 && headerBuffer[1] === 0x50 && headerBuffer[2] === 0x4e && headerBuffer[3] === 0x47;
        } else if (declaredMime === "webp") {
          signatureValid = headerBuffer.length >= 12 &&
            headerBuffer.subarray(0, 4).toString("ascii") === "RIFF" &&
            headerBuffer.subarray(8, 12).toString("ascii") === "WEBP";
        }

        if (!signatureValid) {
          return NextResponse.json(
            { success: false, error: `Invalid screenshot file signature: image contents do not match declared ${declaredMime.toUpperCase()} format.` },
            { status: 400 }
          );
        }
      }
    }

    // Reject nested objects/arrays inside stats values, but allow numbers, strings, and booleans.
    // Server-managed internal metadata fields are stripped/ignored from this check.
    const SERVER_MANAGED_STAT_KEYS = new Set([
      "screenshot_urls",
      "screenshot_url",
      "submitted_at",
      "proof_status",
      "review_status",
      "updated_by_admin",
      "admin_ign"
    ]);

    for (const [key, val] of Object.entries(rawStats)) {
      if (SERVER_MANAGED_STAT_KEYS.has(key)) continue;
      if (val !== null && val !== undefined && typeof val !== "number" && typeof val !== "string" && typeof val !== "boolean") {
        return NextResponse.json(
          { success: false, error: `Invalid value for stat field '${key}'. Expected number, string, or boolean.` },
          { status: 400 }
        );
      }
    }
    const stats = rawStats as Record<string, any>;

    const isAdminCaller = isAtLeastAdmin(user.role);

    // Reject non-admin attempting to pass memberId
    if (typeof rawMemberId === "string" && rawMemberId.trim() && !isAdminCaller) {
      return NextResponse.json(
        { success: false, error: "Access Denied: Only administrators can update member statistics by memberId." },
        { status: 403 }
      );
    }

    // 1. Authoritative Identity Resolution & Authorization
    let member: {
      id: string;
      ign: string;
      build_type?: string | null;
      discord_id?: string | null;
    } | null = null;

    if (isAdminCaller && typeof rawMemberId === "string" && rawMemberId.trim()) {
      const { data: foundMember, error: findErr } = await supabase
        .from("members")
        .select("id, ign, build_type, discord_id")
        .eq("id", rawMemberId.trim())
        .maybeSingle();

      if (findErr || !foundMember) {
        return NextResponse.json({ success: false, error: "Member not found on roster" }, { status: 404 });
      }
      member = foundMember;
    } else {
      // Self-service resolution: resolve authenticated member's authoritative identity
      const memberLookup = await resolveAuthenticatedMemberRecord<{
        id: string;
        ign: string;
        build_type?: string | null;
        discord_id?: string | null;
      }>({
        supabaseClient: supabase,
        selectColumns: "id, ign, build_type, discord_id",
        sessionUser: user
      });

      if (memberLookup.conflict || memberLookup.ambiguous) {
        return NextResponse.json(
          { success: false, error: "Access Denied: Member profile is bound to a conflicting identity." },
          { status: 403 }
        );
      }

      member = memberLookup.member;
      if (!member) {
        return NextResponse.json(
          { success: false, error: "Member profile not found on roster" },
          { status: 404 }
        );
      }
    }

    // 2. Fetch latest approved stats for this member to support non-destructive partial updates (B14-F05)
    let previousStats: Record<string, any> = {};
    const { data: statCandidate } = await supabase
      .from("member_stats")
      .select("stats, source, captured_at")
      .eq("member_id", member.id)
      .order("captured_at", { ascending: false })
      .limit(1)
      .maybeSingle();

    const isRejectedCandidate =
      statCandidate &&
      isPlainObject(statCandidate.stats) &&
      statCandidate.stats.proof_status === "rejected";
    const latestStatRow = statCandidate && !isRejectedCandidate ? statCandidate : null;
    if (latestStatRow && isPlainObject(latestStatRow.stats)) {
      previousStats = latestStatRow.stats as Record<string, any>;
    }

    // Concurrency Check: Prevent silent overwrite if a newer snapshot exists than client expected
    const rawExpectedCapturedAt = body.expectedCapturedAt || body.lastCapturedAt;
    const expectedCapturedAt =
      typeof rawExpectedCapturedAt === "string" || typeof rawExpectedCapturedAt === "number"
        ? rawExpectedCapturedAt
        : null;
    if (expectedCapturedAt && latestStatRow?.captured_at) {
      const dbTime = new Date(latestStatRow.captured_at).getTime();
      const clientTime = new Date(expectedCapturedAt).getTime();
      if (!isNaN(dbTime) && !isNaN(clientTime) && dbTime > clientTime) {
        return NextResponse.json(
          {
            success: false,
            error: "Conflict: Newer statistics have already been recorded for this member. Please refresh before saving."
          },
          { status: 409 }
        );
      }
    }

    // Helper to strictly parse user input or fall back to previous stats (B14-F04, B14-F05)
    const parseField = (
      fieldName: string,
      options: {
        allowNegative?: boolean;
        allowDecimal?: boolean;
        isPercentage?: boolean;
        min?: number;
        max?: number;
        fallback?: number;
      } = {}
    ): number => {
      const { fallback = 0, ...parseOpts } = options;
      let rawVal = stats[fieldName];

      // Support common field aliases (camelCase, snake_case, short names)
      if (rawVal === undefined) {
        if (fieldName === "patk") rawVal = stats.base_atk ?? stats.atk ?? stats.p_atk ?? stats.patk;
        else if (fieldName === "matk") rawVal = stats.base_matk ?? stats.m_atk ?? stats.matk;
        else if (fieldName === "defense") rawVal = stats.def ?? stats.p_def ?? stats.pdef ?? stats.defense;
        else if (fieldName === "magicDefense") rawVal = stats.mdef ?? stats.m_def ?? stats.magicDefense;
        else if (fieldName === "gearRating") rawVal = stats.gear_rating ?? stats.gearRating;
        else if (fieldName === "physicalDamageBonus") rawVal = stats.pdmg_bonus ?? stats.pdmgBonus;
        else if (fieldName === "magicDamageBonus") rawVal = stats.mdmg_bonus ?? stats.mdmgBonus;
        else if (fieldName === "physicalAttackPercent") rawVal = stats.atk_percent ?? stats.physicalAttackPercent;
        else if (fieldName === "magicAttackPercent") rawVal = stats.matk_percent ?? stats.magicAttackPercent;
        else if (fieldName === "demiHumanDamage") rawVal = stats.demi_human_dmg ?? stats.demiHumanDamage;
        else if (fieldName === "mediumDamage") rawVal = stats.medium_dmg ?? stats.mediumDamage;
        else if (fieldName === "physicalDamageReduction") rawVal = stats.pdmg_reduction ?? stats.physicalDamageReduction;
        else if (fieldName === "magicDamageReduction") rawVal = stats.mdmg_reduction ?? stats.magicDamageReduction;
        else if (fieldName === "mediumReduction") rawVal = stats.medium_reduction ?? stats.mediumReduction;
        else if (fieldName === "demiHumanReduction") rawVal = stats.demi_human_reduction ?? stats.demiHumanReduction;
        else if (fieldName === "dmgRedDruid") rawVal = stats.reduction_druid ?? stats.dmgRedDruid;
        else if (fieldName === "dmgRedMerch") rawVal = stats.reduction_merchant ?? stats.dmgRedMerch;
        else if (fieldName === "dmgRedMage") rawVal = stats.reduction_mage ?? stats.dmgRedMage;
      }

      const parsed = parseStrictNumeric(rawVal, { fieldName, ...parseOpts });
      if (!parsed.ok) {
        throw new Error(parsed.error || `Invalid value for ${fieldName}`);
      }
      if (parsed.isMissing) {
        return previousStats[fieldName] !== undefined ? Number(previousStats[fieldName]) : fallback;
      }
      return parsed.value!;
    };

    let sanitizedStats: Record<string, any>;
    try {
      // Individual Enhancement Slots
      const weaponMain = parseField("enhancement_weapon_main", { allowDecimal: false, min: 0, max: 200 });
      const weaponOff = parseField("enhancement_weapon_offhand", { allowDecimal: false, min: 0, max: 200 });
      const composedWeapon =
        stats.enhancement_weapon_main !== undefined || stats.enhancement_weapon_offhand !== undefined
          ? (weaponOff > 0 ? `${weaponMain} / ${weaponOff}` : `${weaponMain}`)
          : stats.enhancement_weapon || previousStats.enhancement_weapon || "";

      const accRight = parseField("enhancement_accessory_right", { allowDecimal: false, min: 0, max: 200 });
      const accLeft = parseField("enhancement_accessory_left", { allowDecimal: false, min: 0, max: 200 });
      const composedAccessories =
        stats.enhancement_accessory_right !== undefined || stats.enhancement_accessory_left !== undefined
          ? (accLeft > 0 ? `${accRight} / ${accLeft}` : `${accRight}`)
          : stats.enhancement_accessories || previousStats.enhancement_accessories || "";

      const armorBody = parseField("enhancement_armor_body", { allowDecimal: false, min: 0, max: 200 });
      const garment = parseField("enhancement_garment", { allowDecimal: false, min: 0, max: 200 });
      const shoes = parseField("enhancement_shoes", { allowDecimal: false, min: 0, max: 200 });
      const composedArmor =
        stats.enhancement_armor_body !== undefined ||
        stats.enhancement_garment !== undefined ||
        stats.enhancement_shoes !== undefined
          ? `${armorBody} / ${garment} / ${shoes}`
          : stats.enhancement_armor || previousStats.enhancement_armor || "";

      const effectiveTitle =
        typeof stats.title === "string" && stats.title.trim()
          ? stats.title.trim()
          : typeof previousStats.title === "string" && previousStats.title.trim()
          ? previousStats.title.trim()
          : "";
      const isTrailblazerUp = isTrailblazerOrHigherTitle(effectiveTitle);

      sanitizedStats = {
        // Core Combat
        hp: parseField("hp", { allowDecimal: false, min: 0, max: 100000000 }),
        patk: parseField("patk", { allowDecimal: false, min: 0, max: 5000000 }),
        matk: parseField("matk", { allowDecimal: false, min: 0, max: 5000000 }),
        defense: parseField("defense", { allowDecimal: false, min: 0, max: 500000 }),
        magicDefense: parseField("magicDefense", { allowDecimal: false, min: 0, max: 500000 }),
        gearRating: parseField("gearRating", { allowDecimal: false, min: 0, max: 10000000 }),
        aggressive: parseField("aggressive", { allowDecimal: false, min: 0, max: 100000 }),
        defensive: parseField("defensive", { allowDecimal: false, min: 0, max: 100000 }),

        // Offensive Multipliers (%)
        physicalDamageBonus: parseField("physicalDamageBonus", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        magicDamageBonus: parseField("magicDamageBonus", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        physicalAttackPercent: parseField("physicalAttackPercent", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        magicAttackPercent: parseField("magicAttackPercent", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        demiHumanDamage: parseField("demiHumanDamage", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        mediumDamage: parseField("mediumDamage", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),

        // Defensive Reductions (%)
        physicalDamageReduction: parseField("physicalDamageReduction", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        magicDamageReduction: parseField("magicDamageReduction", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        mediumReduction: parseField("mediumReduction", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        demiHumanReduction: parseField("demiHumanReduction", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        dmgRedDruid: parseField("dmgRedDruid", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        dmgRedMerch: parseField("dmgRedMerch", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),
        dmgRedMage: parseField("dmgRedMage", { allowDecimal: true, allowNegative: true, min: -100, max: 1000 }),

        // Individual Enhancement Slots
        enhancement_weapon_main: weaponMain,
        enhancement_weapon_offhand: weaponOff,
        enhancement_accessory_right: accRight,
        enhancement_accessory_left: accLeft,
        enhancement_armor_body: armorBody,
        enhancement_garment: garment,
        enhancement_shoes: shoes,

        // Auto-composed legacy strings
        enhancement_weapon: composedWeapon,
        enhancement_accessories: composedAccessories,
        enhancement_armor: composedArmor,

        // Meta
        ...(effectiveTitle ? { title: effectiveTitle } : {}),
        has_ultimate:
          isTrailblazerUp ||
          (hasUltimate !== undefined ? Boolean(hasUltimate) : stats.has_ultimate ?? previousStats.has_ultimate ?? false),
        has_hydra: hasHydra !== undefined ? Boolean(hasHydra) : stats.has_hydra ?? previousStats.has_hydra ?? false,
        has_skel_worker: hasSkelWorker !== undefined ? Boolean(hasSkelWorker) : stats.has_skel_worker ?? previousStats.has_skel_worker ?? false,
        census_response: censusResponse || stats.census_response || previousStats.census_response || "",
        build_type: buildType || stats.build_type || previousStats.build_type || member.build_type || ""
      };
    } catch (parseErr: any) {
      return NextResponse.json({ success: false, error: parseErr.message }, { status: 400 });
    }

    const nowIso = new Date().toISOString();
    const submissionSource = isAdminCaller
      ? (rawMemberId && rawMemberId.trim() !== member.id ? "admin_edit" : "admin_self")
      : candidateScreenshots.length > 0
      ? "member_proof"
      : "member_edit";

    // Persist screenshot proof(s) to durable storage (TASK-STATS-PROOF-FIX)
    const uploadedScreenshotPaths: string[] = [];
    if (candidateScreenshots.length > 0) {
      if (!supabase.storage) {
        return NextResponse.json(
          {
            success: false,
            error: "Durable screenshot storage service is unconfigured. Screenshot evidence cannot be safely preserved."
          },
          { status: 503 }
        );
      }

      for (let i = 0; i < candidateScreenshots.length; i++) {
        const shot = candidateScreenshots[i];
        if (/^https?:\/\/.+/i.test(shot)) {
          uploadedScreenshotPaths.push(shot);
        } else if (!shot.startsWith("data:") && shot.startsWith("proofs/")) {
          // Verify that non-admin members can ONLY reference screenshot proofs within their own member folder
          const allowedPrefix = `proofs/${member.id}/`;
          if (!isAdminCaller && !shot.startsWith(allowedPrefix)) {
            return NextResponse.json(
              { success: false, error: "Access Denied: You cannot attach screenshot proofs belonging to another member." },
              { status: 403 }
            );
          }
          // Path traversal guard
          if (shot.includes("..") || shot.includes("//") || shot.includes("\\")) {
            return NextResponse.json(
              { success: false, error: "Invalid screenshot path parameter." },
              { status: 400 }
            );
          }

          // Deep Server-Side Stored Object Validation (Step 1 Safeguard 2)
          if (supabase.storage) {
            const { data: fileData, error: dlErr } = await supabase.storage.from("gear-screenshots").download(shot);
            if (dlErr || !fileData) {
              return NextResponse.json(
                { success: false, error: `Referenced screenshot proof was not found in storage.` },
                { status: 400 }
              );
            }

            if (fileData.size === 0) {
              return NextResponse.json(
                { success: false, error: `Referenced screenshot proof is empty.` },
                { status: 400 }
              );
            }

            if (fileData.size > 15 * 1024 * 1024) {
              return NextResponse.json(
                { success: false, error: `Referenced screenshot proof exceeds the 15MB size limit.` },
                { status: 400 }
              );
            }

            // Verify genuine image file signature (magic bytes) on the actual stored object
            const arrayBuf = await fileData.slice(0, 32).arrayBuffer();
            const headerBuf = Buffer.from(arrayBuf);
            let genuineFormat: "jpeg" | "png" | "webp" | null = null;
            if (headerBuf.length >= 3 && headerBuf[0] === 0xff && headerBuf[1] === 0xd8 && headerBuf[2] === 0xff) {
              genuineFormat = "jpeg";
            } else if (headerBuf.length >= 8 && headerBuf[0] === 0x89 && headerBuf[1] === 0x50 && headerBuf[2] === 0x4e && headerBuf[3] === 0x47) {
              genuineFormat = "png";
            } else if (headerBuf.length >= 12 && headerBuf.subarray(0, 4).toString("ascii") === "RIFF" && headerBuf.subarray(8, 12).toString("ascii") === "WEBP") {
              genuineFormat = "webp";
            }

            if (!genuineFormat) {
              return NextResponse.json(
                { success: false, error: `Stored screenshot object has invalid image signature: genuine PNG, JPEG or WEBP required.` },
                { status: 400 }
              );
            }
          }

          uploadedScreenshotPaths.push(shot);
        } else if (/^data:image\/(?:png|jpeg|jpg|webp);base64,/i.test(shot)) {
          const commaIdx = shot.indexOf(",");
          const mimeMatch = shot.slice(0, commaIdx).match(/data:image\/(png|jpeg|jpg|webp)/i);
          const declaredMime = mimeMatch ? (mimeMatch[1].toLowerCase() === "jpg" ? "image/jpeg" : `image/${mimeMatch[1].toLowerCase()}`) : "image/jpeg";
          const ext = declaredMime.includes("png") ? "png" : declaredMime.includes("webp") ? "webp" : "jpg";
          const base64Content = shot.slice(commaIdx + 1);
          const buffer = Buffer.from(base64Content, "base64");
          const filePath = `proofs/${member.id}/${Date.now()}-${i}-${Math.random().toString(36).slice(2, 8)}.${ext}`;

          const { error: uploadErr } = await supabase.storage
            .from("gear-screenshots")
            .upload(filePath, buffer, {
              contentType: declaredMime,
              upsert: true
            });

          if (!uploadErr) {
            uploadedScreenshotPaths.push(filePath);
          } else {
            console.error("[Stats] Failed to persist screenshot proof to gear-screenshots bucket:", uploadErr);
            // Clean up any files already uploaded in this batch
            if (uploadedScreenshotPaths.length > 0) {
              await supabase.storage.from("gear-screenshots").remove(uploadedScreenshotPaths).catch(() => {});
            }
            return NextResponse.json(
              {
                success: false,
                error: `Durable screenshot storage failed: ${uploadErr.message || "Storage bucket 'gear-screenshots' not found"}. Evidence could not be preserved.`
              },
              { status: 503 }
            );
          }
        }
      }
    }

    const persistentScreenshotUrl =
      uploadedScreenshotPaths[0] || previousStats.screenshot_url || null;
    const persistentScreenshotUrls =
      uploadedScreenshotPaths.length > 0
        ? uploadedScreenshotPaths
        : (Array.isArray(previousStats.screenshot_urls)
            ? previousStats.screenshot_urls
            : (previousStats.screenshot_url ? [previousStats.screenshot_url] : []));

    // Attach screenshots and submission metadata to sanitizedStats
    sanitizedStats.screenshot_url = persistentScreenshotUrl;
    sanitizedStats.screenshot_urls = persistentScreenshotUrls;
    sanitizedStats.submitted_at = nowIso;
    sanitizedStats.proof_status = "approved";
    sanitizedStats.review_status = "approved";
    if (isAdminCaller) {
      sanitizedStats.updated_by_admin = true;
      sanitizedStats.admin_ign = user.ign || user.username || "Officer";
    }

    // 4. Insert historical snapshot into member_stats
    const statInsertPayload: Record<string, any> = {
      member_id: member.id,
      stats: sanitizedStats,
      captured_at: nowIso,
      screenshot_url: persistentScreenshotUrl,
      source: submissionSource
    };

    let { error: statErr } = await supabase.from("member_stats").insert(statInsertPayload);

    // Defensive fallback if screenshot_url or source column is not present in target schema
    if (statErr && /column.*does not exist/i.test(statErr.message || "")) {
      const fallbackPayload: Record<string, any> = {
        member_id: member.id,
        stats: {
          ...sanitizedStats,
          screenshot_url: persistentScreenshotUrl,
          screenshot_urls: persistentScreenshotUrls,
          source: submissionSource
        },
        captured_at: nowIso
      };
      const retry = await supabase.from("member_stats").insert(fallbackPayload);
      statErr = retry.error;
    }

    if (statErr) {
      if (uploadedScreenshotPaths.length > 0 && supabase.storage) {
        // Clean up newly uploaded files from durable storage so orphaned files are not left behind
        const filesToClean = uploadedScreenshotPaths.filter((p) => p.startsWith(`proofs/${member.id}/`));
        if (filesToClean.length > 0) {
          await supabase.storage.from("gear-screenshots").remove(filesToClean).catch(() => {});
        }
      }
      throw statErr;
    }

    // 5. Update public.members with primary character profile fields directly
    // Members are trusted to submit and update their own character stats and profile
    const hasProfileUpdates = (
      buildType !== undefined ||
      hasUltimate !== undefined ||
      Boolean(sanitizedStats.has_ultimate) ||
      hasHydra !== undefined ||
      hasSkelWorker !== undefined ||
      censusResponse !== undefined
    );

    let memberUpdates: Record<string, any> = {};
    if (hasProfileUpdates || isAdminCaller) {
      memberUpdates = {
        updated_at: nowIso
      };
      if (buildType !== undefined) memberUpdates.build_type = String(buildType).trim();
      if (hasUltimate !== undefined || sanitizedStats.has_ultimate) {
        memberUpdates.has_ultimate = Boolean(sanitizedStats.has_ultimate);
      }
      if (hasHydra !== undefined) memberUpdates.has_hydra = Boolean(hasHydra);
      if (hasSkelWorker !== undefined) memberUpdates.has_skel_worker = Boolean(hasSkelWorker);
      if (censusResponse !== undefined) memberUpdates.census_response = String(censusResponse).trim();

      const memberQuery = supabase.from("members");
      if (memberQuery && typeof memberQuery.update === "function") {
        const { error: memberErr } = await memberQuery.update(memberUpdates).eq("id", member.id);
        if (memberErr) {
          console.error("Failed to update public.members after stats insert:", memberErr);
          throw memberErr;
        }
      }
    }

    // 5b. Best-effort live propagation of Aggressive / Defensive stats into active Calamity Zone queue row
    if (Number(sanitizedStats.aggressive) > 0 || Number(sanitizedStats.defensive) > 0) {
      try {
        const czTable = supabase.from("calamity_zone_queue");
        if (czTable && typeof czTable.update === "function") {
          const czUpdateFields: Record<string, any> = {
            updated_at: nowIso,
            bot_notified_status: "Pending"
          };
          if (Number(sanitizedStats.aggressive) > 0) {
            czUpdateFields.aggressive_stat = Number(sanitizedStats.aggressive);
          }
          if (Number(sanitizedStats.defensive) > 0) {
            czUpdateFields.defensive_stat = Number(sanitizedStats.defensive);
          }
          if (Number(sanitizedStats.gearRating) > 0) {
            czUpdateFields.gear_rating = Number(sanitizedStats.gearRating);
          }
          const q = czTable.update(czUpdateFields).eq("member_id", member.id);
          if (q && typeof q.in === "function") {
            await q.in("status", ["Queued", "In Run"]);
          }
        }
      } catch {
        // Non-fatal if calamity_zone_queue table is mocked out in isolated unit tests
      }
    }

    // 6. Record audit log with exact before/after state
    await logAuditEvent({
      category: isAdminCaller ? "ADMIN" : "MEMBER",
      action: isAdminCaller ? "MEMBER_STATS_UPDATE" : "STATS_UPDATED",
      actorIgn: user.ign,
      actorRole: user.role,
      targetName: member.ign,
      details: {
        memberId: member.id,
        targetIgn: member.ign,
        gearRating: sanitizedStats.gearRating,
        hasUltimate: sanitizedStats.has_ultimate,
        buildType: memberUpdates.build_type || member.build_type,
        screenshotUploaded: Boolean(persistentScreenshotUrl),
        screenshotCount: persistentScreenshotUrls.length
      },
      beforeState: {
        stats: previousStats,
        buildType: member.build_type,
        capturedAt: latestStatRow?.captured_at || null
      },
      afterState: {
        stats: sanitizedStats,
        buildType: memberUpdates.build_type || member.build_type,
        capturedAt: nowIso
      },
      request
    });

    return NextResponse.json({
      success: true,
      message: "Character stats and profile updated successfully",
      memberId: member.id,
      stats: sanitizedStats,
      buildType: memberUpdates.build_type || member.build_type,
      updatedAt: nowIso
    });
  } catch (err: any) {
    console.error("Update member stats error:", err);
    return NextResponse.json(
      { success: false, error: err?.message || "Failed to update stats" },
      { status: 500 }
    );
  }
}
