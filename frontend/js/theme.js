// Theme: dark by default; "auto" follows the computer. Chosen in Personal settings (per browser).
(function () {
  let t = "dark";
  try { t = localStorage.getItem("cyn-theme") || "dark"; } catch (e) {}
  if (t === "auto") t = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  document.documentElement.dataset.theme = t;
})();
