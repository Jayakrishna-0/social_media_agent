/* Sets light/dark before the page paints (no flash). The choice is kept in localStorage, shared with the classic UI. */
(function () {
  var saved = null;
  try { saved = localStorage.getItem("sps-theme"); } catch (e) { /* stay light */ }
  document.documentElement.setAttribute("data-theme", saved === "dark" ? "dark" : "light");
})();
