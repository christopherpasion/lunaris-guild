/**
 * Browser-safe title helpers for Ragnarok in-game rank titles.
 *
 * Returns true if the in-game title is Trailblazer I or higher
 * (Trailblazer I-V, Pioneer I-V, Dawnbringer I-V), which unlocks Ultimate Skills.
 */
export function isTrailblazerOrHigherTitle(title?: string | null): boolean {
  if (!title || typeof title !== "string") return false;
  const clean = title.trim().toLowerCase();
  return /^(trailblazer|pioneer|dawnbringer)(\s|$)/i.test(clean);
}
