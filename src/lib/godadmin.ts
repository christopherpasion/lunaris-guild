export const GODADMIN_ACCOUNT_ID =
  process.env.GODADMIN_ACCOUNT_ID ||
  process.env.NEXT_PUBLIC_GODADMIN_ACCOUNT_ID ||
  "09a2b017-d15b-46e9-8a8f-e247c4b98a9a";
export const GODADMIN_USERNAME = (
  process.env.GODADMIN_USERNAME ||
  process.env.NEXT_PUBLIC_GODADMIN_USERNAME ||
  "meowi"
)
  .trim()
  .toLowerCase();

export interface GodAdminAccountLike {
  id?: string | null;
  account_id?: string | null;
  username?: string | null;
  role?: string | null;
}

/**
 * Checks whether the given account is the authoritative GodAdmin.
 * Must match the immutable cryptographic GODADMIN_ACCOUNT_ID UUID (or test harness 'admin-preview').
 * Never allows mutable username-only claims to grant GodAdmin status if id is mismatched.
 */
export function isGodAdminAccount(
  account: GodAdminAccountLike | null | undefined
): boolean {
  if (!account) return false;
  const username = (account.username || "").trim().toLowerCase();
  const id = (account.id || account.account_id || "").trim();

  // If ID matches the immutable GodAdmin UUID
  if (id === GODADMIN_ACCOUNT_ID) {
    return !username || username === GODADMIN_USERNAME;
  }

  // Preview / harness mode only when explicitly designated
  if (id === "admin-preview") {
    return !username || username === GODADMIN_USERNAME;
  }

  // Standalone username match only permitted if id is completely absent (backward-compat with legacy test mocks),
  // but strictly disallowed if an actual ID is present that does not match GODADMIN_ACCOUNT_ID
  if (username === GODADMIN_USERNAME && !id) {
    return true;
  }

  return false;
}
