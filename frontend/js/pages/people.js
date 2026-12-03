// People: user accounts (admins) and branches (super admin only).
import { api } from "../api.js";
import { clear, debounce, fmtDateTime, h } from "../dom.js";
import { isSuper, roleLabel, state } from "../state.js";
import { latest, table } from "../table.js";
import { busy, chip, confirmDialog, emptyState, errorNotice, field, loading, openSheet, pager, showError, toast } from "../ui.js";

const PAGE_SIZE = 20;
const ROLES = ["SUPER_ADMIN", "BRANCH_ADMIN", "STAFF"];
let rememberedTab = "people"; // survives the page re-mount that a branch change triggers
const tellShell = () => window.dispatchEvent(new CustomEvent("branches-changed"));

export async function mount(root) {
  let branches;
  root.append(loading());
  try {
    branches = isSuper() ? await api.listAll("/branches/") : [...state.branches];
  } catch (err) {
    clear(root).append(errorNotice(err));
    return;
  }
  clear(root);
  const ctx = { branches, reloadBranches: async () => { ctx.branches = await api.listAll("/branches/"); } };

  let tab = isSuper() ? rememberedTab : "people";
  const body = h("div");
  const seg = h("div", { class: "seg", role: "group", "aria-label": "People or branches" });
  const show = (next) => {
    tab = next;
    rememberedTab = next;
    seg.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.tab === tab)));
    clear(body);
    (tab === "people" ? peopleView : branchesView)(body, ctx);
  };
  const tabs = isSuper() ? [["people", "People"], ["branches", "Branches"]] : [["people", "People"]];
  for (const [key, label] of tabs) seg.append(h("button", { type: "button", dataset: { tab: key }, "aria-pressed": String(key === tab), onclick: () => show(key) }, label));

  const blurb = isSuper() ? "Accounts for every branch, and the branches themselves." : "Staff accounts for your branches. Staff can sell and look at stock. Only admins change stock or medicines.";
  root.append(h("div", { class: "page-head" }, h("div", null, h("h1", null, "People"), h("p", null, blurb)), tabs.length > 1 ? seg : null), body);
  show(tab);
}

// ------------------------------------------------------------------ people
function peopleView(root, ctx) {
  const filters = { search: "", role: "", is_active: "true", page: 1 };
  const ticket = latest();
  const results = h("div", { "aria-live": "polite" });
  const codeOf = (id) => ctx.branches.find((b) => b.id === id)?.code ?? `#${id}`;

  const search = h("input", { class: "input", id: "ppl-q", type: "search", placeholder: "Username, name or email", autocomplete: "off" });
  search.addEventListener("input", debounce(() => {
    filters.search = search.value.trim();
    filters.page = 1;
    load();
  }));
  const toolbar = h("div", { class: "toolbar" }, h("div", { class: "field grow-field" }, h("label", { for: "ppl-q" }, "Search"), search));
  const bind = (f, key) => {
    f.control.addEventListener("change", () => {
      filters[key] = f.control.value;
      filters.page = 1;
      load();
    });
    toolbar.append(f.el);
  };
  if (isSuper()) bind(field({ label: "Role", name: "role", options: [{ value: "", label: "Any role" }, ...ROLES.map((r) => ({ value: r, label: roleLabel(r) }))] }), "role");
  bind(field({ label: "Status", name: "is_active", options: [{ value: "true", label: "Active" }, { value: "false", label: "Deactivated" }, { value: "", label: "Both" }], value: filters.is_active }), "is_active");
  toolbar.append(h("button", { class: "btn btn-primary", type: "button", onclick: () => openUserForm({ ctx, onDone: load }) }, "Add person"));

  async function load() {
    const fresh = ticket();
    clear(results).append(loading());
    try {
      const data = await api.get("/users/", { ...filters, page_size: PAGE_SIZE, ordering: "username" });
      if (!fresh()) return;
      clear(results);
      if (!data.results.length) {
        results.append(emptyState(filters.search || filters.role || filters.is_active !== "true" ? "No one matches" : "No accounts yet", "Change the filters, or add a person."));
        return;
      }
      const columns = [
        { label: "Person", cell: (u) => h("div", null, h("button", { class: "link-btn", type: "button", onclick: () => openUserForm({ user: u, ctx, onDone: load }) }, [u.first_name, u.last_name].filter(Boolean).join(" ") || u.username), h("div", { class: "cell-sub" }, [u.username, u.email].filter(Boolean).join(", "))) },
        { label: "Role", cell: (u) => chip(roleLabel(u.role)) },
        { label: "Branches", cell: (u) => (u.branches.length ? u.branches.map(codeOf).join(", ") : h("span", { class: "muted" }, "None")) },
        { label: "Last sign-in", cell: (u) => (u.last_login ? fmtDateTime(u.last_login) : h("span", { class: "muted" }, "Never")) },
        { label: "Status", cell: (u) => (u.is_active ? chip("Active", "ok") : chip("Deactivated", "bad")) },
        { label: "", actions: true, cell: (u) => h("span", { class: "row", style: "justify-content:flex-end;flex-wrap:nowrap" },
          h("button", { class: "btn btn-sm", type: "button", "aria-label": `Edit ${u.username}`, onclick: () => openUserForm({ user: u, ctx, onDone: load }) }, "Edit"),
          u.id === state.me.id ? null : u.is_active
            ? h("button", { class: "btn btn-sm", type: "button", "aria-label": `Deactivate ${u.username}`, onclick: () => deactivate(u) }, "Deactivate")
            : h("button", { class: "btn btn-sm", type: "button", "aria-label": `Reactivate ${u.username}`, onclick: () => reactivate(u) }, "Reactivate")) },
      ];
      results.append(table({ columns, rows: data.results, caption: "Accounts" }), pager({ page: filters.page, size: PAGE_SIZE, count: data.count, onPage: (p) => { filters.page = p; load(); } }));
    } catch (err) {
      if (fresh()) clear(results).append(errorNotice(err));
    }
  }

  async function deactivate(u) {
    const yes = await confirmDialog({ title: `Deactivate ${u.username}?`, message: "They are signed out the next time their session refreshes and can't sign in again. Their invoices and history stay.", confirmLabel: "Deactivate", danger: true });
    if (!yes) return;
    try {
      await api.del(`/users/${u.id}/`);
      toast(`${u.username} deactivated.`);
      load();
    } catch (err) {
      toast(err.message, "bad");
    }
  }
  async function reactivate(u) {
    try {
      await api.patch(`/users/${u.id}/`, { is_active: true });
      toast(`${u.username} can sign in again.`);
      load();
    } catch (err) {
      toast(err.message, "bad");
    }
  }

  root.append(toolbar, results);
  load();
}

function openUserForm({ user, ctx, onDone }) {
  const editing = Boolean(user);
  const slot = h("div", { "aria-live": "polite" });
  const form = h("form", { class: "stack", autocomplete: "off" });
  const username = field({ label: "Username", name: "username", required: true, value: user?.username ?? "", attrs: { maxlength: "150", autocapitalize: "none", spellcheck: "false", autocomplete: "off" } });
  const email = field({ label: "Email", name: "email", type: "email", value: user?.email ?? "", attrs: { autocomplete: "off" } });
  const first = field({ label: "First name", name: "first_name", value: user?.first_name ?? "", attrs: { maxlength: "150", autocomplete: "off" } });
  const last = field({ label: "Last name", name: "last_name", value: user?.last_name ?? "", attrs: { maxlength: "150", autocomplete: "off" } });
  const password = field({ label: editing ? "New password" : "Password", name: "password", type: "password", required: !editing, attrs: { autocomplete: "new-password", minlength: "8" }, hint: editing ? "Leave blank to keep the current password." : "At least 8 characters. Share it with them in person." });
  const role = isSuper()
    ? field({ label: "Role", name: "role", required: true, options: ROLES.map((r) => ({ value: r, label: roleLabel(r) })), value: user?.role ?? "STAFF" })
    : null;

  const choices = isSuper() ? ctx.branches : state.branches;
  const picked = new Set(user?.branches ?? (choices.length === 1 ? [choices[0].id] : []));
  const boxes = choices.map((b) => h("label", { class: "check" }, h("input", { type: "checkbox", name: "branches", value: String(b.id), checked: picked.has(b.id) }), `${b.code} ${b.name}${b.is_active ? "" : " (inactive)"}`));
  const branchField = h("div", { class: "field span-2", role: "group", "aria-labelledby": "bf-label" }, h("span", { class: "field-label", id: "bf-label" }, "Branches"), h("div", { class: "check-list" }, boxes.length ? boxes : h("span", { class: "muted" }, "No branches yet")), h("span", { class: "field-hint" }, isSuper() ? "A super admin sees every branch whatever is ticked. Everyone else needs at least one active branch to sign in." : "They can sell, and look at stock, at the branches you tick."));
  const active = editing ? h("label", { class: "check span-2" }, h("input", { type: "checkbox", name: "is_active", checked: user.is_active }), "Active (can sign in)") : null;
  const save = h("button", { class: "btn btn-primary", type: "button" }, editing ? "Save changes" : "Add person");

  form.append(h("div", { class: "form-grid" }, first.el, last.el, username.el, email.el, role?.el, password.el, branchField, active), slot);
  const sheet = openSheet({ title: editing ? `Edit ${user.username}` : "Add person", description: isSuper() ? null : "New accounts here are always Staff.", content: form });
  sheet.foot.replaceChildren(h("button", { class: "btn", type: "button", onclick: sheet.close }, "Cancel"), save);
  sheet.el.append(sheet.foot);
  (editing ? first : username).control.focus();

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    busy(save, async () => {
      clear(slot);
      const body = {
        username: username.control.value.trim(),
        email: email.control.value.trim(),
        first_name: first.control.value.trim(),
        last_name: last.control.value.trim(),
        branches: boxes.map((l) => l.querySelector("input")).filter((i) => i.checked).map((i) => Number(i.value)),
      };
      if (role) body.role = role.control.value;
      if (password.control.value) body.password = password.control.value;
      if (editing) body.is_active = active.querySelector("input").checked;
      try {
        if (editing) await api.patch(`/users/${user.id}/`, body);
        else await api.post("/users/", body);
        toast(editing ? `${body.username} saved.` : `${body.username} added.`);
        sheet.close();
        if (user?.id === state.me.id) tellShell(); // own branches may have changed: rebuild the rail
        else onDone?.();
      } catch (err) {
        showError(form, slot, err);
      }
    });
  });
  save.addEventListener("click", () => form.requestSubmit());
}

// ------------------------------------------------------------------ branches
function branchesView(root, ctx) {
  const ticket = latest();
  const results = h("div", { "aria-live": "polite" });
  const toolbar = h("div", { class: "toolbar" }, h("div", { class: "grow" }), h("button", { class: "btn btn-primary", type: "button", onclick: () => openBranchForm({}) }, "Add branch"));

  async function load() {
    const fresh = ticket();
    clear(results).append(loading());
    try {
      const rows = await api.listAll("/branches/", { ordering: "name" });
      if (!fresh()) return;
      ctx.branches = rows;
      clear(results);
      if (!rows.length) {
        results.append(emptyState("No branches yet", "Add the first branch so people can start selling."));
        return;
      }
      const columns = [
        { label: "Branch", cell: (b) => h("button", { class: "link-btn", type: "button", onclick: () => openBranchForm({ branch: b }) }, b.name) },
        { label: "Code", cell: (b) => b.code },
        { label: "Address", cell: (b) => b.address || "" },
        { label: "Phone", cell: (b) => b.phone || "" },
        { label: "Status", cell: (b) => (b.is_active ? chip("Active", "ok") : chip("Inactive", "bad")) },
        { label: "", actions: true, cell: (b) => h("span", { class: "row", style: "justify-content:flex-end;flex-wrap:nowrap" },
          h("button", { class: "btn btn-sm", type: "button", "aria-label": `Edit ${b.name}`, onclick: () => openBranchForm({ branch: b }) }, "Edit"),
          b.is_active
            ? h("button", { class: "btn btn-sm", type: "button", "aria-label": `Deactivate ${b.name}`, onclick: () => setActive(b, false) }, "Deactivate")
            : h("button", { class: "btn btn-sm", type: "button", "aria-label": `Reactivate ${b.name}`, onclick: () => setActive(b, true) }, "Reactivate")) },
      ];
      results.append(table({ columns, rows, caption: "Branches" }));
    } catch (err) {
      if (fresh()) clear(results).append(errorNotice(err));
    }
  }

  async function setActive(b, value) {
    if (!value) {
      const yes = await confirmDialog({ title: `Deactivate ${b.name}?`, message: "Nobody can sell or receive stock there until it is active again. Its invoices and stock history stay.", confirmLabel: "Deactivate", danger: true });
      if (!yes) return;
    }
    try {
      await api.patch(`/branches/${b.id}/`, { is_active: value });
      toast(value ? `${b.name} is active again.` : `${b.name} deactivated.`);
      tellShell();
    } catch (err) {
      toast(err.message, "bad");
    }
  }

  root.append(toolbar, results);
  load();
}

function openBranchForm({ branch }) {
  const editing = Boolean(branch);
  const slot = h("div", { "aria-live": "polite" });
  const form = h("form", { class: "stack", autocomplete: "off" });
  const name = field({ label: "Name", name: "name", required: true, value: branch?.name ?? "", attrs: { maxlength: "120", autocomplete: "off" } });
  const code = field({ label: "Code", name: "code", required: true, value: branch?.code ?? "", attrs: { maxlength: "10", autocomplete: "off", autocapitalize: "characters" }, hint: "Up to 10 letters. It starts every invoice number from this branch." });
  const phone = field({ label: "Phone", name: "phone", value: branch?.phone ?? "", attrs: { maxlength: "30", autocomplete: "off" } });
  const address = field({ label: "Address", name: "address", rows: 2, span2: true, value: branch?.address ?? "" });
  const active = editing ? h("label", { class: "check span-2" }, h("input", { type: "checkbox", name: "is_active", checked: branch.is_active }), "Active (can sell and receive stock)") : null;
  const save = h("button", { class: "btn btn-primary", type: "button" }, editing ? "Save changes" : "Add branch");

  form.append(h("div", { class: "form-grid" }, name.el, code.el, phone.el, h("span"), address.el, active), slot);
  const sheet = openSheet({ title: editing ? `Edit ${branch.name}` : "Add branch", content: form });
  sheet.foot.replaceChildren(h("button", { class: "btn", type: "button", onclick: sheet.close }, "Cancel"), save);
  sheet.el.append(sheet.foot);
  name.control.focus();

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    busy(save, async () => {
      clear(slot);
      const body = { name: name.control.value.trim(), code: code.control.value.trim().toUpperCase(), phone: phone.control.value.trim(), address: address.control.value.trim() };
      if (editing) body.is_active = active.querySelector("input").checked;
      try {
        if (editing) await api.patch(`/branches/${branch.id}/`, body);
        else await api.post("/branches/", body);
        toast(editing ? `${body.name} saved.` : `${body.name} added.`);
        sheet.close();
        tellShell(); // rebuilds the rail and re-mounts this page, which reloads the list
      } catch (err) {
        showError(form, slot, err);
      }
    });
  });
  save.addEventListener("click", () => form.requestSubmit());
}
