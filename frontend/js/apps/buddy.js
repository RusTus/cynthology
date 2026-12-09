// Buddy backup (Backup app): swap offsite backups with a friend's Cairnstone NAS over Tailscale (backend buddy.py).
async function buddyView(pane, back) {
  const when = (s) => (s ? new Date(s * 1000).toLocaleString() : t("never"));
  const ago = (s) => {
    if (!s) return t("never");
    const d = (Date.now() / 1000 - s) / 86400;
    return d < 1 ? t("today") : d < 2 ? t("yesterday") : `${Math.floor(d)} ${t("days ago")}`;
  };
  const [d, pools, shares] = await Promise.all([API.get("/api/buddy"), API.get("/api/storage/pools").catch(() => []), API.get("/api/shares").catch(() => [])]);
  const redraw = () => buddyView(pane, back);

  const how = h("div", { class: "note bd-how" },
    h("b", {}, t("How it works")),
    h("ol", {},
      h("li", {}, t("Both of you run Cairnstone NAS with Tailscale on (Control Panel > External Access). In the Tailscale admin console, share your NAS with your buddy and they share theirs with you.")),
      h("li", {}, t("Invite your buddy: choose how much space you give them and send them the code - privately, it contains their password.")),
      h("li", {}, t("They paste it under Accept an invite and pick their folders. Then they invite you back.")),
      h("li", {}, t("Each backup is encrypted before it leaves: the buddy stores it but can't read it, and can never delete or change it either."))));

  // ---- the space you give ----
  let give;
  if (!d.vault.enabled) {
    let pool = pools[0]?.id ?? null;
    give = h("div", { class: "card" }, h("b", {}, t("Space you give")),
      h("p", { class: "muted" }, t("Your buddy's backups are kept in the Backup Vault - its own space on a volume, not a shared folder.")),
      pools.length ? h("div", { class: "bd-row" },
        h("select", { onchange: (e) => (pool = +e.target.value) }, pools.map((p) => h("option", { value: p.id }, `${p.label || p.mount} - ${fmtBytes(p.total - p.used)} ${t("free")}`))),
        h("button", { class: "btn primary", onclick: async () => {
          await act(() => API.put("/api/vault", { enabled: true, port: d.vault.port || 6281, pool_id: pool, append_only: true }), "Backup Vault on");
          redraw();
        } }, t("Turn on the Backup Vault"))) : h("div", { class: "note warn" }, t("Create a storage pool first (Storage Manager).")));
  } else if (!d.vault.own_cert) {
    give = h("div", { class: "card" }, h("b", {}, t("Space you give")),
      h("p", {}, t("The Backup Vault still uses this NAS's web certificate, which doesn't cover its Tailscale address. Give the vault its own certificate first.")),
      h("p", { class: "muted" }, t("NAS boxes already backing up to this vault will ask once to trust the new certificate (Edit the task > Trust the new certificate).")),
      h("div", {}, h("button", { class: "btn primary", onclick: async () => { await act(() => API.post("/api/vault/own-cert"), "Done"); redraw(); } }, t("Give the vault its own certificate"))));
  } else {
    give = h("div", { class: "card" },
      h("div", { class: "bd-row bd-split" }, h("b", {}, t("Space you give")),
        h("button", { class: "btn primary", onclick: invite }, "+ " + t("Invite a buddy"))),
      d.offers.length ? h("table", {},
        h("tr", {}, h("th", {}, "Buddy"), h("th", {}, "Uses"), h("th", {}, "Last backup"), h("th", {})),
        d.offers.map((o) => {
          const pct = Math.min(100, (100 * o.used) / (o.quota || 1));
          return h("tr", {},
            h("td", {}, h("b", { translate: "no" }, o.name), o.paused ? [" ", h("span", { class: "pill warn" }, t("paused"))] : null,
              !o.exists ? [" ", h("span", { class: "pill bad" }, t("account missing"))] : null),
            h("td", { class: "bd-use" }, h("div", { class: "bar" + (o.used > o.quota ? " over" : "") }, h("div", { style: `width:${pct}%` })),
              h("span", { class: "muted" }, `${fmtBytes(o.used)} / ${fmtBytes(o.quota)}`)),
            h("td", { title: when(o.last_backup) }, ago(o.last_backup)),
            h("td", { class: "bd-row bd-end" },
              h("button", { class: "btn small", onclick: async () => { await act(() => API.put(`/api/buddy/offers/${o.name}`, { paused: !o.paused }), o.paused ? "Resumed" : "Paused"); redraw(); } },
                o.paused ? t("Resume") : t("Pause")),
              h("button", { class: "btn small", onclick: () => space(o) }, t("Space")),
              h("button", { class: "btn small", onclick: () => invite(null, o) }, t("New code")),
              h("button", { class: "btn small danger", onclick: () => remove(o) }, t("Remove"))));
        }))
        : h("p", { class: "muted" }, t("Nobody yet. Invite a buddy to give them space for their backups.")));
  }

  function space(o) {
    const inp = h("input", { type: "number", min: 1, max: 1000000, value: Math.round(o.quota / 1e9), style: "width:120px" });
    const close = modal(t("Space for") + " " + o.name, h("div", { class: "form" },
      h("label", { style: "display:grid;gap:4px" }, t("Space you promise them (GB)"), inp),
      h("div", { class: "muted", style: "font-size:12px" }, t("A buddy who goes 25 % over it is paused until you give them more space and resume them."))),
      [[t("Save"), async () => { await act(() => API.put(`/api/buddy/offers/${o.name}`, { paused: o.paused, quota_gb: +inp.value }), t("Saved")); close(); redraw(); }, "primary"],
       [t("Cancel"), null]]);
  }

  // ---- your backups at buddies ----
  const mine = h("div", { class: "card" },
    h("div", { class: "bd-row bd-split" }, h("b", {}, t("Your backups at buddies")),
      h("button", { class: "btn primary", onclick: accept }, t("Accept an invite"))),
    d.mine.length ? h("table", {},
      h("tr", {}, h("th", {}, "Buddy"), h("th", {}, "Last backup"), h("th", {}, "Fire drill"), h("th", {})),
      d.mine.map((m) => h("tr", {},
        h("td", {}, h("b", { translate: "no" }, m.buddy), h("div", { class: "muted mono", style: "font-size:11px" }, m.host)),
        h("td", {}, h("span", { class: "pill " + ({ success: "ok", failed: "bad", warning: "warn", running: "warn" }[m.state] || "") },
          { success: t("Succeeded"), failed: t("Failed"), warning: t("Finished with warnings"), running: t("Running"), never: t("Never run") }[m.state] || m.state || t("Never run")),
          " ", h("span", { class: "muted" }, m.finished ? ago(m.finished) : "")),
        h("td", {}, m.drill ? h("span", { class: "pill " + ({ ok: "ok", warning: "warn", failed: "bad" }[m.drill] || "") }, { ok: t("passed"), warning: t("warning"), failed: t("FAILED") }[m.drill] || m.drill) : h("span", { class: "muted" }, "-")),
        h("td", { class: "bd-row bd-end" },
          h("button", { class: "btn small", onclick: () => downloadKit(m.task) }, "🔑 " + t("Recovery kit"))))))
      : h("p", { class: "muted" }, t("None yet. When a buddy sends you an invite code, accept it here.")));

  pane.replaceChildren(
    h("div", { class: "bd-row bd-split" }, h("h2", {}, "🤝 " + t("Buddy backup")), h("button", { class: "btn", onclick: back }, "← " + t("Backup tasks"))),
    how,
    h("div", { class: "cards bd-cards" }, give, mine),
    d.addresses.length ? h("div", { class: "muted", style: "font-size:12px;margin-top:8px" }, t("Buddies can reach this NAS at:"), " ",
      h("span", { class: "mono", translate: "no" }, d.addresses.join(" · "))) : null);

  async function invite(_e, existing) {
    const name = h("input", { placeholder: "alex", value: existing?.name || "", disabled: !!existing });
    const gb = h("input", { type: "number", min: 1, value: existing ? Math.round(existing.quota / 1e9) : 1000, style: "width:120px" });
    const close = modal(existing ? t("New invite code") : t("Invite a buddy"), h("div", { class: "form" },
      h("label", {}, t("Your buddy's name"), name),
      h("label", {}, t("Space you give them (GB)"), gb),
      existing ? h("p", { class: "muted" }, t("A new code makes a new password: the old code stops working, and your buddy has to accept the new one.")) : null), [
      ["Cancel", null, ""],
      [existing ? "Make a new code" : "Make the invite", async () => {
        const r = await act(() => API.post("/api/buddy/invite", { name: (existing?.name || name.value).trim().toLowerCase(), quota_gb: +gb.value }));
        close();
        modal(t("Send this to your buddy"), h("div", { class: "form" },
          h("p", {}, t("Send the code privately (e.g. Signal or in person) - it contains their password. They paste it in Backup > Buddy backup > Accept an invite.")),
          copyField(r.code),
          r.tailscale ? h("p", { class: "muted" }, t("Don't forget to share this NAS with your buddy in the Tailscale admin console (Machines > ⋯ > Share)."))
            : h("div", { class: "note warn" }, t("Tailscale isn't on: your buddy can only reach this NAS on your network or if you open the vault port on your router. Turn on Tailscale in Control Panel > External Access."))));
        redraw();
      }, "primary"]]);
  }

  function remove(o) {
    const keep = h("input", { type: "checkbox", checked: true });
    const close = modal(t("Remove buddy") + " " + o.name, h("div", { class: "form" },
      h("p", {}, t("Their account is removed: they can't back up here any more.")),
      h("label", { class: "check" }, keep, t("Keep the backups they already made (you can delete them later)"))), [
      ["Cancel", null, ""],
      ["Remove", async () => { await act(() => API.del(`/api/buddy/offers/${o.name}?delete_data=${!keep.checked}`), "Removed"); close(); redraw(); }, "danger"]]);
  }

  function accept() {
    const code = h("textarea", { rows: 4, placeholder: "CYNBUDDY1-…", class: "mono", style: "font-size:12px" });
    const pick = new Set();
    const list = h("div", { class: "bd-shares" }, shares.filter((s) => !s.usb).map((s) => h("label", { class: "check" },
      h("input", { type: "checkbox", onchange: (e) => (e.target.checked ? pick.add(s.name) : pick.delete(s.name)) }), h("span", { translate: "no" }, s.name))));
    const time = h("input", { type: "time", value: "03:00" });
    const close = modal(t("Accept an invite"), h("div", { class: "form" },
      h("label", {}, t("Invite code from your buddy"), code),
      h("div", {}, h("div", { style: "margin-bottom:4px" }, t("Shared folders to back up to your buddy")), list),
      h("label", {}, t("Every night at"), time),
      h("p", { class: "muted" }, t("An encryption password is made up for you - you'll get it, with everything else you need to restore, in a recovery kit."))), [
      ["Cancel", null, ""],
      ["Accept", async () => {
        const r = await act(() => API.post("/api/buddy/accept", { code: code.value, sources: [...pick], time: time.value }), "Buddy backup set up");
        close();
        modal(t("Keep your recovery kit safe"), h("div", { class: "form" },
          h("p", {}, t("Your backups to your buddy are encrypted with this password. Without it nobody - not your buddy, not you - can read them. If this NAS is ever lost, the recovery kit is what gets your files back.")),
          copyField(r.password),
          h("button", { class: "btn primary", onclick: () => downloadKit(r.task) }, "🔑 " + t("Download the recovery kit")),
          h("p", { class: "muted" }, t("Print it or put it in a password manager - not only on this NAS."))));
        redraw();
      }, "primary"]]);
  }

  async function downloadKit(tid) {
    const res = await fetch(`/api/buddy/kit/${tid}`, { headers: { Authorization: `Bearer ${API.token}` } });
    if (!res.ok) { toast(t("Error") + ": " + res.status); return; }
    const name = (res.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/)?.[1] || "recovery-kit.txt";
    const a = h("a", { href: URL.createObjectURL(await res.blob()), download: name });
    document.body.append(a); a.click(); a.remove();
  }
}
