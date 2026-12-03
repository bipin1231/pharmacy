// Who is signed in and which branch they are working at. Permissions here only decide what the UI
// offers; the backend enforces every rule again.
import { api } from "./api.js";

const BRANCH_KEY = "dispensary.branch";

export const state = { me: null, branches: [], branchId: null };

export const role = () => state.me?.role;
export const isSuper = () => role() === "SUPER_ADMIN";
export const isAdmin = () => role() === "SUPER_ADMIN" || role() === "BRANCH_ADMIN";
export const roleLabel = (r = role()) => ({ SUPER_ADMIN: "Super admin", BRANCH_ADMIN: "Branch admin", STAFF: "Staff" })[r] ?? r;

export const currentBranch = () => state.branches.find((b) => b.id === state.branchId) ?? null;
export const branchName = (id) => state.branches.find((b) => b.id === id)?.name ?? `Branch ${id}`;

export function setBranch(id) {
  state.branchId = Number(id);
  try {
    sessionStorage.setItem(BRANCH_KEY, String(id));
  } catch {
    /* in-memory only */
  }
}

/** Load the profile and the branches this user can work in. */
export async function loadSession(user) {
  state.me = user ?? (await api.me());
  state.branches = isSuper()
    ? (await api.listAll("/branches/", { is_active: true })).filter((b) => b.is_active)
    : state.me.branches.filter((b) => b.is_active);
  let saved = null;
  try {
    saved = Number(sessionStorage.getItem(BRANCH_KEY));
  } catch {
    /* ignore */
  }
  const valid = state.branches.some((b) => b.id === saved);
  state.branchId = valid ? saved : (state.branches[0]?.id ?? null);
}

export function clearSession() {
  state.me = null;
  state.branches = [];
  state.branchId = null;
  try {
    sessionStorage.removeItem(BRANCH_KEY);
  } catch {
    /* ignore */
  }
}
