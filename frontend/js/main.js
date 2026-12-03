// App shell: sign-in gate, top rail, hash router.
import { api, hasSession } from "./api.js";
import { clear, h } from "./dom.js";
import { loadSession, clearSession, currentBranch, isAdmin, roleLabel, setBranch, state } from "./state.js";
import { loading, errorNotice } from "./ui.js";
import { renderLogin } from "./pages/login.js";

const PAGES = {
  sell: { label: "Sell", load: () => import("./pages/sell.js") },
  invoices: { label: "Invoices", load: () => import("./pages/invoices.js") },
  stock: { label: "Stock", load: () => import("./pages/stock.js") },
  medicines: { label: "Medicines", load: () => import("./pages/medicines.js") },
  people: { label: "People", load: () => import("./pages/people.js"), admin: true },
};

const app = document.getElementById("app");
let main = null;
let cleanup = null;
let navToken = 0;

function pageName() {
  const name = location.hash.replace(/^#\/?/, "").split(/[/?]/)[0] || "sell";
  const page = PAGES[name];
  return page && (!page.admin || isAdmin()) ? name : "sell";
}

function buildShell() {
  const visible = Object.entries(PAGES).filter(([, p]) => !p.admin || isAdmin());
  const tabs = h("nav", { class: "tabs", "aria-label": "Sections" }, visible.map(([key, p]) => h("a", { class: "tab", href: `#/${key}`, dataset: { page: key } }, p.label)));

  let where;
  if (state.branches.length > 1) {
    where = h(
      "label",
      { class: "row small", style: "gap:8px" },
      h("span", null, "Working at"),
      h(
        "select",
        {
          class: "rail-select",
          "aria-label": "Branch you are working at",
          value: String(state.branchId),
          onchange: (e) => {
            setBranch(e.target.value);
            route();
          },
        },
        state.branches.map((b) => h("option", { value: String(b.id) }, `${b.code} ${b.name}`)),
      ),
    );
  } else {
    where = h("span", { class: "small" }, currentBranch()?.name ?? "No branch");
  }

  const who = h(
    "div",
    { class: "who" },
    where,
    h("div", { class: "who-name" }, state.me.first_name || state.me.username, h("span", { class: "who-role" }, roleLabel())),
    h("button", { class: "btn-rail", type: "button", onclick: () => api.logout() }, "Sign out"),
  );

  main = h("main", { class: "page", id: "page", tabindex: "-1" });
  clear(app).append(h("header", { class: "rail" }, h("div", { class: "rail-in" }, h("div", { class: "brand" }, "Dispensary"), tabs, who)), main);
}

async function route() {
  if (!state.me) return;
  if (!main) buildShell();
  const name = pageName();
  document.querySelectorAll(".tab").forEach((tab) => {
    if (tab.dataset.page === name) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  });
  document.title = `${PAGES[name].label} - Dispensary`;

  const token = ++navToken;
  cleanup?.();
  cleanup = null;
  clear(main).append(loading());
  try {
    const mod = await PAGES[name].load();
    if (token !== navToken) return; // user navigated away while the module loaded
    clear(main);
    cleanup = (await mod.mount(main)) ?? null;
  } catch (err) {
    if (token === navToken) clear(main).append(errorNotice(err));
  }
}

const onLoginScreen = () => Boolean(app.querySelector(".login"));

function showLogin(notice) {
  main = null;
  cleanup?.();
  cleanup = null;
  clearSession();
  renderLogin(app, {
    notice,
    onSuccess: async (user) => {
      await loadSession(user);
      main = null;
      if (!location.hash) location.hash = "#/sell";
      route();
    },
  });
}

window.addEventListener("hashchange", route);
// Branches changed (added, renamed, deactivated): reload who-can-work-where and rebuild the rail.
window.addEventListener("branches-changed", async () => {
  if (!state.me) return;
  try {
    await loadSession();
    main = null;
    route();
  } catch {
    if (!onLoginScreen()) showLogin(); // an expired session has already sent us there, with its explanation
  }
});
window.addEventListener("session-ended", (event) => {
  const expired = event.detail?.reason === "expired";
  showLogin(expired ? "Your session ended. Sign in again to continue." : null);
});

(async function start() {
  if (!hasSession()) return showLogin();
  clear(app).append(loading("Opening"));
  try {
    await loadSession();
    route();
  } catch {
    if (!onLoginScreen()) showLogin();
  }
})();
