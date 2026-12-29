"use strict";
// Every device gets the dark look unless its reader picks another under You.
// Loaded before the page is drawn, so the wrong colours never flash past.
(() => {
  const KEY = "theme"; // "dark", "light" or "device"
  const night = matchMedia("(prefers-color-scheme: dark)");
  const chosen = () => localStorage.getItem(KEY) ?? "dark";

  function apply() {
    const theme = chosen() === "device" ? (night.matches ? "dark" : "light") : chosen();
    document.documentElement.dataset.theme = theme;
    // Colours the phone's status bar.
    document.querySelector("meta[name=theme-color]").content = theme === "dark" ? "#121a18" : "#eff3f1";
    dispatchEvent(new Event("themechange"));
  }
  apply();
  night.addEventListener("change", apply);
  addEventListener("pageshow", (event) => { if (event.persisted) apply(); });

  document.addEventListener("DOMContentLoaded", () => {
    for (const choice of document.querySelectorAll("[name=theme]")) {
      choice.closest("section").hidden = false;
      choice.checked = choice.value === chosen();
      choice.addEventListener("change", () => { localStorage.setItem(KEY, choice.value); apply(); });
    }
  });
})();
