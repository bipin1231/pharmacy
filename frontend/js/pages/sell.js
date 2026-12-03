// Sell: find medicines on the left, build the invoice on the "label" on the right.
import { api, call } from "../api.js";
import { clear, fmtCents, fmtDate, fmtMoney, h, toCents, uuid } from "../dom.js";
import { currentBranch } from "../state.js";
import { busy, emptyState, errorNotice, loading, shelfLife, toast } from "../ui.js";

const RESULT_LIMIT = 40;
const plain = (cents) => (cents / 100).toFixed(2);

export async function mount(root) {
  const branch = currentBranch();
  if (!branch) {
    root.append(emptyState("No branch yet", "Ask an admin to add you to a branch before you sell."));
    return;
  }
  root.append(loading(`Loading stock for ${branch.name}`));

  let medicines = [];
  let stock = new Map(); // medicine id -> { qty, soonest } for in-date batches at this branch
  async function loadStock() {
    const [meds, batches] = await Promise.all([
      api.listAll("/medicines/", { is_active: true }),
      api.listAll("/inventory/batches/", { branch: branch.id, in_stock: true, expired: false }),
    ]);
    medicines = meds;
    stock = new Map();
    for (const b of batches) {
      const s = stock.get(b.medicine) ?? { qty: 0, soonest: null };
      s.qty += b.quantity;
      if (!s.soonest || b.expiry_date < s.soonest) s.soonest = b.expiry_date;
      stock.set(b.medicine, s);
    }
  }
  await loadStock();
  clear(root);

  const byId = () => new Map(medicines.map((m) => [m.id, m]));
  const cart = new Map(); // medicine id -> quantity
  let saleKey = null; // { sig, key }: same body keeps the same Idempotency-Key, so a retry can't double-sell

  // ------------------------------------------------------------ finder
  const search = h("input", { class: "input input-lg", id: "find", type: "search", autocomplete: "off", placeholder: "Name, generic name or SKU", "aria-describedby": "find-hint" });
  const results = h("div", { "aria-live": "polite" });
  let firstMatch = null;

  function renderResults() {
    const q = search.value.trim().toLowerCase();
    const match = medicines
      .filter((m) => !q || [m.name, m.generic_name, m.sku].some((t) => (t ?? "").toLowerCase().includes(q)))
      .sort((a, b) => Number(Boolean(stock.get(b.id))) - Number(Boolean(stock.get(a.id))) || a.name.localeCompare(b.name));
    firstMatch = q ? (match.find((m) => stock.get(m.id)) ?? null) : null;
    clear(results);
    if (!match.length) {
      results.append(h("div", { style: "margin-top:14px" }, emptyState(q ? `Nothing matches "${search.value.trim()}"` : "No medicines yet", q ? "Check the spelling or search by SKU." : "An admin can add medicines under Medicines.")));
      return;
    }
    const head = h("div", { class: "finder-row finder-head" }, h("span", null, "Medicine"), h("span", { class: "fr-sku" }, "SKU"), h("span", { class: "fr-ruler" }, "Shelf life"), h("span", { class: "num" }, "In stock"), h("span", { class: "num" }, "Price"), h("span"));
    const rows = match.slice(0, RESULT_LIMIT).map((m) => {
      const s = stock.get(m.id);
      const inCart = cart.get(m.id) ?? 0;
      const maxed = s && inCart >= s.qty;
      return h(
        "div",
        { class: `finder-row${s ? "" : " is-out"}${m === firstMatch ? " is-first" : ""}` },
        h("span", null, h("div", { class: "cell-main" }, m.name), m.generic_name ? h("div", { class: "cell-sub" }, m.generic_name) : null),
        h("span", { class: "fr-sku small" }, m.sku),
        h("span", { class: "fr-ruler" }, s ? shelfLife(s.soonest) : h("span", { class: "ruler-none small" }, "No stock in date")),
        h("span", { class: "num" }, s ? s.qty : "0"),
        h("span", { class: "num" }, fmtMoney(m.price)),
        h("button", { class: "btn btn-sm", type: "button", disabled: !s || maxed, title: maxed ? "Every available unit is already on the invoice" : null, "aria-label": `Add ${m.name} to the invoice`, onclick: () => add(m.id) }, "Add"),
      );
    });
    results.append(h("div", { class: "finder-list" }, head, rows));
    if (match.length > RESULT_LIMIT) results.append(h("p", { class: "muted small", style: "margin-top:8px" }, `Showing the first ${RESULT_LIMIT} of ${match.length}. Keep typing to narrow it down.`));
  }

  search.addEventListener("input", renderResults);
  search.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && firstMatch) {
      event.preventDefault();
      add(firstMatch.id);
      search.value = "";
      renderResults();
    }
  });

  // ------------------------------------------------------------ the label
  const nameIn = h("input", { class: "input", id: "cust", placeholder: "Walk-in customer", autocomplete: "off", maxlength: "200" });
  const phoneIn = h("input", { class: "input", id: "phone", type: "tel", autocomplete: "off", maxlength: "30" });
  const discountIn = h("input", { class: "input", id: "disc", inputmode: "decimal", value: "0", autocomplete: "off", "aria-label": "Discount amount" });
  const taxIn = h("input", { class: "input", id: "tax", inputmode: "decimal", value: "0", autocomplete: "off", "aria-label": "Tax amount" });
  const linesBox = h("div", { class: "lines" });
  const subtotalEl = h("span", { class: "num" }, "0.00");
  const totalEl = h("span", { class: "grand-amount" }, "0.00");
  const amountError = h("p", { class: "field-error", role: "alert" });
  const slot = h("div", { "aria-live": "polite" });
  const submit = h("button", { class: "btn btn-primary btn-block", type: "button" }, "Complete sale");
  const label = h("aside", { class: "label", "aria-label": "Invoice" });

  const figures = () => {
    const subtotal = [...cart].reduce((sum, [id, qty]) => sum + toCents(byId().get(id).price) * qty, 0);
    const discount = toCents(discountIn.value);
    const tax = toCents(taxIn.value);
    return { subtotal, discount, tax, total: subtotal - discount + tax };
  };

  function add(id, by = 1) {
    const max = stock.get(id)?.qty ?? 0;
    const next = Math.max(0, Math.min(max, (cart.get(id) ?? 0) + by));
    if (next === 0) cart.delete(id);
    else cart.set(id, next);
    update();
  }

  function setQty(id, value) {
    const max = stock.get(id)?.qty ?? 0;
    const n = Math.floor(Number(value));
    if (!Number.isFinite(n) || n <= 0) cart.delete(id);
    else cart.set(id, Math.min(max, n));
    update();
  }

  function update() {
    const meds = byId();
    clear(linesBox);
    if (!cart.size) linesBox.append(h("p", { class: "muted", style: "padding:6px 0 4px" }, "Nothing on this invoice yet. Add a medicine from the list."));
    for (const [id, qty] of cart) {
      const m = meds.get(id);
      const max = stock.get(id)?.qty ?? 0;
      const input = h("input", { type: "text", inputmode: "numeric", value: String(qty), "aria-label": `Quantity of ${m.name}`, onchange: (e) => setQty(id, e.target.value) });
      linesBox.append(
        h(
          "div",
          { class: "line" },
          h("span", { class: "line-name" }, m.name),
          h("span", { class: "line-total num" }, fmtCents(toCents(m.price) * qty)),
          h(
            "div",
            { class: "line-ctl" },
            h("span", { class: "qty" }, h("button", { type: "button", "aria-label": `One fewer ${m.name}`, onclick: () => add(id, -1) }, "−"), input, h("button", { type: "button", "aria-label": `One more ${m.name}`, disabled: qty >= max, onclick: () => add(id, 1) }, "+")),
            h("span", null, `${fmtMoney(m.price)} each, ${max} in date`),
            h("button", { class: "btn btn-quiet btn-sm", type: "button", onclick: () => setQty(id, 0) }, "Remove"),
          ),
        ),
      );
    }

    const f = figures();
    let problem = "";
    if (Number.isNaN(f.discount) || Number.isNaN(f.tax)) problem = "Enter amounts like 5 or 5.50.";
    else if (f.discount > f.subtotal) problem = "The discount is more than the subtotal.";
    amountError.textContent = problem;
    subtotalEl.textContent = fmtCents(f.subtotal);
    totalEl.textContent = problem ? "-" : fmtCents(f.total);
    submit.disabled = !cart.size || Boolean(problem);
    renderResults();
  }
  discountIn.addEventListener("input", update);
  taxIn.addEventListener("input", update);

  function buildPayload() {
    const f = figures();
    return {
      branch: branch.id,
      customer_name: nameIn.value.trim() || "Walk-in customer",
      customer_phone: phoneIn.value.trim(),
      discount_amount: plain(f.discount),
      tax_amount: plain(f.tax),
      items: [...cart].map(([medicine, quantity]) => ({ medicine, quantity })),
    };
  }

  submit.addEventListener("click", () =>
    busy(submit, async () => {
      clear(slot);
      const payload = buildPayload();
      const sig = JSON.stringify(payload);
      if (saleKey?.sig !== sig) saleKey = { sig, key: uuid() };
      try {
        const res = await call("POST", "/invoices/", { body: payload, headers: { "Idempotency-Key": saleKey.key } });
        const replayed = res.headers.get("Idempotent-Replayed") === "true";
        saleKey = null;
        await loadStock().catch(() => {});
        showIssued(res.data, replayed);
      } catch (err) {
        const names = byId();
        slot.append(errorNotice(err.code === "network" ? "The connection dropped before we heard back. Press Complete sale again. The sale is only recorded once." : err, [], { nameOf: (id) => names.get(id)?.name }));
        if (err.code === "insufficient_stock") {
          await loadStock().catch(() => {});
          update();
        }
      }
    }),
  );

  function renderDraft() {
    label.replaceChildren(
      h("div", { class: "label-band" }, h("span", { class: "label-code" }, branch.code), h("span", { class: "small" }, "New invoice")),
      h(
        "div",
        { class: "label-body" },
        h("div", { class: "field" }, h("label", { for: "cust" }, "Customer"), nameIn, h("span", { class: "field-hint" }, "Left blank, this is recorded as Walk-in customer.")),
        h("div", { class: "field" }, h("label", { for: "phone" }, "Phone (optional)"), phoneIn),
        h("hr", { class: "perf" }),
        linesBox,
        h("hr", { class: "perf" }),
        h(
          "div",
          { class: "totals" },
          h("div", { class: "totals-row" }, h("span", null, "Subtotal"), subtotalEl),
          h("div", { class: "totals-row" }, h("label", { for: "disc" }, "Discount"), discountIn),
          h("div", { class: "totals-row" }, h("label", { for: "tax" }, "Tax"), taxIn),
          amountError,
          h("div", { class: "grand" }, h("span", { class: "strong" }, "Total"), totalEl),
        ),
        slot,
        submit,
      ),
    );
  }

  function showIssued(invoice, replayed) {
    cart.clear();
    const lines = invoice.items.map((item) => [
      h("div", { class: "slip-row" }, h("span", null, `${item.quantity} × ${item.medicine_name}`), h("span", { class: "num" }, fmtMoney(item.line_total))),
      ...item.allocations.map((a) => h("div", { class: "alloc" }, `${a.quantity} from batch ${a.batch_number}, expires ${fmtDate(a.expiry_date)}`)),
    ]);
    const next = h("button", { class: "btn btn-primary", type: "button", onclick: reset }, "Start next sale");
    const view = h("button", { class: "btn", type: "button", onclick: async () => (await import("./invoices.js")).openInvoice(invoice) }, "View invoice");
    label.replaceChildren(
      h("div", { class: "label-band" }, h("span", { class: "label-code" }, branch.code), h("span", { class: "small" }, replayed ? "Already recorded" : "Issued")),
      h(
        "div",
        { class: "label-body is-issued" },
        h("div", { class: "slip" }, h("span", { class: "slip-no" }, invoice.invoice_number), h("span", { class: "muted" }, invoice.customer_name)),
        h("hr", { class: "perf" }),
        h("div", { class: "slip" }, lines),
        h("hr", { class: "perf" }),
        h("div", { class: "totals" }, h("div", { class: "totals-row" }, h("span", null, "Subtotal"), h("span", { class: "num" }, fmtMoney(invoice.subtotal))), h("div", { class: "totals-row" }, h("span", null, "Discount"), h("span", { class: "num" }, fmtMoney(invoice.discount_amount))), h("div", { class: "totals-row" }, h("span", null, "Tax"), h("span", { class: "num" }, fmtMoney(invoice.tax_amount))), h("div", { class: "grand" }, h("span", { class: "strong" }, "Total"), h("span", { class: "grand-amount" }, fmtMoney(invoice.total_amount)))),
        replayed ? h("div", { class: "notice" }, "This sale was already recorded, so nothing was deducted again.") : null,
        h("div", { class: "row" }, next, view),
      ),
    );
    next.focus();
    toast(replayed ? `${invoice.invoice_number} was already recorded.` : `Sale ${invoice.invoice_number} recorded.`);
    renderResults();
  }

  function reset() {
    nameIn.value = "";
    phoneIn.value = "";
    discountIn.value = "0";
    taxIn.value = "0";
    clear(slot);
    renderDraft();
    update();
    search.focus();
  }

  root.append(
    h("div", { class: "page-head" }, h("div", null, h("h1", null, "Sell"), h("p", null, `Selling from ${branch.name}. Stock shown is in date at this branch, and the oldest batch is used first.`))),
    h("div", { class: "sell" }, h("section", { "aria-label": "Medicines" }, h("div", { class: "field" }, h("label", { for: "find" }, "Find a medicine"), search, h("span", { class: "field-hint", id: "find-hint" }, "Press Enter to add the top match.")), results), label),
  );
  renderDraft();
  update();
  search.focus();
}
