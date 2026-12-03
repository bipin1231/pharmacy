// Invoices: browse, open one, void it (admins).
import { api } from "../api.js";
import { append, clear, debounce, fmtDate, fmtDateTime, fmtMoney, h } from "../dom.js";
import { branchName, currentBranch, isAdmin, state } from "../state.js";
import { table, latest } from "../table.js";
import { busy, chip, emptyState, errorNotice, field, loading, openSheet, pager, toast } from "../ui.js";

const PAGE_SIZE = 20;

export async function mount(root) {
  const filters = { search: "", status: "", branch: state.branches.length > 1 ? String(currentBranch()?.id ?? "") : "", date_from: "", date_to: "", page: 1 };
  const ticket = latest();
  const results = h("div", { "aria-live": "polite" });

  const search = h("input", { class: "input", id: "inv-q", type: "search", placeholder: "Invoice number, customer or phone", autocomplete: "off" });
  search.addEventListener("input", debounce(() => {
    filters.search = search.value.trim();
    filters.page = 1;
    load();
  }));

  const statusSeg = h("div", { class: "seg", role: "group", "aria-label": "Status" });
  for (const [value, label] of [["", "All"], ["COMPLETED", "Completed"], ["VOID", "Void"]]) {
    statusSeg.append(h("button", { type: "button", "aria-pressed": String(filters.status === value), dataset: { value }, onclick: () => {
      filters.status = value;
      filters.page = 1;
      statusSeg.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.value === value)));
      load();
    } }, label));
  }

  const toolbar = h("div", { class: "toolbar" }, h("div", { class: "field grow-field" }, h("label", { for: "inv-q" }, "Search"), search), h("div", { class: "field" }, h("span", { class: "field-label" }, "Status"), statusSeg));

  if (state.branches.length > 1) {
    const sel = field({ label: "Branch", name: "branch", options: [{ value: "", label: "All my branches" }, ...state.branches.map((b) => ({ value: String(b.id), label: b.name }))], value: filters.branch });
    sel.control.addEventListener("change", () => {
      filters.branch = sel.control.value;
      filters.page = 1;
      load();
    });
    toolbar.append(sel.el);
  }
  for (const [key, label] of [["date_from", "From"], ["date_to", "To"]]) {
    const f = field({ label, name: key, type: "date" });
    f.control.addEventListener("change", () => {
      filters[key] = f.control.value;
      filters.page = 1;
      load();
    });
    toolbar.append(f.el);
  }

  async function load() {
    const fresh = ticket();
    clear(results).append(loading());
    try {
      const data = await api.get("/invoices/", { ...filters, page_size: PAGE_SIZE, ordering: "-created_at" });
      if (!fresh()) return;
      clear(results);
      if (!data.results.length) {
        results.append(emptyState(filters.search || filters.status || filters.date_from || filters.date_to ? "No invoices match" : "No invoices yet", filters.search || filters.status ? "Clear a filter to see more." : "Sales you complete appear here."));
        return;
      }
      const columns = [
        { label: "Invoice", cell: (r) => h("button", { class: "link-btn", type: "button", onclick: () => openInvoice(r, { onChange: load }) }, r.invoice_number) },
        { label: "Date", cell: (r) => fmtDateTime(r.created_at) },
        { label: "Customer", cell: (r) => h("div", null, h("div", { class: "cell-main" }, r.customer_name), r.customer_phone ? h("div", { class: "cell-sub" }, r.customer_phone) : null) },
        ...(state.branches.length > 1 ? [{ label: "Branch", cell: (r) => r.branch_code }] : []),
        { label: "Sold by", cell: (r) => r.created_by_username },
        { label: "Items", num: true, cell: (r) => String(r.items.reduce((n, i) => n + i.quantity, 0)) },
        { label: "Total", num: true, cell: (r) => fmtMoney(r.total_amount) },
        { label: "Status", cell: (r) => (r.status === "VOID" ? chip("Void", "bad") : chip("Completed", "ok")) },
      ];
      results.append(table({ columns, rows: data.results, onRow: (r) => openInvoice(r, { onChange: load }), caption: "Invoices" }), pager({ page: filters.page, size: PAGE_SIZE, count: data.count, onPage: (p) => { filters.page = p; load(); } }));
    } catch (err) {
      if (fresh()) clear(results).append(errorNotice(err));
    }
  }

  const blurb = isAdmin() ? "Every invoice for your branches. Open one to see which batches it drew from, or to void it." : "The invoices you created. Open one to see which batches it drew from.";
  root.append(h("div", { class: "page-head" }, h("div", null, h("h1", null, "Invoices"), h("p", null, blurb))), toolbar, results);
  await load();
}

/** Show one invoice in a dialog. onChange runs after a void so the caller can refresh. */
export function openInvoice(invoice, { onChange } = {}) {
  const slot = h("div", { "aria-live": "polite" });
  const content = h("div", { class: "stack" });
  const sheet = openSheet({ title: invoice.invoice_number, description: `${invoice.customer_name}`, content, wide: true });
  let current = invoice;

  function render() {
    const inv = current;
    const isVoid = inv.status === "VOID";
    const lineRows = inv.items.flatMap((item) => [
      h("tr", null, h("td", null, h("div", { class: "cell-main" }, item.medicine_name), h("div", { class: "cell-sub" }, item.medicine_sku)), h("td", { class: "num" }, item.quantity), h("td", { class: "num" }, fmtMoney(item.unit_price)), h("td", { class: "num" }, fmtMoney(item.line_total))),
      ...item.allocations.map((a) => h("tr", null, h("td", { colspan: 4, class: "cell-sub", style: "padding-top:0;padding-left:28px" }, `${a.quantity} from batch ${a.batch_number}, expires ${fmtDate(a.expiry_date)}`))),
    ]);

    const voidBox = h("div");
    const actionRow = !isVoid && isAdmin() ? h("div", { class: "row", style: "justify-content:flex-end" }, h("button", { class: "btn btn-danger", type: "button", onclick: () => askVoid(voidBox, actionRow) }, "Void invoice")) : null;

    // dom.append skips null/false; Element.append would print the word "null"
    append(clear(content), [
      h("dl", { class: "facts" },
        h("div", null, h("dt", null, "Status"), h("dd", null, isVoid ? chip("Void", "bad") : chip("Completed", "ok"))),
        h("div", null, h("dt", null, "Date"), h("dd", null, fmtDateTime(inv.created_at))),
        h("div", null, h("dt", null, "Branch"), h("dd", null, branchName(inv.branch) === `Branch ${inv.branch}` ? inv.branch_code : branchName(inv.branch))),
        h("div", null, h("dt", null, "Sold by"), h("dd", null, inv.created_by_username)),
        inv.customer_phone ? h("div", null, h("dt", null, "Phone"), h("dd", null, inv.customer_phone)) : null,
      ),
      isVoid ? h("div", { class: "notice notice-bad" }, h("strong", null, `Voided ${fmtDateTime(inv.voided_at)}`), inv.void_reason ? h("div", null, `Reason: ${inv.void_reason}`) : null, h("div", null, "Stock went back to the batches this sale drew from.")) : null,
      h("div", { class: "table-wrap" }, h("table", { class: "data tight" }, h("thead", null, h("tr", null, h("th", { scope: "col" }, "Medicine"), h("th", { scope: "col", class: "num" }, "Qty"), h("th", { scope: "col", class: "num" }, "Price"), h("th", { scope: "col", class: "num" }, "Line total"))), h("tbody", null, lineRows))),
      h("div", { class: "totals", style: "max-width:320px;margin-left:auto;width:100%" },
        h("div", { class: "totals-row" }, h("span", null, "Subtotal"), h("span", { class: "num" }, fmtMoney(inv.subtotal))),
        h("div", { class: "totals-row" }, h("span", null, "Discount"), h("span", { class: "num" }, fmtMoney(inv.discount_amount))),
        h("div", { class: "totals-row" }, h("span", null, "Tax"), h("span", { class: "num" }, fmtMoney(inv.tax_amount))),
        h("div", { class: "grand" }, h("span", { class: "strong" }, "Total"), h("span", { class: "grand-amount" }, fmtMoney(inv.total_amount))),
      ),
      slot,
      voidBox,
      actionRow,
    ]);
  }

  function askVoid(box, actionRow) {
    actionRow.hidden = true; // the confirmation panel replaces the button while it is open
    clear(slot);
    const reason = field({ label: "Reason (optional)", name: "reason", rows: 2, attrs: { maxlength: "255" }, hint: "Shown on the invoice, for example “customer returned the order”." });
    const confirm = h("button", { class: "btn btn-danger", type: "button" }, "Void and restore stock");
    const cancel = h("button", { class: "btn", type: "button", onclick: () => { clear(box); actionRow.hidden = false; actionRow.querySelector("button").focus(); } }, "Keep invoice");
    confirm.addEventListener("click", () =>
      busy(confirm, async () => {
        clear(slot);
        try {
          current = await api.post(`/invoices/${current.id}/void/`, { reason: reason.control.value.trim() });
          toast(`${current.invoice_number} voided. Stock restored.`);
          render();
          onChange?.();
        } catch (err) {
          if (err.code === "invoice_already_void") {
            current = { ...current, status: "VOID" };
            render();
            onChange?.();
          }
          slot.append(errorNotice(err));
        }
      }),
    );
    clear(box).append(h("div", { class: "panel-note stack-sm" }, h("strong", null, "Void this invoice?"), h("p", { class: "muted" }, "Every unit goes back to the batch it came from. This can't be undone."), reason.el, h("div", { class: "row" }, confirm, cancel)));
    reason.control.focus();
  }

  render();
  return sheet;
}
