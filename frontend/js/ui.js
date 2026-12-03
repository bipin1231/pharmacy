// Shared UI pieces: toasts, dialogs, the shelf-life ruler, form helpers, error messages, pager.
import { ApiError } from "./api.js";
import { EXPIRY_SOON_DAYS } from "./config.js";
import { clear, daysUntil, fmtDate, h, plural } from "./dom.js";

// ---------------------------------------------------------------- toasts
export function toast(message, kind = "ok") {
  const region = document.getElementById("toasts");
  const el = h("div", { class: `toast${kind === "bad" ? " toast-bad" : ""}` }, message);
  region.append(el);
  setTimeout(() => el.remove(), kind === "bad" ? 8000 : 4000);
}

// ---------------------------------------------------------------- dialogs
export function openSheet({ title, description, content, actions = [], wide = false, onClose }) {
  const dialog = h("dialog", { class: `sheet${wide ? " sheet-wide" : ""}`, "aria-labelledby": "sheet-title" });
  const closeBtn = h("button", { class: "btn btn-sm", type: "button", "aria-label": "Close" }, "Close");
  const body = h("div", { class: "sheet-body" }, content);
  const foot = h("div", { class: "sheet-foot" }, actions);
  dialog.append(
    h("div", { class: "sheet-head" }, h("div", null, h("h2", { id: "sheet-title" }, title), description ? h("p", { class: "muted small" }, description) : null), closeBtn),
    body,
  );
  if (actions.length) dialog.append(foot);

  const close = () => dialog.open && dialog.close();
  closeBtn.addEventListener("click", close);
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) close(); // click on the backdrop
  });
  dialog.addEventListener("close", () => {
    dialog.remove();
    onClose?.();
  });
  document.body.append(dialog);
  dialog.showModal();
  return { el: dialog, body, foot, close };
}

export function confirmDialog({ title, message, confirmLabel, danger = false }) {
  return new Promise((resolve) => {
    let answer = false;
    const ok = h("button", { class: `btn ${danger ? "btn-danger" : "btn-primary"}`, type: "button" }, confirmLabel);
    const cancel = h("button", { class: "btn", type: "button" }, "Cancel");
    const sheet = openSheet({ title, content: h("p", null, message), actions: [cancel, ok], onClose: () => resolve(answer) });
    cancel.addEventListener("click", sheet.close);
    ok.addEventListener("click", () => {
      answer = true;
      sheet.close();
    });
  });
}

export async function busy(button, task) {
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  try {
    return await task();
  } finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
  }
}

// ---------------------------------------------------------------- shelf-life ruler
// Four quarter-year segments, filled in proportion to the time left (full = 12 months or more).
export function shelfLife(dateStr) {
  if (!dateStr) return h("span", { class: "ruler-none" }, "No stock");
  const days = daysUntil(dateStr);
  let state = "ok";
  let label;
  if (days < 0) {
    state = "bad";
    label = `Expired ${plural(-days, "day")} ago`;
  } else if (days === 0) {
    state = "soon";
    label = "Expires today";
  } else if (days <= EXPIRY_SOON_DAYS) {
    state = "soon";
    label = `${plural(days, "day")} left`;
  } else {
    label = `${plural(Math.floor(days / 30.4), "month")} left`;
  }
  const fill = days < 0 ? 0 : Math.min(100, (days / 365) * 100);
  return h(
    "span",
    { class: `ruler ruler-${state}`, role: "img", "aria-label": `Expires ${fmtDate(dateStr)}, ${label}`, title: `Expires ${fmtDate(dateStr)}` },
    h("span", { class: "ruler-bar", "aria-hidden": "true" }, h("span", { class: "ruler-fill", style: `--fill:${fill.toFixed(1)}%` })),
    h("span", { class: "ruler-text" }, label),
  );
}

export const chip = (text, kind = "") => h("span", { class: `chip${kind ? ` chip-${kind}` : ""}` }, text);

// ---------------------------------------------------------------- forms
export function field({ label, name, type = "text", value = "", required = false, hint, options, span2 = false, attrs = {}, rows }) {
  const id = `f-${name}-${Math.random().toString(36).slice(2, 7)}`;
  let control;
  if (options) {
    // A select whose value matches no option renders blank, so fall back to the first choice.
    const initial = options.some((o) => o.value === value) ? value : options[0]?.value;
    control = h("select", { class: "select", id, name, required, ...attrs, value: initial }, options.map((o) => h("option", { value: o.value }, o.label)));
  } else if (rows) {
    control = h("textarea", { class: "textarea", id, name, rows, required, ...attrs, value });
  } else {
    control = h("input", { class: "input", id, name, type, required, ...attrs, value });
  }
  const el = h("div", { class: `field${span2 ? " span-2" : ""}` }, h("label", { for: id }, label), control, hint ? h("span", { class: "field-hint" }, hint) : null);
  return { el, control };
}

export function resetErrors(root) {
  root.querySelectorAll(".field-error").forEach((n) => n.remove());
  root.querySelectorAll("[aria-invalid]").forEach((n) => n.removeAttribute("aria-invalid"));
}

/** Show a failed request. Field-level problems attach to their inputs; the rest go in a notice. */
export function showError(root, slot, err, ctx = {}) {
  resetErrors(root);
  clear(slot);
  const extra = [];
  if (err instanceof ApiError && err.code === "validation_error" && err.details && typeof err.details === "object") {
    for (const [name, messages] of Object.entries(err.details)) {
      const list = [messages].flat().map(String);
      const control = root.querySelector(`[name="${name}"]`);
      if (control) {
        control.setAttribute("aria-invalid", "true");
        control.closest(".field")?.append(...list.map((m) => h("span", { class: "field-error" }, m)));
      } else {
        extra.push(...list.map((m) => (name === "non_field_errors" ? m : `${name}: ${m}`)));
      }
    }
    if (!extra.length) {
      slot.append(errorNotice("Check the highlighted fields and try again."));
      root.querySelector('[aria-invalid="true"]')?.focus();
      return;
    }
  }
  slot.append(errorNotice(err, extra, ctx));
}

export function errorNotice(err, extra = [], ctx = {}) {
  const lines = [...extra];
  let message = typeof err === "string" ? err : err.message;
  if (err instanceof ApiError) {
    const d = err.details ?? {};
    if (err.code === "insufficient_stock" && Array.isArray(d.items)) {
      message = "Not enough stock in date for this sale.";
      for (const item of d.items) {
        const name = ctx.nameOf?.(item.medicine) ?? `Medicine ${item.medicine}`;
        lines.push(`${name}: ${item.requested} requested, ${item.available} available.`);
      }
      lines.push("Lower the quantity or receive more stock, then try again.");
    } else if (err.code === "insufficient_stock" && d.available !== undefined) {
      message = `That would take the batch below zero. It holds ${d.available}.`;
    } else if (err.code === "duplicate_batch") {
      message = "This batch number already exists for that branch and medicine. Adjust the existing batch instead.";
    } else if (err.code === "idempotency_conflict") {
      message = "That sale key was already used for a different invoice. Start the sale again.";
    } else if (err.code === "invoice_already_void") {
      message = "This invoice was already voided.";
    } else if (err.code === "protected_reference") {
      message = "This record is used elsewhere and can't be deleted. Deactivate it instead.";
    } else if (err.code === "discount_exceeds_subtotal") {
      message = "The discount is larger than the subtotal.";
    }
  }
  return h("div", { class: "notice notice-bad", role: "alert" }, h("strong", null, message), lines.length ? h("ul", null, lines.map((l) => h("li", null, l))) : null);
}

// ---------------------------------------------------------------- lists
export function emptyState(title, hint) {
  return h("div", { class: "empty" }, h("strong", null, title), hint);
}

export function pager({ page, size, count, onPage }) {
  const from = count === 0 ? 0 : (page - 1) * size + 1;
  const to = Math.min(page * size, count);
  const last = Math.max(1, Math.ceil(count / size));
  return h(
    "div",
    { class: "pager" },
    h("span", null, count ? `Showing ${from} to ${to} of ${count}` : "Nothing to show"),
    h(
      "span",
      { class: "row" },
      h("button", { class: "btn btn-sm", type: "button", disabled: page <= 1, onclick: () => onPage(page - 1) }, "Previous"),
      h("button", { class: "btn btn-sm", type: "button", disabled: page >= last, onclick: () => onPage(page + 1) }, "Next"),
    ),
  );
}

export function loading(text = "Loading") {
  return h("div", { class: "loading", role: "status" }, `${text}...`);
}
