// Stock: what is on the shelf, by batch (with receive and adjust for admins), plus the ledger of every change.
import { ApiError, api } from "../api.js";
import { clear, debounce, fmtDateTime, fmtMoney, h, todayUTC } from "../dom.js";
import { currentBranch, isAdmin, state } from "../state.js";
import { latest, table } from "../table.js";
import { busy, chip, emptyState, errorNotice, field, loading, openSheet, pager, shelfLife, showError, toast } from "../ui.js";

const PAGE_SIZE = 25;
const MOVEMENT_LABEL = { PURCHASE: "Received", ADJUSTMENT: "Adjustment", SALE: "Sale", VOID_RETURN: "Void return" };
const MANY_BRANCHES = () => state.branches.length > 1;

export async function mount(root) {
  let tab = "batches";
  const body = h("div");
  const seg = h("div", { class: "seg", role: "group", "aria-label": "Stock view" });
  const head = h("div", { class: "page-head" });

  function show(next) {
    tab = next;
    seg.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.tab === tab)));
    clear(body);
    if (tab === "batches") batchesView(body);
    else ledgerView(body);
  }
  for (const [key, label] of [["batches", "Batches"], ["ledger", "Ledger"]]) {
    seg.append(h("button", { type: "button", dataset: { tab: key }, "aria-pressed": String(key === tab), onclick: () => show(key) }, label));
  }

  head.append(h("div", null, h("h1", null, "Stock"), h("p", null, isAdmin() ? "Every batch on the shelf, oldest expiry first. Receive deliveries and correct counts here." : "Every batch on the shelf, oldest expiry first. Admins receive deliveries and correct counts.")), seg);
  root.append(head, body);
  show(tab);
}

// ------------------------------------------------------------------ batches
function batchesView(root) {
  const filters = { search: "", branch: String(currentBranch()?.id ?? ""), view: "in_date", page: 1 };
  const ticket = latest();
  const results = h("div", { "aria-live": "polite" });

  const search = h("input", { class: "input", id: "stk-q", type: "search", placeholder: "Medicine, SKU or batch number", autocomplete: "off" });
  search.addEventListener("input", debounce(() => {
    filters.search = search.value.trim();
    filters.page = 1;
    load();
  }));
  const toolbar = h("div", { class: "toolbar" }, h("div", { class: "field grow-field" }, h("label", { for: "stk-q" }, "Search"), search));

  if (MANY_BRANCHES()) {
    const sel = field({ label: "Branch", name: "branch", options: [{ value: "", label: "All my branches" }, ...state.branches.map((b) => ({ value: String(b.id), label: b.name }))], value: filters.branch });
    sel.control.addEventListener("change", () => {
      filters.branch = sel.control.value;
      filters.page = 1;
      load();
    });
    toolbar.append(sel.el);
  }
  const view = field({ label: "Show", name: "view", options: [{ value: "in_date", label: "In date, with stock" }, { value: "expired", label: "Expired, still counted" }, { value: "empty", label: "Sold out" }, { value: "all", label: "All batches" }], value: filters.view });
  view.control.addEventListener("change", () => {
    filters.view = view.control.value;
    filters.page = 1;
    load();
  });
  toolbar.append(view.el);
  if (isAdmin()) toolbar.append(h("button", { class: "btn btn-primary", type: "button", onclick: () => openReceive({ onDone: load }) }, "Receive stock"));

  const params = () => {
    const p = { search: filters.search, branch: filters.branch, page: filters.page, page_size: PAGE_SIZE, ordering: "expiry_date" };
    if (filters.view === "in_date") Object.assign(p, { in_stock: true, expired: false });
    if (filters.view === "expired") Object.assign(p, { in_stock: true, expired: true });
    if (filters.view === "empty") p.in_stock = false;
    return p;
  };

  async function load() {
    const fresh = ticket();
    clear(results).append(loading());
    try {
      const data = await api.get("/inventory/batches/", params());
      if (!fresh()) return;
      clear(results);
      if (!data.results.length) {
        const filtered = filters.search || filters.view !== "in_date";
        results.append(emptyState(filtered ? "No batches match" : "Nothing on the shelf", filtered ? "Change the filters to see other batches." : isAdmin() ? "Receive stock to add the first batch." : "An admin needs to receive stock first."));
        return;
      }
      const columns = [
        { label: "Medicine", cell: (b) => h("div", null, h("div", { class: "cell-main" }, b.medicine_name), h("div", { class: "cell-sub" }, b.medicine_sku)) },
        { label: "Batch", cell: (b) => b.batch_number },
        ...(MANY_BRANCHES() ? [{ label: "Branch", cell: (b) => b.branch_code }] : []),
        { label: "Shelf life", cell: (b) => shelfLife(b.expiry_date) },
        { label: "Quantity", num: true, cell: (b) => String(b.quantity) },
        { label: "Cost each", num: true, cell: (b) => fmtMoney(b.cost_price) },
        ...(isAdmin() ? [{ label: "", actions: true, cell: (b) => h("button", { class: "btn btn-sm", type: "button", "aria-label": `Adjust batch ${b.batch_number} of ${b.medicine_name}`, onclick: () => openAdjust(b, { onDone: load }) }, "Adjust") }] : []),
      ];
      results.append(table({ columns, rows: data.results, caption: "Batches" }), pager({ page: filters.page, size: PAGE_SIZE, count: data.count, onPage: (p) => { filters.page = p; load(); } }));
    } catch (err) {
      if (fresh()) clear(results).append(errorNotice(err));
    }
  }

  root.append(toolbar, results);
  load();
}

// ------------------------------------------------------------------ receive
async function openReceive({ onDone }) {
  const slot = h("div", { "aria-live": "polite" });
  const form = h("form", { class: "stack" });
  const content = h("div", null, loading("Loading medicines"));
  const sheet = openSheet({ title: "Receive stock", description: "Adds a new batch and records it in the ledger.", content });

  let medicines;
  try {
    medicines = await api.listAll("/medicines/", { is_active: true });
  } catch (err) {
    clear(content).append(errorNotice(err));
    return;
  }
  if (!medicines.length) {
    clear(content).append(emptyState("No medicines to receive", "Add the medicine under Medicines first."));
    return;
  }

  const branch = field({ label: "Branch", name: "branch", required: true, options: state.branches.map((b) => ({ value: String(b.id), label: b.name })), value: String(currentBranch()?.id ?? "") });
  const medicine = field({ label: "Medicine", name: "medicine", required: true, span2: true, options: [{ value: "", label: "Choose a medicine" }, ...medicines.map((m) => ({ value: String(m.id), label: `${m.name} (${m.sku})` }))] });
  const batchNo = field({ label: "Batch number", name: "batch_number", required: true, attrs: { maxlength: "64", autocomplete: "off" }, hint: "As printed on the pack." });
  const expiry = field({ label: "Expiry date", name: "expiry_date", type: "date", required: true, attrs: { min: todayUTC() } });
  const qty = field({ label: "Quantity", name: "quantity", required: true, attrs: { inputmode: "numeric", autocomplete: "off", pattern: "[0-9]+", title: "A whole number of units" } });
  const cost = field({ label: "Cost per unit", name: "cost_price", required: true, value: "0.00", attrs: { inputmode: "decimal", autocomplete: "off", pattern: "[0-9]+(\\.[0-9]{1,2})?", title: "An amount like 2.50" } });
  const save = h("button", { class: "btn btn-primary", type: "button" }, "Receive stock");

  form.append(h("div", { class: "form-grid" }, medicine.el, branch.el, batchNo.el, expiry.el, qty.el, cost.el), slot);
  clear(content).append(form);
  sheet.foot.replaceChildren(h("button", { class: "btn", type: "button", onclick: sheet.close }, "Cancel"), save);
  if (!sheet.el.contains(sheet.foot)) sheet.el.append(sheet.foot);
  medicine.control.focus();

  const submit = () =>
    busy(save, async () => {
      clear(slot);
      try {
        const batch = await api.post("/inventory/batches/", {
          branch: Number(branch.control.value),
          medicine: Number(medicine.control.value),
          batch_number: batchNo.control.value.trim(),
          expiry_date: expiry.control.value,
          quantity: Number(qty.control.value),
          cost_price: cost.control.value.trim() || "0.00",
        });
        toast(`Received ${batch.quantity} of ${batch.medicine_name} in batch ${batch.batch_number}.`);
        sheet.close();
        onDone?.();
      } catch (err) {
        showError(form, slot, err);
      }
    });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submit();
  });
  save.addEventListener("click", () => form.requestSubmit());
}

// ------------------------------------------------------------------ adjust
function openAdjust(batch, { onDone }) {
  const slot = h("div", { "aria-live": "polite" });
  let sign = -1;
  const form = h("form", { class: "stack" });
  const amount = field({ label: "Units", name: "quantity_change", required: true, attrs: { inputmode: "numeric", autocomplete: "off", pattern: "[0-9]+", title: "A whole number of units" } });
  const reason = field({ label: "Reason", name: "reason", required: true, span2: true, attrs: { maxlength: "255", list: "adjust-reasons", autocomplete: "off" }, hint: "Kept in the ledger. Pick a suggestion or write your own." });
  const preview = h("p", { class: "muted", "aria-live": "polite" });
  const save = h("button", { class: "btn btn-primary", type: "button" }, "Save adjustment");
  const seg = h("div", { class: "seg", role: "group", "aria-label": "Direction" });

  const refresh = () => {
    seg.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.sign) === sign)));
    const n = Number(amount.control.value);
    if (Number.isInteger(n) && n > 0) {
      const after = batch.quantity + sign * n;
      preview.textContent = after < 0 ? `This batch only holds ${batch.quantity}, so you can't remove ${n}.` : `The batch will hold ${after}.`;
      save.disabled = after < 0;
    } else {
      preview.textContent = `The batch holds ${batch.quantity} now.`;
      save.disabled = false;
    }
  };
  for (const [s, label] of [[-1, "Remove units"], [1, "Add units"]]) {
    seg.append(h("button", { type: "button", dataset: { sign: String(s) }, onclick: () => { sign = s; refresh(); } }, label));
  }
  amount.control.addEventListener("input", refresh);

  form.append(
    h("dl", { class: "facts" }, h("div", null, h("dt", null, "Medicine"), h("dd", null, batch.medicine_name)), h("div", null, h("dt", null, "Batch"), h("dd", null, batch.batch_number)), h("div", null, h("dt", null, "On hand"), h("dd", null, String(batch.quantity))), h("div", null, h("dt", null, "Shelf life"), h("dd", null, shelfLife(batch.expiry_date)))),
    h("div", { class: "field" }, h("span", { class: "field-label" }, "Change"), seg),
    h("div", { class: "form-grid" }, amount.el, h("div", { class: "field", style: "align-content:end" }, preview), reason.el),
    h("datalist", { id: "adjust-reasons" }, ["Damaged in storage", "Expired, removed from shelf", "Stock count correction", "Found during stock count"].map((r) => h("option", { value: r }))),
    slot,
  );
  const sheet = openSheet({ title: "Adjust batch", description: "Every change is written to the ledger with your name.", content: form, actions: [] });
  sheet.foot.replaceChildren(h("button", { class: "btn", type: "button", onclick: sheet.close }, "Cancel"), save);
  sheet.el.append(sheet.foot);
  refresh();
  amount.control.focus();

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const n = Number(amount.control.value);
    if (!Number.isInteger(n) || n < 1) {
      showError(form, slot, new ApiError(400, "validation_error", "Check the highlighted fields.", { quantity_change: ["Enter a whole number of units, 1 or more."] }));
      return;
    }
    busy(save, async () => {
      clear(slot);
      try {
        const res = await api.post(`/inventory/batches/${batch.id}/adjust/`, { quantity_change: sign * n, reason: reason.control.value.trim() });
        toast(`Batch ${batch.batch_number} now holds ${res.batch.quantity}.`);
        sheet.close();
        onDone?.();
      } catch (err) {
        showError(form, slot, err);
        if (err.code === "insufficient_stock") onDone?.();
      }
    });
  });
  save.addEventListener("click", () => form.requestSubmit());
}

// ------------------------------------------------------------------ ledger
function ledgerView(root) {
  const filters = { search: "", branch: String(currentBranch()?.id ?? ""), movement_type: "", date_from: "", date_to: "", page: 1 };
  const ticket = latest();
  const results = h("div", { "aria-live": "polite" });

  const search = h("input", { class: "input", id: "led-q", type: "search", placeholder: "Medicine, batch or reason", autocomplete: "off" });
  search.addEventListener("input", debounce(() => {
    filters.search = search.value.trim();
    filters.page = 1;
    load();
  }));
  const toolbar = h("div", { class: "toolbar" }, h("div", { class: "field grow-field" }, h("label", { for: "led-q" }, "Search"), search));

  const bind = (f, key) => {
    f.control.addEventListener("change", () => {
      filters[key] = f.control.value;
      filters.page = 1;
      load();
    });
    toolbar.append(f.el);
  };
  if (MANY_BRANCHES()) bind(field({ label: "Branch", name: "branch", options: [{ value: "", label: "All my branches" }, ...state.branches.map((b) => ({ value: String(b.id), label: b.name }))], value: filters.branch }), "branch");
  bind(field({ label: "Type", name: "movement_type", options: [{ value: "", label: "All types" }, ...Object.entries(MOVEMENT_LABEL).map(([value, label]) => ({ value, label }))] }), "movement_type");
  bind(field({ label: "From", name: "date_from", type: "date" }), "date_from");
  bind(field({ label: "To", name: "date_to", type: "date" }), "date_to");

  async function load() {
    const fresh = ticket();
    clear(results).append(loading());
    try {
      const data = await api.get("/inventory/movements/", { ...filters, page_size: PAGE_SIZE, ordering: "-created_at" });
      if (!fresh()) return;
      clear(results);
      if (!data.results.length) {
        results.append(emptyState("No movements match", "The ledger records every receipt, sale, void and adjustment."));
        return;
      }
      const columns = [
        { label: "When", cell: (m) => fmtDateTime(m.created_at) },
        { label: "Type", cell: (m) => chip(MOVEMENT_LABEL[m.movement_type] ?? m.movement_type) },
        { label: "Medicine", cell: (m) => h("div", null, h("div", { class: "cell-main" }, m.medicine_name), h("div", { class: "cell-sub" }, `Batch ${m.batch_number}${MANY_BRANCHES() ? `, ${m.branch_code}` : ""}`)) },
        { label: "Change", num: true, cell: (m) => h("span", { class: "change" }, `${m.quantity_change > 0 ? "+" : "−"}${Math.abs(m.quantity_change)}`) },
        { label: "Balance", num: true, cell: (m) => `${m.quantity_before} → ${m.quantity_after}` },
        { label: "Note", cell: (m) => m.reason || "" },
        { label: "By", cell: (m) => m.created_by_username ?? "" },
      ];
      results.append(table({ columns, rows: data.results, caption: "Stock ledger", compact: true }), pager({ page: filters.page, size: PAGE_SIZE, count: data.count, onPage: (p) => { filters.page = p; load(); } }));
    } catch (err) {
      if (fresh()) clear(results).append(errorNotice(err));
    }
  }

  root.append(toolbar, results);
  load();
}
