// Starts ONLYOFFICE Docs for one document. Served by nginx on the editor's own address (https://<nas>:5002,
// see backend office.py); the signed editor configuration comes from File Station in the URL fragment, which
// the browser never sends to a server.
(function () {
  var msg = document.getElementById("msg");
  var config;
  try { config = JSON.parse(decodeURIComponent(location.hash.slice(1))); } catch (e) { config = null; }
  if (!config || !config.document) { msg.textContent = "Open documents from File Station."; return; }
  history.replaceState(null, "", location.pathname);          // (keep the configuration out of the history)
  document.title = config.document.title || "Document";
  var s = document.createElement("script");
  s.src = "/web-apps/apps/api/documents/api.js";
  s.onload = function () {
    config.width = "100%"; config.height = "100%";
    config.events = { onRequestClose: function () { window.close(); } };
    try { new DocsAPI.DocEditor("editor", config); }
    catch (e) { msg.textContent = "The editor could not start: " + e.message; }
  };
  s.onerror = function () { msg.textContent = "The editor isn't reachable - it may still be starting. Try again in a minute."; };
  document.head.appendChild(s);
})();
