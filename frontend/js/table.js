// Data table builder shared by the list pages.
import { h } from "./dom.js";

/**
 * columns: [{ label, num?, actions?, cell(row) -> Node|string }]
 * onRow: optional. Rows become clickable; keep a real button in the first cell for keyboard users.
 */
export function table({ columns, rows, onRow, caption, compact = false }) {
  const head = h("tr", null, columns.map((c) => h("th", { scope: "col", class: c.num ? "num" : "" }, c.label ?? "")));
  const body = rows.map((row) => {
    const tr = h(
      "tr",
      { class: [onRow ? "is-click" : "", row.status === "VOID" || row.is_active === false ? "is-void" : ""].filter(Boolean).join(" ") },
      columns.map((c) => h("td", { class: [c.num ? "num" : "", c.actions ? "cell-actions" : ""].filter(Boolean).join(" "), "data-label": c.label || null }, c.cell(row))),
    );
    if (onRow) {
      tr.addEventListener("click", (event) => {
        if (!event.target.closest("button, a, input, select, textarea, label")) onRow(row);
      });
    }
    return tr;
  });
  return h(
    "div",
    { class: "table-wrap" },
    h("table", { class: `data${compact ? " tight" : ""}` }, caption ? h("caption", { class: "sr-only" }, caption) : null, h("thead", null, head), h("tbody", null, body)),
  );
}

/** Guards against out-of-order responses: only the latest ticket may render. */
export function latest() {
  let n = 0;
  return () => {
    const mine = ++n;
    return () => mine === n;
  };
}
