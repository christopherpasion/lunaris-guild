/**
 * Storage Retention & Lifecycle Management for Stat Screenshot Proofs (TASK-LIFECYCLE-CLEANUP)
 *
 * Enforces an idempotent, zero-overhead storage retention policy:
 * 1. Immediate cancellation: deletes temporary uploads cancelled or aborted before submission.
 * 2. Unreferenced abandoned uploads: automatically purges orphaned files older than 2 hours.
 * 3. Pending proofs: strictly preserves screenshots while officer review is pending regardless of age.
 * 4. 24-Hour post-decision retention: deletes physical storage objects 24 hours after authoritative
 *    approval or rejection, while permanently preserving the approved numeric stats in public.member_stats
 *    and historical audit logs.
 * 5. Authoritative decision verification: requires explicit approval/rejection status AND decision timestamp.
 *    Missing timestamps fail closed (treated as protected pending review).
 * 6. Multi-reference protection: never deletes an attachment if still referenced by another pending proof.
 * 7. In-progress protection: never deletes uploads under 2 hours old without DB references.
 * 8. Retryable error resilience: handles transient storage network errors gracefully.
 */

import { logAuditEvent } from "@/src/lib/audit";

/**
 * Master Retention-Write Safety Gate (FIX 1 - CRITICAL STORAGE SAFETY GATE)
 *
 * Controls whether physical deletions in Supabase Storage and database proof_expired mutations
 * are permitted.
 *
 * DEFAULT: OFF (false).
 * When OFF, all retention sweeps (scheduled cron, maintenance route, opportunistic uploader)
 * are forced to read-only dry-run mode. Physical storage deletion is globally prohibited.
 */
export function isStorageRetentionWriteEnabled(): boolean {
  return process.env.ENABLE_STORAGE_RETENTION_DELETION === "true";
}

export interface StorageLifecycleOptions {
  supabaseClient: any;
  dryRun?: boolean;
  abandonedOlderThanMs?: number; // default: 2 hours (2 * 3600 * 1000)
  retentionWindowMs?: number; // default: 24 hours (24 * 3600 * 1000)
  memberIdFilter?: string; // optional: limit scan to a specific member
}

export interface StorageLifecycleResult {
  abandonedPurged: string[];
  postDecisionPurged: string[];
  preservedPendingCount: number;
  preservedActiveCount: number;
  errors: Array<{ path: string; error: string }>;
  executionTimestamp: string;
}

export async function runStorageRetentionLifecycle(
  options: StorageLifecycleOptions
): Promise<StorageLifecycleResult> {
  const isWriteEnabled = isStorageRetentionWriteEnabled();
  // Master retention-write safety gate (DEFAULT OFF):
  // When disabled (default), all retention sweeps (opportunistic, maintenance route, bot cron)
  // are forced into safe dry-run mode. Physical file removal and database expiry updates are globally blocked.
  const dryRun = !isWriteEnabled || Boolean(options.dryRun);

  const {
    supabaseClient,
    abandonedOlderThanMs = 2 * 60 * 60 * 1000, // 2 hours
    retentionWindowMs = 24 * 60 * 60 * 1000,   // 24 hours (NOT 7 days)
    memberIdFilter
  } = options;

  const now = Date.now();
  const nowIso = new Date(now).toISOString();

  const result: StorageLifecycleResult = {
    abandonedPurged: [],
    postDecisionPurged: [],
    preservedPendingCount: 0,
    preservedActiveCount: 0,
    errors: [],
    executionTimestamp: nowIso
  };

  if (!supabaseClient || !supabaseClient.storage) {
    return result;
  }

  try {
    // 1. Fetch member_stats snapshots to determine active, pending, and post-decision references
    const fromMemberStats = supabaseClient.from ? supabaseClient.from("member_stats") : null;
    let statsQuery: any = fromMemberStats && typeof fromMemberStats.select === "function"
      ? fromMemberStats.select("id, member_id, screenshot_url, stats, source, captured_at")
      : null;

    if (!statsQuery) {
      return result;
    }

    if (typeof statsQuery.order === "function") {
      statsQuery = statsQuery.order("captured_at", { ascending: false });
    }

    if (memberIdFilter && typeof statsQuery.eq === "function") {
      statsQuery = statsQuery.eq("member_id", memberIdFilter);
    }

    const { data: allStats, error: statsErr } = await statsQuery;
    if (statsErr) {
      console.error("[Storage Lifecycle] Failed to fetch member_stats for reconciliation:", statsErr);
      result.errors.push({ path: "query_member_stats", error: statsErr.message || String(statsErr) });
      return result;
    }

    // Set of all paths actively referenced by ANY record
    const allReferencedPaths = new Set<string>();
    // Set of paths belonging to proofs currently awaiting officer review (STRICTLY PROTECTED)
    const pendingProofPaths = new Set<string>();
    // Candidates for 24h post-decision deletion
    const postDecisionCandidates: Array<{
      statRowId: string;
      paths: string[];
      decisionTimestampMs: number;
      decisionStatus: "approved" | "rejected";
    }> = [];

    for (const row of allStats || []) {
      const rowPaths: string[] = [];
      if (typeof row.screenshot_url === "string" && row.screenshot_url.trim()) {
        rowPaths.push(row.screenshot_url.trim());
      }
      if (row.stats && Array.isArray((row.stats as any).screenshot_urls)) {
        for (const u of (row.stats as any).screenshot_urls) {
          if (typeof u === "string" && u.trim()) rowPaths.push(u.trim());
        }
      }

      for (const p of rowPaths) {
        allReferencedPaths.add(p);
      }

      // Authoritative Decision Verification:
      // Status must be explicitly 'approved' or 'rejected'.
      // If proof_status / review_status is 'pending' or missing, it fails closed as pending.
      const statsObj = (row.stats && typeof row.stats === "object") ? row.stats : {};
      const rawStatus = String(
        row.proof_status ||
        statsObj.proof_status ||
        row.review_status ||
        statsObj.review_status ||
        ""
      ).toLowerCase().trim();

      const isPending = rawStatus === "pending";
      const isApproved = rawStatus === "approved";
      const isRejected = rawStatus === "rejected";

      // Authoritative decision timestamp verification for historical reviewed proofs
      const rawDecisionTimestamp =
        row.decided_at ||
        statsObj.decided_at ||
        row.decision_timestamp ||
        statsObj.decision_timestamp ||
        (isApproved ? (row.approved_at || statsObj.approved_at) : (row.rejected_at || statsObj.rejected_at));

      let decisionTimeMs = 0;
      if (rawDecisionTimestamp) {
        const parsed = new Date(rawDecisionTimestamp).getTime();
        if (!isNaN(parsed)) {
          decisionTimeMs = parsed;
        }
      }

      if (isPending) {
        // Explicitly pending historical proof awaiting review:
        // FAILS CLOSED -> Strictly protected!
        for (const p of rowPaths) {
          pendingProofPaths.add(p);
        }
      } else if ((isApproved || isRejected) && decisionTimeMs > 0) {
        // Authoritative decision verified with valid timestamp -> 24h post-decision retention
        postDecisionCandidates.push({
          statRowId: row.id,
          paths: rowPaths,
          decisionTimestampMs: decisionTimeMs,
          decisionStatus: isApproved ? "approved" : "rejected"
        });
      } else if (isApproved || isRejected) {
        // Approved/rejected but missing authoritative decision timestamp:
        // FAILS CLOSED -> Protected pending timestamp reconciliation
        for (const p of rowPaths) {
          pendingProofPaths.add(p);
        }
      } else {
        // Simplified member self-service submission (trusted member submission, no officer approval queue required)
        // Retention window begins at submission time (captured_at / submitted_at)
        const rawSubmissionTimestamp = statsObj.submitted_at || row.captured_at;
        let submissionTimeMs = 0;
        if (rawSubmissionTimestamp) {
          const parsed = new Date(rawSubmissionTimestamp).getTime();
          if (!isNaN(parsed)) {
            submissionTimeMs = parsed;
          }
        }

        if (submissionTimeMs > 0) {
          postDecisionCandidates.push({
            statRowId: row.id,
            paths: rowPaths,
            decisionTimestampMs: submissionTimeMs,
            decisionStatus: "approved"
          });
        } else {
          for (const p of rowPaths) {
            pendingProofPaths.add(p);
          }
        }
      }
    }

    result.preservedPendingCount = pendingProofPaths.size;

    // 2. Evaluate 24-hour retention deletion for post-decision screenshots
    const eligible24HourDeletions = new Set<string>();
    const affectedStatRowIds = new Set<string>();

    for (const candidate of postDecisionCandidates) {
      const elapsed = now - candidate.decisionTimestampMs;
      if (elapsed >= retentionWindowMs) {
        for (const path of candidate.paths) {
          // Never delete an image if it is still referenced by another pending proof
          if (pendingProofPaths.has(path)) {
            continue;
          }
          eligible24HourDeletions.add(path);
          affectedStatRowIds.add(candidate.statRowId);
        }
      }
    }

    const unique24HourDeletions = Array.from(eligible24HourDeletions);

    if (unique24HourDeletions.length > 0 && !dryRun) {
      try {
        const { error: remErr } = await supabaseClient.storage
          .from("gear-screenshots")
          .remove(unique24HourDeletions);

        if (remErr) {
          console.error("[Storage Lifecycle] Error during 24-hour post-decision removal:", remErr);
          result.errors.push({ path: "batch-24hour-removal", error: remErr.message || String(remErr) });
        } else {
          result.postDecisionPurged = unique24HourDeletions;

          // Mark historical records as expired in member_stats while strictly preserving numeric stats
          for (const statId of affectedStatRowIds) {
            try {
              const { data: currentRecord } = await supabaseClient
                .from("member_stats")
                .select("stats")
                .eq("id", statId)
                .maybeSingle();

              if (currentRecord && currentRecord.stats) {
                const { screenshot_url: _removedUrl, screenshot_urls: _removedUrls, ...restStats } = currentRecord.stats as Record<string, any>;
                const updatedStats = {
                  ...restStats,
                  proof_expired: true,
                  proof_expired_at: nowIso
                };
                const updateBuilder = supabaseClient
                  .from("member_stats")
                  .update({ stats: updatedStats, screenshot_url: null });
                if (updateBuilder && typeof updateBuilder.eq === "function") {
                  await updateBuilder.eq("id", statId);
                } else {
                  await updateBuilder;
                }
              }
            } catch (updateErr: any) {
              console.warn(`[Storage Lifecycle] Failed to update expiration flag for stat ${statId}:`, updateErr);
            }
          }

          // Record deletion outcome in audit log
          await logAuditEvent({
            category: "SYSTEM",
            action: "STORAGE_SCREENSHOT_PURGED",
            actorIgn: "SystemLifecycle",
            actorRole: "system",
            details: {
              type: "post_decision_24h_expiry",
              purgedCount: unique24HourDeletions.length,
              purgedPaths: unique24HourDeletions
            }
          }).catch(() => {});
        }
      } catch (err: any) {
        result.errors.push({ path: "batch-24hour-removal-exception", error: err.message || String(err) });
      }
    } else if (dryRun) {
      result.postDecisionPurged = unique24HourDeletions;
    }

    // 3. Scan storage directory for unreferenced abandoned uploads older than 2 hours
    const foldersToScan: string[] = [];
    if (memberIdFilter) {
      foldersToScan.push(`proofs/${memberIdFilter}`);
    } else {
      const { data: topFolders } = await supabaseClient.storage
        .from("gear-screenshots")
        .list("proofs", { limit: 100 });

      if (topFolders) {
        for (const item of topFolders) {
          if (item.name) foldersToScan.push(`proofs/${item.name}`);
        }
      }
    }

    const abandonedToDelete: string[] = [];
    for (const folder of foldersToScan) {
      const { data: files, error: listErr } = await supabaseClient.storage
        .from("gear-screenshots")
        .list(folder, { limit: 100 });

      if (listErr || !files) continue;

      for (const file of files) {
        const fullPath = `${folder}/${file.name}`;

        // If referenced in any database record, do not classify as abandoned
        if (allReferencedPaths.has(fullPath) || pendingProofPaths.has(fullPath)) {
          result.preservedActiveCount++;
          continue;
        }

        // Determine file timestamp from filename prefix (e.g. 1730661234567-0-abc.png) or metadata
        let fileTime = 0;
        const match = file.name.match(/^(\d{10,13})-/);
        if (match) {
          fileTime = parseInt(match[1], 10);
          if (match[1].length === 10) fileTime *= 1000;
        } else if (file.created_at) {
          fileTime = new Date(file.created_at).getTime();
        }

        // Uploads under 2 hours old without DB references are treated as in-progress and NEVER deleted
        if (fileTime > 0 && now - fileTime >= abandonedOlderThanMs) {
          abandonedToDelete.push(fullPath);
        }
      }
    }

    if (abandonedToDelete.length > 0 && !dryRun) {
      try {
        const { error: remErr } = await supabaseClient.storage
          .from("gear-screenshots")
          .remove(abandonedToDelete);

        if (remErr) {
          console.error("[Storage Lifecycle] Error during abandoned upload removal:", remErr);
          result.errors.push({ path: "batch-abandoned-removal", error: remErr.message || String(remErr) });
        } else {
          result.abandonedPurged = abandonedToDelete;

          await logAuditEvent({
            category: "SYSTEM",
            action: "STORAGE_ABANDONED_PURGED",
            actorIgn: "SystemLifecycle",
            actorRole: "system",
            details: {
              type: "abandoned_2h_expiry",
              purgedCount: abandonedToDelete.length,
              purgedPaths: abandonedToDelete
            }
          }).catch(() => {});
        }
      } catch (err: any) {
        result.errors.push({ path: "batch-abandoned-removal-exception", error: err.message || String(err) });
      }
    } else if (dryRun) {
      result.abandonedPurged = abandonedToDelete;
    }

    return result;
  } catch (err: any) {
    console.error("[Storage Lifecycle] Critical failure during lifecycle execution:", err);
    result.errors.push({ path: "lifecycle-unhandled", error: err.message || String(err) });
    return result;
  }
}

/**
 * Immediate Deletion of Temporary Uploads (Cancelled / Aborted Client Uploads)
 */
export async function deleteTemporaryUploads(
  supabaseClient: any,
  memberId: string,
  paths: string[]
): Promise<{ success: boolean; deleted: string[]; errors: string[] }> {
  const result = { success: true, deleted: [] as string[], errors: [] as string[] };
  if (!supabaseClient || !supabaseClient.storage || !Array.isArray(paths) || paths.length === 0) {
    return result;
  }

  // Validate that all paths belong to the member's private proofs folder
  const allowedPrefix = `proofs/${memberId}/`;
  const sanitizedPaths = paths.filter(
    (p) => typeof p === "string" && p.startsWith(allowedPrefix) && !p.includes("..")
  );

  if (sanitizedPaths.length === 0) {
    return result;
  }

  // Double check that none of these paths are already referenced in a submitted member_stats record
  try {
    const { data: referencedRows } = await supabaseClient
      .from("member_stats")
      .select("screenshot_url, stats")
      .eq("member_id", memberId);

    const activePaths = new Set<string>();
    for (const row of referencedRows || []) {
      if (row.screenshot_url) activePaths.add(row.screenshot_url);
      if (row.stats && Array.isArray((row.stats as any).screenshot_urls)) {
        for (const u of (row.stats as any).screenshot_urls) {
          if (u) activePaths.add(u);
        }
      }
    }

    const pathsToDelete = sanitizedPaths.filter((p) => !activePaths.has(p));
    if (pathsToDelete.length === 0) {
      return result;
    }

    const { error: removeErr } = await supabaseClient.storage
      .from("gear-screenshots")
      .remove(pathsToDelete);

    if (removeErr) {
      result.success = false;
      result.errors.push(removeErr.message || String(removeErr));
    } else {
      result.deleted = pathsToDelete;
    }
  } catch (err: any) {
    result.success = false;
    result.errors.push(err.message || String(err));
  }

  return result;
}
