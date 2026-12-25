// Light and dark theme. Loaded without "defer", so that the page is never shown in the wrong colours first.
//
// Until the visitor presses the button, the theme follows the device. A choice equal to the theme of the device
// is not stored: the site keeps following the device.
"use strict";

(() => {
  const device = matchMedia("(prefers-color-scheme: dark)");
  const deviceTheme = () => (device.matches ? "dark" : "light");

  function stored() {
    try {
      const theme = localStorage.getItem("theme");
      return ["light", "dark"].includes(theme) ? theme : null;
    } catch { // the storage may be turned off in the browser
      return null;
    }
  }

  function apply(theme) {
    document.documentElement.dataset.bsTheme = theme;
    document.getElementById("theme-switch")?.setAttribute("aria-pressed", String(theme === "dark"));
  }

  const refresh = () => apply(stored() ?? deviceTheme());

  refresh();
  device.addEventListener("change", refresh);
  window.addEventListener("storage", refresh); // changed in another tab
  window.addEventListener("pageshow", refresh); // a page remembered by the Back button
  document.addEventListener("DOMContentLoaded", () => {
    refresh();
    document.getElementById("theme-switch").addEventListener("click", () => {
      const theme = document.documentElement.dataset.bsTheme === "dark" ? "light" : "dark";
      try {
        if (theme === deviceTheme()) localStorage.removeItem("theme");
        else localStorage.setItem("theme", theme);
      } catch { /* the choice will last until the next page */ }
      apply(theme);
    });
  });
})();
