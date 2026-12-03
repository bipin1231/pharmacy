// Medicines: the catalogue with live stock, and (for admins) add, edit, deactivate and categories.
import { api } from "../api.js";
import { LOW_STOCK } from "../config.js";
import { clear, debounce, fmtMoney, h } from "../dom.js";
import { isAdmin } from "../state.js";
import { latest, table } from "../table.js";
import { busy, chip, confirmDialog, emptyState, errorNotice, field, loading, openSheet, pager, shelfLife, showError, toast } from "../ui.js";

const PAGE_SIZE = 20;

export async function mount(root) {
  const admin = isAdmin();
  const filters = { search: "", category: "", stock: "", is_active: "true", page: 1 };
  const ticket = latest();
  const results = h("div", { "aria-live": "polite" });
  let categories = [];

  root.append(loading());
  try {
    categories = await api.listAll("/categories/");
  } catch (err) {
    clear(root).append(errorNotice(err));
    return;
  }
  clear(root);

  const search = h("input", { class: "input", id: "med-q", type: "search", placeholder: "Name, generic name or SKU", autocomplete: "off" });
  search.addEventListener("input", debounce(() => {
    filters.search = search.value.trim();
    filters.page = 1;
    load();
  }));
  const toolbar = h("div", { class: "toolbar" }, h("div", { class: "field grow-field" }, h("label", { for: "med-q" }, "Search"), search));

  const categorySel = field({ label: "Category", name: "category", options: categoryOptions("All categories") });
  const stockSel = field({ label: "Stock", name: "stock", options: [{ value: "", label: "Any level" }, { value: "low", label: `Low (${LOW_STOCK} or fewer)` }, { value: "expiring", label: "Expiring within 30 days" }] });
  const bind = (f, key) => {
    f.control.addEventListener("change", () => {
      filters[key] = f.control.value;
      filters.page = 1;
      load();
    });
    toolbar.append(f.el);
  };
  bind(categorySel, "category");
  bind(stockSel, "stock");
  if (admin) {
    bind(field({ label: "Listing", name: "is_active", options: [{ value: "true", label: "Active" }, { value: "false", label: "Deactivated" }] }), "is_active");
    toolbar.append(
      h("button", { class: "btn", type: "button", onclick: () => openCategories({ categories, onChange: async () => { await refreshCategories(); load(); } }) }, "Categories"),
      h("button", { class: "btn btn-primary", type: "button", onclick: () => openMedicineForm({ categories, onDone: load }) }, "Add medicine"),
    );
  }

  function categoryOptions(allLabel) {
    return [{ value: "", label: allLabel }, ...categories.map((c) => ({ value: String(c.id), label: c.name }))];
  }

  async function refreshCategories() {
    categories = await api.listAll("/categories/");
    const keep = categorySel.control.value;
    categorySel.control.replaceChildren(...categoryOptions("All categories").map((o) => h("option", { value: o.value }, o.label)));
    categorySel.control.value = categories.some((c) => String(c.id) === keep) ? keep : "";
    filters.category = categorySel.control.value;
  }

  const params = () => {
    const p = { search: filters.search, category: filters.category, page: filters.page, page_size: PAGE_SIZE, ordering: "name" };
    if (admin) p.is_active = filters.is_active;
    if (filters.stock === "low") p.low_stock = true;
    if (filters.stock === "expiring") p.expiring_within_days = 30;
    return p;
  };

  async function load() {
    const fresh = ticket();
    clear(results).append(loading());
    try {
      const data = await api.get("/medicines/", params());
      if (!fresh()) return;
      clear(results);
      if (!data.results.length) {
        const filtered = filters.search || filters.category || filters.stock || filters.is_active === "false";
        results.append(emptyState(filtered ? "No medicines match" : "No medicines yet", filtered ? "Change the filters to see other medicines." : admin ? "Add the first medicine, then receive stock for it." : "An admin needs to add medicines first."));
        return;
      }
      const edit = (m) => openMedicineForm({ medicine: m, categories, onDone: load });
      const columns = [
        { label: "Medicine", cell: (m) => h("div", null, admin ? h("button", { class: "link-btn", type: "button", onclick: () => edit(m) }, m.name) : h("div", { class: "cell-main" }, m.name), m.generic_name ? h("div", { class: "cell-sub" }, m.generic_name) : null) },
        { label: "SKU", cell: (m) => m.sku },
        { label: "Category", cell: (m) => m.category_name },
        { label: "Price", num: true, cell: (m) => fmtMoney(m.price) },
        { label: "In stock", num: true, cell: (m) => (m.total_quantity <= LOW_STOCK ? h("span", null, chip("Low", "soon"), " ", m.total_quantity === 0 ? "None" : String(m.total_quantity)) : String(m.total_quantity)) },
        { label: "Nearest expiry", cell: (m) => shelfLife(m.nearest_expiry) },
        ...(admin ? [{ label: "", actions: true, cell: (m) => h("span", { class: "row", style: "justify-content:flex-end;flex-wrap:nowrap" }, h("button", { class: "btn btn-sm", type: "button", "aria-label": `Edit ${m.name}`, onclick: () => edit(m) }, "Edit"), m.is_active ? h("button", { class: "btn btn-sm", type: "button", "aria-label": `Deactivate ${m.name}`, onclick: () => deactivate(m) }, "Deactivate") : h("button", { class: "btn btn-sm", type: "button", "aria-label": `Reactivate ${m.name}`, onclick: () => reactivate(m) }, "Reactivate")) }] : []),
      ];
      results.append(table({ columns, rows: data.results, caption: "Medicines" }), pager({ page: filters.page, size: PAGE_SIZE, count: data.count, onPage: (p) => { filters.page = p; load(); } }));
    } catch (err) {
      if (fresh()) clear(results).append(errorNotice(err));
    }
  }

  async function deactivate(m) {
    const yes = await confirmDialog({ title: `Deactivate ${m.name}?`, message: "It disappears from the sell screen and from receiving. Past invoices and stock history stay as they are, and you can reactivate it later.", confirmLabel: "Deactivate", danger: true });
    if (!yes) return;
    try {
      await api.del(`/medicines/${m.id}/`);
      toast(`${m.name} deactivated.`);
      load();
    } catch (err) {
      toast(err.message, "bad");
    }
  }

  async function reactivate(m) {
    try {
      await api.patch(`/medicines/${m.id}/`, { is_active: true });
      toast(`${m.name} is active again.`);
      load();
    } catch (err) {
      toast(err.message, "bad");
    }
  }

  const blurb = admin ? "The shared catalogue. Quantity and expiry are counted over your branches, from batches still in date." : "Quantity and expiry are counted over your branches, from batches still in date.";
  root.append(h("div", { class: "page-head" }, h("div", null, h("h1", null, "Medicines"), h("p", null, blurb))), toolbar, results);
  await load();
}

// ------------------------------------------------------------------ add / edit
function openMedicineForm({ medicine, categories, onDone }) {
  const editing = Boolean(medicine);
  const slot = h("div", { "aria-live": "polite" });
  const form = h("form", { class: "stack" });
  const name = field({ label: "Name", name: "name", required: true, value: medicine?.name ?? "", attrs: { maxlength: "200", autocomplete: "off" } });
  const generic = field({ label: "Generic name", name: "generic_name", value: medicine?.generic_name ?? "", attrs: { maxlength: "200", autocomplete: "off" }, hint: "Optional. Helps staff find it by what it contains." });
  const category = field({ label: "Category", name: "category", required: true, options: [{ value: "", label: "Choose a category" }, ...categories.map((c) => ({ value: String(c.id), label: c.name }))], value: medicine ? String(medicine.category) : "" });
  const sku = field({ label: "SKU", name: "sku", required: true, value: medicine?.sku ?? "", attrs: { maxlength: "64", autocomplete: "off" }, hint: "Must be unique." });
  const price = field({ label: "Selling price", name: "price", required: true, value: medicine?.price ?? "", attrs: { inputmode: "decimal", autocomplete: "off", pattern: "[0-9]+(\\.[0-9]{1,2})?", title: "An amount like 4.50" } });
  const description = field({ label: "Notes", name: "description", rows: 3, span2: true, value: medicine?.description ?? "" });
  const active = editing
    ? h("label", { class: "check span-2" }, h("input", { type: "checkbox", name: "is_active", checked: medicine.is_active }), "Active (can be sold and received)")
    : null;
  const save = h("button", { class: "btn btn-primary", type: "button" }, editing ? "Save changes" : "Add medicine");

  if (!categories.length) form.append(h("div", { class: "notice notice-bad" }, h("strong", null, "Add a category first."), h("div", null, "Every medicine belongs to a category. Close this and use Categories.")));
  form.append(h("div", { class: "form-grid" }, name.el, generic.el, category.el, sku.el, price.el, description.el, active), slot);
  const sheet = openSheet({ title: editing ? `Edit ${medicine.name}` : "Add medicine", content: form });
  sheet.foot.replaceChildren(h("button", { class: "btn", type: "button", onclick: sheet.close }, "Cancel"), save);
  sheet.el.append(sheet.foot);
  name.control.focus();

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    busy(save, async () => {
      clear(slot);
      const body = { name: name.control.value.trim(), generic_name: generic.control.value.trim(), category: Number(category.control.value), sku: sku.control.value.trim(), price: price.control.value.trim(), description: description.control.value.trim() };
      try {
        if (editing) {
          body.is_active = active.querySelector("input").checked;
          await api.patch(`/medicines/${medicine.id}/`, body);
          toast(`${body.name} saved.`);
        } else {
          await api.post("/medicines/", body);
          toast(`${body.name} added. Receive stock to start selling it.`);
        }
        sheet.close();
        onDone?.();
      } catch (err) {
        showError(form, slot, err);
      }
    });
  });
  save.addEventListener("click", () => form.requestSubmit());
}

// ------------------------------------------------------------------ categories
// A category has one field, so a validation problem reads better as a plain sentence than as a highlighted input.
const problem = (err) => (err.code === "validation_error" && err.details?.name ? errorNotice([err.details.name].flat()[0]) : errorNotice(err));

function openCategories({ categories, onChange }) {
  const slot = h("div", { "aria-live": "polite" });
  const list = h("div", { class: "stack-sm" });
  const nameIn = h("input", { class: "input", id: "cat-new", placeholder: "New category name", maxlength: "120", autocomplete: "off", "aria-label": "New category name" });
  const addBtn = h("button", { class: "btn btn-primary", type: "button" }, "Add category");
  let rows = [...categories];
  let changed = false;

  const sheet = openSheet({ title: "Categories", description: "Group medicines so they are easy to filter.", content: h("div", { class: "stack" }, h("div", { class: "row" }, h("div", { class: "grow" }, nameIn), addBtn), slot, list), onClose: () => changed && onChange?.() });

  function render() {
    clear(list);
    if (!rows.length) list.append(emptyState("No categories yet", "Add one above."));
    for (const c of rows) {
      const view = h("div", { class: "row", style: "justify-content:space-between;flex-wrap:nowrap;padding:6px 0;border-bottom:1px solid var(--rule)" });
      const label = h("span", { class: "cell-main" }, c.name);
      const rename = h("button", { class: "btn btn-sm", type: "button", "aria-label": `Rename ${c.name}`, onclick: () => edit() }, "Rename");
      const del = h("button", { class: "btn btn-sm", type: "button", "aria-label": `Delete ${c.name}`, onclick: () => remove() }, "Delete");
      view.append(label, h("span", { class: "row", style: "flex-wrap:nowrap" }, rename, del));
      list.append(view);

      function edit() {
        const input = h("input", { class: "input", value: c.name, maxlength: "120", "aria-label": `New name for ${c.name}` });
        const ok = h("button", { class: "btn btn-sm btn-primary", type: "button" }, "Save");
        const no = h("button", { class: "btn btn-sm", type: "button", onclick: render }, "Cancel");
        ok.addEventListener("click", () =>
          busy(ok, async () => {
            clear(slot);
            try {
              const saved = await api.patch(`/categories/${c.id}/`, { name: input.value.trim() });
              rows = rows.map((r) => (r.id === c.id ? saved : r));
              changed = true;
              render();
            } catch (err) {
              slot.append(problem(err));
            }
          }),
        );
        input.addEventListener("keydown", (e) => e.key === "Enter" && ok.click());
        view.replaceChildren(h("div", { class: "grow" }, input), h("span", { class: "row", style: "flex-wrap:nowrap" }, ok, no));
        input.focus();
        input.select();
      }

      async function remove() {
        clear(slot);
        const yes = await confirmDialog({ title: `Delete ${c.name}?`, message: "This only works if no medicine uses the category.", confirmLabel: "Delete category", danger: true });
        if (!yes) return;
        try {
          await api.del(`/categories/${c.id}/`);
          rows = rows.filter((r) => r.id !== c.id);
          changed = true;
          render();
        } catch (err) {
          slot.append(errorNotice(err));
        }
      }
    }
  }

  const add = () =>
    busy(addBtn, async () => {
      clear(slot);
      const value = nameIn.value.trim();
      if (!value) {
        slot.append(errorNotice("Type a category name first."));
        nameIn.focus();
        return;
      }
      try {
        const created = await api.post("/categories/", { name: value });
        rows = [...rows, created].sort((a, b) => a.name.localeCompare(b.name));
        nameIn.value = "";
        changed = true;
        render();
        nameIn.focus();
      } catch (err) {
        slot.append(problem(err));
      }
    });
  addBtn.addEventListener("click", add);
  nameIn.addEventListener("keydown", (e) => e.key === "Enter" && add());
  render();
  nameIn.focus();
}
