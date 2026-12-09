// noVNC (Debian's package, served by the NAS at /novnc/); the VM's screen comes through the NAS's web
// server (vmm.py), with a single-use ticket from the address (#ticket).
import RFB from "/novnc/core/rfb.js";
const status = document.getElementById("status");
const ticket = location.hash.slice(1);
history.replaceState(null, "", location.pathname);          // (the ticket is single-use anyway)
const proto = location.protocol === "https:" ? "wss" : "ws";
const rfb = new RFB(document.getElementById("screen"), `${proto}://${location.host}/api/vms/console?ticket=${encodeURIComponent(ticket)}`,
                    { wsProtocols: ["binary"] });
rfb.scaleViewport = true;
rfb.focusOnClick = true;
rfb.addEventListener("connect", () => { status.textContent = "Connected"; rfb.focus(); });
rfb.addEventListener("disconnect", (e) => {
  status.textContent = e.detail.clean ? "Disconnected - close this window and open the console again" : "Connection lost - open the console again from Virtual Machine Manager";
});
rfb.addEventListener("desktopname", (e) => (document.title = `${e.detail.name} - Cairnstone NAS`));
document.getElementById("cad").onclick = () => rfb.sendCtrlAltDel();
document.getElementById("fit").onclick = () => { rfb.scaleViewport = !rfb.scaleViewport; };
document.getElementById("full").onclick = () => document.documentElement.requestFullscreen?.();
