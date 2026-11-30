// Photos (backend: photos.py - an index of the photos and videos in your home's Photos folder and chosen shared folders).
const PH = {
  cache: new Map(), queue: [], busy: 0,
  thumb(id, size = 256) {
    const key = size + "|" + id;
    if (PH.cache.has(key)) return PH.cache.get(key);
    const p = new Promise((resolve) => {
      PH.queue.push(async () => {
        try {
          const r = await fetch(`/api/photos/thumb/${id}?size=${size}`, { headers: { Authorization: `Bearer ${API.token}` } });
          resolve(r.ok ? URL.createObjectURL(await r.blob()) : null);
        } catch { resolve(null); }
      });
      PH.pump();
    });
    PH.cache.set(key, p);
    return p;
  },
  pump() {
    while (PH.busy < 6 && PH.queue.length) {
      const job = PH.queue.pop();               // (newest first: what's on screen now)
      PH.busy++;
      job().finally(() => { PH.busy--; PH.pump(); });
    }
  },
  observer: "IntersectionObserver" in window ? new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      PH.observer.unobserve(e.target);
      PH.thumb(e.target.dataset.id).then((u) => { if (u) e.target.style.backgroundImage = `url("${u}")`; });
    }
  }, { rootMargin: "400px" }) : null,
  dayLabel(taken) {
    const d = new Date(taken.slice(0, 10) + "T12:00:00");
    return d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "long", year: "numeric" });
  },
  monthLabel: (taken) => new Date(taken.slice(0, 7) + "-15T12:00:00").toLocaleDateString(undefined, { month: "long", year: "numeric" }),
  dur: (s) => (s ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}` : ""),
  face(id) {
    const key = "face|" + id;
    if (!PH.cache.has(key)) PH.cache.set(key, fetch(`/api/photos/face/${id}`, { headers: { Authorization: `Bearer ${API.token}` } })
      .then(async (r) => (r.ok ? URL.createObjectURL(await r.blob()) : null)).catch(() => null));
    return PH.cache.get(key);
  },
  placeName: (key) => { const [city, region, country] = (key || "").split("|"); return [city, country].filter(Boolean).join(", "); },
};

WM.register("photos", {
  name: "Photos", icon: "🖼", color: "#f59e0b", w: 1080, h: 720,
  open(body, win) {
    const pane = h("div", { class: "pane ph-pane" });
    body.append(pane);
    const st = { view: "timeline", space: "all", album: null, folder: null, person: null, place: null, hidden: false, items: [], total: 0, loading: false, select: null, status: null };
    const grid = h("div", { class: "ph-list" });
    const sentinel = h("div", { style: "height:1px" });
    const more = "IntersectionObserver" in window ? new IntersectionObserver((e) => { if (e[0].isIntersecting) load(); }, { rootMargin: "600px" }) : null;
    win.cleanup.push(() => more?.disconnect());

    async function start() {
      st.status = await API.get("/api/photos/status").catch((e) => ({ error: e.message }));
      if (st.status.error) return pane.replaceChildren(h("div", { class: "err" }, st.status.error));
      frame();
    }

    function header() {
      const tabs = [["timeline", "Timeline"], ["people", "People"], ["places", "Places"], ["albums", "Albums"], ["folders", "Folders"], ["favorites", "Favorites"]];
      const title = st.album ? st.album.name : st.folder ? st.folder.name : st.person ? (st.person.name || t("Add a name"))
        : st.place ? PH.placeName(st.place.key) : null;
      return h("div", { class: "toolbar ph-bar" },
        title ? h("button", { class: "btn", onclick: () => { st.album = st.folder = st.person = st.place = null; frame(); } }, "‹ " + t("Back")) : null,
        title ? h("b", { translate: st.person && !st.person.name ? "yes" : "no", style: "align-self:center;overflow-wrap:anywhere" }, title)
          : h("div", { class: "seg" }, tabs.map(([k, l]) => h("button", { class: st.view === k ? "on" : "", onclick: () => { st.view = k; st.select = null; frame(); } }, t(l)))),
        !title && st.view !== "albums" ? h("select", { onchange: (e) => { st.space = e.target.value; frame(); } },
          [["all", "Everything"], ["personal", "My photos"], ["shared", "Shared"]].map(([v, l]) => h("option", { value: v, selected: st.space === v }, t(l)))) : null,
        h("span", { style: "flex:1" }),
        st.select ? [h("span", { class: "muted", style: "align-self:center" }, `${st.select.size} ${t("selected")}`),
          h("button", { class: "btn primary", disabled: !st.select.size, onclick: () => addToAlbum([...st.select]) }, t("Add to album")),
          st.album ? h("button", { class: "btn", disabled: !st.select.size, onclick: async () => {
            await act(() => API.post(`/api/photos/albums/${st.album.id}/remove`, { ids: [...st.select] }), "Removed"); st.select = null; frame();
          } }, t("Remove from album")) : null,
          h("button", { class: "btn", onclick: () => { st.select = null; frame(); } }, t("Cancel"))]
          : [st.view !== "albums" || st.album ? h("button", { class: "btn", onclick: () => { st.select = new Set(); frame(); } }, t("Select")) : null,
            st.status.personal_folder ? h("button", { class: "btn", onclick: upload }, t("Upload")) : null,
            st.album ? h("button", { class: "btn", onclick: () => albumMenu(st.album) }, "⋯") : null,
            st.person?.editable ? h("button", { class: "btn", onclick: () => personMenu(st.person) }, "⋯") : null,
            h("button", { class: "btn icon", title: "Look for new photos", onclick: async () => {
              const r = await act(() => API.post("/api/photos/refresh"));
              toast(r.started ? t("Looking for new photos…") : t("Already looking - a moment please"));
              setTimeout(frame, 4000);
            } }, "⟳"),
            st.status.admin ? h("button", { class: "btn icon", title: "Settings", onclick: settings }, "⚙") : null]);
    }

    function frame() {
      grid.replaceChildren();
      st.items = []; st.total = 0; st.done = false;
      more?.disconnect();
      if (st.person && st.person.editable === undefined) {     // (opened from a photo: get the rest of it)
        API.get("/api/photos/people?space=all").then((l) => { const x = l.find((y) => y.id === st.person?.id); if (x) { st.person = x; refreshBar(); } }).catch(() => {});
      }
      const top = !st.album && !st.folder && !st.person && !st.place;
      if (top && st.view === "albums") return drawAlbums();
      if (top && st.view === "folders") return drawFolders();
      if (top && st.view === "people") return drawPeople();
      if (top && st.view === "places") return drawPlaces();
      pane.replaceChildren(header(), grid, sentinel);
      more?.observe(sentinel);
      load();
    }

    function query() {
      const q = new URLSearchParams({ space: st.space, offset: st.items.length, limit: 240 });
      if (st.view === "favorites" && !st.album && !st.folder) q.set("fav", "true");
      if (st.album) { q.set("album", st.album.id); q.set("space", "all"); }
      if (st.folder) { q.set("folder", st.folder.key); q.set("space", "all"); }
      if (st.person) { q.set("person", st.person.id); q.set("space", "all"); }
      if (st.place) q.set("place", st.place.key);
      return q;
    }

    async function load() {
      if (st.loading || st.done) return;
      st.loading = true;
      let r;
      try { r = await API.get(`/api/photos/items?${query()}`); }
      catch (e) { grid.append(h("div", { class: "err" }, e.message)); st.loading = false; return; }
      st.loading = false;
      st.total = r.total;
      const start = st.items.length;
      st.items.push(...r.items);
      if (st.items.length >= r.total || !r.items.length) st.done = true;
      if (!st.items.length) return grid.replaceChildren(empty());
      let day = start ? st.items[start - 1].taken.slice(0, 7) : null;
      let row = grid.lastElementChild?.classList.contains("ph-grid") ? grid.lastElementChild : null;
      r.items.forEach((it, j) => {
        const d = it.taken.slice(0, 7);                 // (grouped by month: days with one photo would leave gaps)
        if (d !== day) {
          day = d;
          grid.append(h("div", { class: "ph-day", translate: "no" }, PH.monthLabel(it.taken)));
          row = h("div", { class: "ph-grid" });
          grid.append(row);
        }
        row.append(tile(it, start + j));
      });
      if (!st.done && sentinel.getBoundingClientRect().top < pane.getBoundingClientRect().bottom + 600) setTimeout(load, 0);
    }

    function tile(it, index) {
      const el = h("button", { class: "ph-tile" + (st.select?.has(it.id) ? " sel" : ""), "data-id": it.id, title: PH.dayLabel(it.taken), translate: "no",
        onclick: () => {
          if (st.select) { st.select.has(it.id) ? st.select.delete(it.id) : st.select.add(it.id); el.classList.toggle("sel"); refreshBar(); return; }
          viewer(index);
        } },
        it.kind === "video" ? h("span", { class: "ph-badge" }, "▶ " + PH.dur(it.duration)) : null,
        it.fav ? h("span", { class: "ph-fav" }, "♥") : null,
        st.select ? h("span", { class: "ph-check" }, "✓") : null);
      if (PH.observer) PH.observer.observe(el);
      else PH.thumb(it.id).then((u) => u && (el.style.backgroundImage = `url("${u}")`));
      return el;
    }
    const refreshBar = () => pane.firstElementChild?.replaceWith(header());

    function empty() {
      const s = st.status;
      return h("div", { class: "card", style: "max-width:640px;display:grid;gap:8px" },
        h("b", {}, st.album ? t("This album is empty. Select photos in the timeline and add them.") : st.view === "favorites" ? t("No favorites yet - tap ♥ on a photo.") : t("No photos yet")),
        st.album || st.view === "favorites" ? null : [
          h("p", { class: "muted", style: "margin:0" }, t("Photos shows the pictures and videos in your home folder's Photos folder (only you see those) and in shared folders the administrator chose:") + " ",
            h("span", { translate: "no" }, s.shared.length ? s.shared.join(", ") : "-")),
          h("p", { class: "muted", style: "margin:0" }, t("Copy photos there with File Station, from your computer (SMB) or let the Nextcloud app on your phone upload them automatically. New photos show up within the hour - or press ⟳.")),
          s.indexing ? h("p", { class: "muted", style: "margin:0" }, "⏳ " + t("Looking for photos now…")) : null,
          s.personal_folder ? h("button", { class: "btn primary", style: "justify-self:start", onclick: upload }, t("Upload photos")) : null]);
    }

    async function drawAlbums() {
      const list = await API.get("/api/photos/albums").catch(() => []);
      pane.replaceChildren(header(), h("div", { class: "toolbar" },
        h("button", { class: "btn primary", onclick: async () => {
          const name = prompt(t("Name of the new album"));
          if (name) { await act(() => API.post("/api/photos/albums", { name }), "Created"); frame(); }
        } }, "+ " + t("New album"))),
        list.length ? h("div", { class: "ph-cards" }, list.map((a) => card(a.name, `${a.count}`, a.cover, () => { st.album = a; frame(); })))
          : h("p", { class: "muted" }, t("No albums yet. Make one, then add photos to it: Select in the timeline, or ＋ on a photo.")));
    }

    async function drawFolders() {
      const list = await API.get(`/api/photos/folders?space=${st.space}`).catch(() => []);
      pane.replaceChildren(header(), list.length ? h("div", { class: "ph-cards" }, list.map((f) => card(f.name, `${f.count}`, f.cover, () => { st.folder = f; frame(); })))
        : h("p", { class: "muted" }, t("No photos yet")));
    }

    async function drawPeople() {
      const f = st.status.faces || {};
      if (!f.ready) {
        return pane.replaceChildren(header(), h("div", { class: "card", style: "max-width:640px;display:grid;gap:8px" },
          h("b", {}, t("People")),
          h("p", { class: "muted", style: "margin:0" }, t("Photos can find the faces in your pictures and group them by person. It all happens on the NAS - no photo or face leaves it.")),
          f.busy ? h("p", { style: "margin:0" }, "⏳ " + t("Setting up face recognition…") + (f.last ? ` (${f.last})` : ""))
            : st.status.admin ? h("button", { class: "btn primary", style: "justify-self:start", onclick: settings }, t("Turn on in Settings"))
              : h("p", { class: "muted", style: "margin:0" }, t("An administrator can turn this on in Photos settings."))));
      }
      const list = await API.get(`/api/photos/people?space=${st.space}${st.hidden ? "&hidden=true" : ""}`).catch(() => []);
      pane.replaceChildren(header(),
        h("div", { class: "toolbar" }, h("label", { class: "check" }, h("input", { type: "checkbox", checked: st.hidden, onchange: (e) => { st.hidden = e.target.checked; frame(); } }), t("Hidden people"))),
        list.length ? h("div", { class: "ph-people" }, list.map((p) => {
          const pic = h("div", { class: "ph-face" });
          PH.face(p.face).then((u) => u && (pic.style.backgroundImage = `url("${u}")`));
          return h("button", { class: "ph-person", onclick: () => { st.person = p; frame(); } }, pic,
            h("div", { class: p.name ? "" : "muted", translate: p.name ? "no" : "yes", style: "font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, p.name || t("Add a name")),
            h("div", { class: "muted", style: "font-size:12px" }, `${p.count}`));
        })) : h("p", { class: "muted" }, st.status.indexing ? t("Looking for faces now…") : t("No people found yet. Faces show up here once someone is in at least 3 photos.")));
    }

    async function drawPlaces() {
      const list = await API.get(`/api/photos/places?space=${st.space}`).catch(() => []);
      const byCountry = {};
      for (const p of list) (byCountry[p.country] ||= []).push(p);
      pane.replaceChildren(header(), list.length ? h("div", {}, Object.entries(byCountry).map(([country, ps]) => [
        h("div", { class: "ph-day", translate: "no" }, country),
        h("div", { class: "ph-cards" }, ps.map((p) => card(p.city, `${p.count}`, p.cover, () => { st.place = p; frame(); })))]),
        h("p", { class: "muted", style: "font-size:11px;margin-top:18px", translate: "no" }, "Place names: GeoNames (geonames.org), CC BY 4.0"))
        : h("p", { class: "muted" }, t("No places yet. Photos taken with the location on (most phones) show up here by town - looked up on the NAS, nothing is sent anywhere.")));
    }

    function personMenu(p) {
      const f = { name: p.name };
      const close = modal(t("Person"), h("div", { class: "form" },
        h("label", {}, t("Name"), h("input", { value: f.name, translate: "no", placeholder: t("Add a name"), oninput: (e) => (f.name = e.target.value) })),
        h("div", { style: "display:flex;gap:8px;flex-wrap:wrap" },
          h("button", { class: "btn", onclick: () => { close(); mergeDialog(p); } }, t("Same person as…")),
          h("button", { class: "btn", onclick: () => { close(); reviewFaces(p); } }, t("Remove wrong faces…")),
          h("button", { class: "btn", onclick: async () => {
            await act(() => API.put(`/api/photos/people/${p.id}`, { hidden: !p.hidden }), p.hidden ? "Shown" : "Hidden");
            close(); st.person = null; frame();
          } }, p.hidden ? t("Show again") : t("Hide this person")))),
        [["Cancel", null], [t("Save"), async () => {
          await act(() => API.put(`/api/photos/people/${p.id}`, { name: f.name }), "Saved"); p.name = f.name.trim(); close(); refreshBar();
        }, "primary"]]);
    }

    async function mergeDialog(p) {
      const all = await API.get("/api/photos/people?space=all").catch(() => []);
      const others = all.filter((x) => x.id !== p.id && x.personal === p.personal && x.editable);
      if (!others.length) return toast(t("No one else to merge with"));
      let into = others[0].id;
      const close = modal(t("Same person as…"), h("div", { class: "form" },
        h("p", { class: "muted", style: "margin:0" }, t("All photos of this person move to the one you choose.")),
        h("select", { onchange: (e) => (into = +e.target.value) }, others.map((x) => h("option", { value: x.id, translate: "no" }, `${x.name || t("Add a name")} (${x.count})`)))),
        [["Cancel", null], [t("Merge"), async () => {
          await act(() => API.post(`/api/photos/people/${p.id}/merge`, { into }), "Merged");
          close(); st.person = all.find((x) => x.id === into) || null; frame();
        }, "primary"]]);
    }

    async function reviewFaces(p) {
      const list = await API.get(`/api/photos/people/${p.id}/faces`).catch(() => []);
      const wrong = new Set();
      const close = modal(t("Remove wrong faces…"), h("div", { class: "form" },
        h("p", { class: "muted", style: "margin:0" }, t("Tap the faces that aren't this person.")),
        h("div", { class: "ph-people", style: "max-height:55vh;overflow:auto" }, list.map((fc) => {
          const pic = h("div", { class: "ph-face" });
          PH.face(fc.id).then((u) => u && (pic.style.backgroundImage = `url("${u}")`));
          const b = h("button", { class: "ph-person", onclick: () => { wrong.has(fc.id) ? wrong.delete(fc.id) : wrong.add(fc.id); b.classList.toggle("sel"); } }, pic);
          return b;
        }))),
        [["Cancel", null], [t("Remove"), async () => {
          if (wrong.size) await act(() => API.post(`/api/photos/people/${p.id}/remove`, { faces: [...wrong] }), "Removed");
          close(); frame();
        }, "primary"]]);
    }

    function card(name, sub, cover, onclick) {
      const pic = h("div", { class: "ph-cover" });
      if (cover) PH.thumb(cover).then((u) => u && (pic.style.backgroundImage = `url("${u}")`));
      return h("button", { class: "ph-card", onclick }, pic,
        h("div", { style: "padding:6px 2px 0;text-align:left" }, h("div", { translate: "no", style: "font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" }, name),
          h("div", { class: "muted", style: "font-size:12px" }, sub)));
    }

    function albumMenu(a) {
      const f = { name: a.name };
      const close = modal(t("Album"), h("div", { class: "form" },
        h("label", {}, t("Name"), h("input", { value: f.name, translate: "no", oninput: (e) => (f.name = e.target.value) })),
        h("button", { class: "btn danger", style: "justify-self:start", onclick: async () => {
          if (!confirm(t("Delete this album? The photos themselves stay."))) return;
          await act(() => API.del(`/api/photos/albums/${a.id}`), "Deleted"); close(); st.album = null; st.view = "albums"; frame();
        } }, t("Delete album"))),
        [["Cancel", null], [t("Save"), async () => {
          await act(() => API.put(`/api/photos/albums/${a.id}`, { name: f.name }), "Saved"); a.name = f.name; close(); refreshBar();
        }, "primary"]]);
    }

    async function addToAlbum(ids, done) {
      const list = await API.get("/api/photos/albums").catch(() => []);
      let pick = list[0]?.id ?? "new", name = "";
      const nameIn = h("input", { placeholder: "Name of the new album", style: list.length ? "display:none" : "", oninput: (e) => (name = e.target.value) });
      const close = modal(t("Add to album"), h("div", { class: "form" },
        list.length ? h("select", { onchange: (e) => { pick = e.target.value; nameIn.style.display = pick === "new" ? "" : "none"; } },
          list.map((a) => h("option", { value: a.id, translate: "no" }, a.name)), h("option", { value: "new" }, t("New album…"))) : null, nameIn),
        [["Cancel", null], [t("Add"), async () => {
          let aid = pick;
          if (pick === "new") {
            if (!name.trim()) return toast(t("Give the album a name"));
            aid = (await act(() => API.post("/api/photos/albums", { name }))).id;
          }
          const r = await act(() => API.post(`/api/photos/albums/${aid}/items`, { ids }));
          toast(`${t("Added")}: ${r.added}`);
          close();
          if (st.select) { st.select = null; frame(); }
          done?.();
        }, "primary"]]);
    }

    function settings() {
      const s = st.status, chosen = new Set(s.shared);
      let personal = s.config.personal, faces = s.config.faces;
      const close = modal(t("Photos settings"), h("div", { class: "form" },
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: personal, onchange: (e) => (personal = e.target.checked) }),
          t("Each user's own Photos folder (in their home folder - only they see it)")),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: faces, onchange: (e) => (faces = e.target.checked) }),
          t("Recognize faces (People)")),
        h("p", { class: "muted", style: "margin:0;font-size:12px" }, t("Runs on the NAS only. The first time, about 150 MB is installed (OpenCV and two open face models). Turning it off deletes every face and name it found.")),
        h("div", {}, t("Shared folders in Photos (everyone sees what they may open there)"),
          s.shares.length ? s.shares.map((n) => h("label", { class: "check" }, h("input", { type: "checkbox", checked: chosen.has(n),
            onchange: (e) => (e.target.checked ? chosen.add(n) : chosen.delete(n)) }), h("span", { translate: "no" }, n)))
            : h("p", { class: "muted" }, t("No shared folders yet.")))),
        [["Cancel", null], [t("Save"), async () => {
          if (s.config.faces && !faces && !confirm(t("Turn off face recognition? Every face and name it found is deleted."))) return;
          await act(() => API.put("/api/photos/settings", { shares: [...chosen], personal, faces }), "Saved");
          close(); start();
        }, "primary"]]);
    }

    async function upload() {
      const inp = h("input", { type: "file", multiple: true, accept: "image/*,video/*,.heic,.heif", style: "display:none" });
      inp.onchange = async () => {
        const list = [...inp.files];
        if (!list.length) return;
        await API.post("/api/files/mkdir", { path: "home", name: "Photos" }).catch(() => {});
        let ok = 0;
        for (const [i, f] of list.entries()) {
          toast(`${t("Uploading")} ${i + 1}/${list.length}…`);
          try {
            const r = await fetch(`/api/files/upload?path=${encodeURIComponent("home/Photos")}&name=${encodeURIComponent(f.name)}`,
              { method: "POST", body: f, headers: { Authorization: `Bearer ${API.token}`, "Content-Type": "application/octet-stream" } });
            if (r.ok) ok++;
            else toast(`${f.name}: ${(await r.json().catch(() => ({}))).detail || r.statusText}`);
          } catch (e) { toast(`${f.name}: ${e.message}`); }
        }
        toast(`${t("Uploaded")}: ${ok}/${list.length}`);
        await API.post("/api/photos/refresh").catch(() => {});
        setTimeout(frame, 5000);
      };
      document.body.append(inp); inp.click(); setTimeout(() => inp.remove(), 60000);
    }

    // ---------- the viewer ----------
    function viewer(index) {
      let i = index, info = false, cur = null;
      const stage = h("div", { class: "ph-stage" });
      const side = h("div", { class: "ph-info" });
      const bar = h("div", { class: "ph-vbar" });
      const wrap = h("div", { class: "ph-viewer", tabindex: "-1" }, bar, h("div", { class: "ph-main" }, stage, side));
      const close = () => { wrap.remove(); document.removeEventListener("keydown", key); };
      const go = async (d) => {
        const n = i + d;
        if (n < 0) return;
        if (n >= st.items.length) { if (st.done) return; await load(); if (n >= st.items.length) return; }
        i = n; show();
      };
      const key = (e) => {
        if (e.key === "Escape") close();
        else if (e.key === "ArrowLeft") go(-1);
        else if (e.key === "ArrowRight") go(1);
      };
      document.addEventListener("keydown", key);
      let x0 = null;
      stage.addEventListener("touchstart", (e) => (x0 = e.touches[0].clientX), { passive: true });
      stage.addEventListener("touchend", (e) => { if (x0 == null) return; const dx = e.changedTouches[0].clientX - x0; x0 = null; if (Math.abs(dx) > 50) go(dx < 0 ? 1 : -1); });

      async function show() {
        const it = st.items[i];
        stage.replaceChildren(h("div", { class: "muted" }, "…"));
        const small = await PH.thumb(it.id);
        if (st.items[i] !== it) return;
        if (it.kind === "video") {
          const { url } = await API.post(`/api/photos/stream/${it.id}`);
          stage.replaceChildren(h("video", { src: url, controls: true, autoplay: true, playsinline: true, poster: small || "" }));
        } else {
          const img = h("img", { src: small || "", alt: "" });
          stage.replaceChildren(img);
          PH.thumb(it.id, 1600).then((u) => { if (u && st.items[i] === it) img.src = u; });
        }
        cur = await API.get(`/api/photos/item/${it.id}`).catch(() => null);
        drawBar(); drawInfo();
      }
      function drawBar() {
        const it = st.items[i];
        bar.replaceChildren(
          h("button", { class: "btn icon", title: "Close", onclick: close }, "✕"),
          h("span", { class: "muted", translate: "no", style: "flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" },
            cur ? `${PH.dayLabel(cur.taken)} ${cur.taken.slice(11, 16)} · ${cur.name}` : ""),
          h("button", { class: "btn icon" + (it.fav ? " on" : ""), title: "Favorite", onclick: async () => {
            await act(() => (it.fav ? API.del(`/api/photos/fav/${it.id}`) : API.post(`/api/photos/fav/${it.id}`)));
            it.fav = !it.fav; drawBar();
            grid.querySelector(`.ph-tile[data-id="${it.id}"]`)?.replaceWith(tile(it, i));
          } }, it.fav ? "♥" : "♡"),
          h("button", { class: "btn icon", title: "Add to album", onclick: () => addToAlbum([it.id]) }, "＋"),
          h("button", { class: "btn icon", title: "Download", onclick: async () => {
            const r = await fetch(`/api/photos/original/${it.id}?download=true`, { headers: { Authorization: `Bearer ${API.token}` } });
            if (!r.ok) return toast("Error: " + r.statusText);
            const a = h("a", { href: URL.createObjectURL(await r.blob()), download: cur?.name || "photo" });
            document.body.append(a); a.click(); a.remove();
          } }, "⤓"),
          h("button", { class: "btn icon" + (info ? " on" : ""), title: "Details", onclick: () => { info = !info; drawBar(); drawInfo(); } }, "ⓘ"),
          h("button", { class: "btn icon", title: "Previous", onclick: () => go(-1) }, "‹"),
          h("button", { class: "btn icon", title: "Next", onclick: () => go(1) }, "›"));
      }
      function drawInfo() {
        side.style.display = info && cur ? "" : "none";
        if (!info || !cur) return;
        const row = (k, v) => (v ? h("div", {}, h("div", { class: "muted", style: "font-size:12px" }, t(k)), h("div", { translate: "no", style: "overflow-wrap:anywhere" }, v)) : null);
        side.replaceChildren(
          row("Taken", `${PH.dayLabel(cur.taken)} ${cur.taken.slice(11, 16)}`),
          row("Name", cur.name),
          row("Size", `${cur.w && cur.h ? `${cur.w} × ${cur.h} · ` : ""}${fmtBytes(cur.size)}` + (cur.duration ? ` · ${PH.dur(cur.duration)}` : "")),
          row("Camera", cur.camera),
          cur.people?.length ? h("div", {}, h("div", { class: "muted", style: "font-size:12px" }, t("People")),
            h("div", { style: "display:flex;gap:6px;flex-wrap:wrap" }, cur.people.map((p) => h("button", { class: "btn", translate: p.name ? "no" : "yes", onclick: () => {
              close(); st.view = "people"; st.album = st.folder = st.place = null; st.person = { id: p.id, name: p.name }; frame();
            } }, p.name || t("Add a name"))))) : null,
          cur.place ? row("Town", PH.placeName(cur.place)) : null,
          cur.lat != null ? h("div", {}, h("div", { class: "muted", style: "font-size:12px" }, t("Place")),
            h("a", { href: `https://www.openstreetmap.org/?mlat=${cur.lat}&mlon=${cur.lon}#map=15/${cur.lat}/${cur.lon}`, target: "_blank", rel: "noopener noreferrer" },
              `${cur.lat.toFixed(5)}, ${cur.lon.toFixed(5)} ↗`)) : null,
          row("Folder", cur.personal ? [t("My photos"), cur.folder.replace(/^home\/Photos\/?/, "")].filter(Boolean).join(" › ") : cur.folder),
          h("button", { class: "btn", onclick: () => { close(); WM.open("files", { path: cur.folder, select: cur.path }); } }, t("Show in File Station")));
      }
      document.body.append(wrap);
      wrap.focus();
      show();
    }

    start();
  },
});
