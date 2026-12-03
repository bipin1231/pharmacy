import { api } from "../api.js";
import { SHOW_DEMO_HINT } from "../config.js";
import { addDaysUTC, clear, h, todayUTC } from "../dom.js";
import { busy, errorNotice, shelfLife } from "../ui.js";

export function renderLogin(root, { notice, onSuccess }) {
  const slot = h("div", { "aria-live": "polite" });
  if (notice) slot.append(h("div", { class: "notice" }, notice));

  const username = h("input", { class: "input", id: "u", name: "username", autocomplete: "username", required: true, autocapitalize: "none", spellcheck: "false" });
  const password = h("input", { class: "input", id: "p", name: "password", type: "password", autocomplete: "current-password", required: true });
  const submit = h("button", { class: "btn btn-primary btn-block", type: "submit" }, "Sign in");

  const form = h(
    "form",
    {
      class: "login-form",
      onsubmit: async (event) => {
        event.preventDefault();
        clear(slot);
        try {
          const user = await busy(submit, () => api.login(username.value.trim(), password.value));
          await onSuccess(user);
        } catch (err) {
          slot.append(errorNotice(err.status === 401 ? "That username and password don't match an active account." : err));
          password.select();
        }
      },
    },
    h("div", null, h("h1", null, "Sign in"), h("p", { class: "muted", style: "margin-top:6px" }, "Use the account your branch admin gave you.")),
    slot,
    h("div", { class: "field" }, h("label", { for: "u" }, "Username"), username),
    h("div", { class: "field" }, h("label", { for: "p" }, "Password"), password),
    submit,
    SHOW_DEMO_HINT ? h("p", { class: "demo" }, "Seeded demo accounts: superadmin, admin_ktm, admin_pkr, staff_ktm and staff_pkr. They all use the password ", h("span", { class: "nowrap" }, "Demo-pass-123"), ".") : null,
  );

  // The legend teaches the one visual the app uses everywhere: shelf life.
  const today = todayUTC();
  const legend = h(
    "div",
    { class: "stack-sm" },
    h("p", { style: "font-size:var(--t-sm)" }, "Shelf life reads the same on every screen:"),
    shelfLife(addDaysUTC(today, 210)),
    shelfLife(addDaysUTC(today, 12)),
    shelfLife(addDaysUTC(today, -3)),
  );

  clear(root).append(
    h(
      "div",
      { class: "login" },
      h("section", { class: "login-aside" }, h("div", { class: "stack" }, h("div", { class: "login-mark" }, "Dispensary"), h("p", null, "Sell, receive stock and check expiry for your branch.")), legend),
      h("section", { class: "login-main" }, form),
    ),
  );
  username.focus();
}
