/* Escalyn appearance: runs synchronously in <head> before first paint so the stored (or system)
 * theme is on <html> with no flash. Preference key is shared with lib/theme.ts. */
(function () {
  try {
    var p = localStorage.getItem("escalyn-theme") || "system";
    if (p !== "light" && p !== "dark" && p !== "system") p = "system";
    var r = p === "system" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : p;
    var d = document.documentElement;
    d.setAttribute("data-theme", r);
    // The embeddable widget stays transparent around its launcher: an iframe whose colour-scheme differs
    // from the host page gets an opaque backdrop from the browser, so it must not declare one.
    if (location.pathname.indexOf("/widget/") !== 0) d.style.colorScheme = r;
  } catch (e) { /* storage blocked: the stylesheet default (light) applies */ }
})();
