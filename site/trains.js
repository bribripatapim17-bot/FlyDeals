/* TrainDeals : le mode « Trains » de l'appli (meme coquille, autre ambiance).
   Donnees : data/trains/index.json (les gares) + data/trains/<gare>.json, produits par le bot a partir de
   l'open data officiel SNCF (tgvmax + tarifs).
   S'appuie sur les outils d'app.js : $, esc, state, show, toast, ago, savePrefs, renderNotif, switchRow, chipsBlock. */
(() => {
  const T = { data: null, index: null, origin: "", seg: "max", dest: "", when: "", limit: 60, loading: null };
  const ORIGIN_KEY = "flydeals-train-origin";
  const DEFAULT_ORIGIN = "paris";
  const SNCF = "https://www.sncf-connect.com/";
  const WEEK = ["dim.", "lun.", "mar.", "mer.", "jeu.", "ven.", "sam."];
  const TRAIN_VIEWS = ["trains", "tmap", "tsettings"];

  // France metropolitaine simplifiee (lon, lat) pour la carte
  const FRANCE = [
    [2.54, 51.09], [3.3, 50.8], [4.2, 50.3], [4.85, 50.15], [5.8, 49.55], [6.37, 49.46], [7.6, 49.05], [8.23, 48.97],
    [7.6, 47.58], [6.85, 47.4], [6.1, 46.6], [5.97, 46.2], [6.8, 46.4], [7.0, 45.9], [6.62, 45.1], [7.0, 44.2],
    [7.53, 43.78], [6.93, 43.48], [6.2, 43.1], [5.4, 43.2], [4.6, 43.4], [3.9, 43.5], [3.1, 42.9], [3.17, 42.43],
    [1.73, 42.5], [0.7, 42.8], [-0.8, 42.95], [-1.78, 43.36], [-1.45, 44.6], [-1.2, 45.7], [-1.6, 46.4],
    [-2.2, 47.1], [-2.75, 47.5], [-4.4, 47.8], [-4.78, 48.35], [-4.0, 48.7], [-3.0, 48.8], [-2.0, 48.65],
    [-1.6, 48.65], [-1.95, 49.72], [-1.25, 49.7], [-0.2, 49.3], [0.2, 49.47], [1.0, 49.92], [1.6, 50.2], [1.62, 50.9],
  ];
  const K = 40;
  const proj = ([lat, lon]) => [((lon + 5.3) * 0.69 * K).toFixed(1), ((51.4 - lat) * K).toFixed(1)];

  const name = (code) => T.data?.destinations?.[code]?.name || code;
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  const hm = (min) => `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")}`;  // insecables : « 1 h 28 » ne se coupe pas
  const num = (n) => Number(n).toLocaleString("fr-FR");  // 1 073 plutot que 1073
  function dayLabel(day) {
    const d = new Date(`${day}T12:00:00`);
    const today = iso(new Date());
    const tomorrow = iso(new Date(Date.now() + 864e5));
    const base = `${WEEK[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}`;
    return day === today ? `Aujourd'hui · ${base}` : day === tomorrow ? `Demain · ${base}` : base;
  }
  function inWhen(day) {
    if (!T.when) return true;
    const now = new Date();
    const today = iso(now);
    if (T.when === "today") return day === today;
    if (T.when === "tomorrow") return day === iso(new Date(Date.now() + 864e5));
    if (T.when === "week") return day >= today && day <= iso(new Date(Date.now() + 6 * 864e5));
    // week-end : le prochain samedi + dimanche (celui en cours si on y est)
    const dow = now.getDay();
    const sat = new Date(now);
    sat.setDate(now.getDate() + (dow === 0 ? -1 : 6 - dow));
    const sun = new Date(sat);
    sun.setDate(sat.getDate() + 1);
    return day >= today && (day === iso(sat) || day === iso(sun));
  }

  // ------------------------------------------------------------ donnees
  const getJson = async (path) => {
    const res = await fetch(`${path}?t=${Date.now()}`, { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
  };
  /** Gare choisie sur ce telephone, sinon celle des notifications, sinon Paris. */
  function chosenOrigin() {
    let id = "";
    try { id = localStorage.getItem(ORIGIN_KEY) || ""; } catch (_) { /* rien */ }
    return id || state.prefs.trains.origin || DEFAULT_ORIGIN;
  }
  const originName = () => T.data?.origin?.name || "ta gare";
  /** Abonne MAX JEUNE : sinon on cache les places 0 € et les correspondances (elles n'existent que pour elles). */
  const mj = () => state.prefs.trains.mj === true;
  /** Destinations visibles : toutes pour un abonne, seulement les directes sinon. */
  const shownDests = () => Object.entries(T.data.destinations).filter(([, x]) => mj() || x.direct);

  async function load(manual = false) {
    if (T.loading) return T.loading;
    const btn = $("#refresh");
    btn.classList.add("spin");
    T.loading = (async () => {
      try {
        T.index = await getJson("data/trains/index.json");
        const ids = T.index.origins.map((o) => o.id);
        const want = T.origin || chosenOrigin();
        T.origin = ids.includes(want) ? want : ids.includes(DEFAULT_ORIGIN) ? DEFAULT_ORIGIN : ids[0];
        T.data = await getJson(`data/trains/${encodeURIComponent(T.origin)}.json`);
        fillOrigins();
        fillDests();
        renderAll();
        if (manual) toast("À jour");
      } catch (err) {
        setStatus("dot bad", T.data ? "Hors ligne · touche pour réessayer" : "Trains pas encore disponibles · touche pour réessayer");
        if (manual) toast("Impossible de charger");
        console.error(err);
      } finally {
        btn.classList.remove("spin");
        T.loading = null;
      }
    })();
    return T.loading;
  }

  function setStatus(cls, txt) {
    const el = $("#trains-status");
    el.querySelector(".dot").className = cls;
    el.querySelector(".txt").textContent = txt;
  }

  function fillOrigins() {
    const sel = $("#torigin");
    sel.innerHTML = T.index.origins.map((o) => `<option value="${esc(o.id)}">Depuis ${esc(o.name)}</option>`).join("");
    sel.value = T.origin;
    syncMenus();
  }

  /** Change de gare : liste, carte et notifications suivent (les destinations surveillees repartent de zero). */
  async function setOrigin(id) {
    if (!id || id === T.origin) return;
    T.origin = id;
    T.dest = "";
    T.limit = 60;
    try { localStorage.setItem(ORIGIN_KEY, id); } catch (_) { /* rien */ }
    if (state.prefs.trains.origin !== id) {
      state.prefs.trains.origin = id;
      state.prefs.trains.dests = [];
      T.pickDests = false;
      savePrefs();
      state.reg = null;  // renvoie la nouvelle gare au bot (liaison geree par renderNotif)
      renderNotif();
    }
    await load();
  }

  function fillDests() {
    const sel = $("#tdest");
    const items = shownDests().sort((a, b) => a[1].name.localeCompare(b[1].name, "fr"));
    sel.innerHTML = `<option value="">Toutes les destinations</option>` +
      items.map(([code, d]) => `<option value="${esc(code)}">${esc(d.name)}${d.direct ? "" : " (via Paris)"}</option>`).join("");
    if (T.dest && !items.some(([c]) => c === T.dest)) T.dest = "";
    sel.value = T.dest;
  }

  // ------------------------------------------------------------ liste
  /** Trains pas encore partis (les donnees datent du matin). */
  function upcoming() {
    const now = new Date();
    const today = iso(now);
    const hhmm = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
    return (T.data?.trips || []).filter((t) => t.date > today || (t.date === today && t.dep > hhmm));
  }
  function trips() {
    const seg = mj() ? T.seg : "all";
    return upcoming().filter((t) => (seg === "max" ? t.max : !t.via) && (!T.dest || t.to === T.dest) && inWhen(t.date));
  }

  function priceHtml(t) {
    if (t.max && mj()) return `<span class="t-price">0 €</span>`;
    const f = T.data.destinations[t.to]?.fares || {};
    const lo = f.normal?.[0] ?? f.avantage?.[0];
    return lo !== undefined ? `<span class="t-price"><small>dès</small>${lo} €</span>` : `<span class="t-price"><small>prix</small>SNCF</span>`;
  }

  const kind = (axe) => (/^IC\b/i.test(axe || "") ? "Intercités" : "TGV");

  function card(t) {
    const f = T.data.destinations[t.to]?.fares || {};
    const mid = t.via
      ? `${kind(t.axe)} · correspondance à Paris, ${hm(t.wait)} d'attente`
      : `${kind(t.axe)} direct`;
    const badges = [];
    const free = t.max && mj();
    if (free) badges.push(`<span class="t-badge free">Place MAX JEUNE</span>`);
    if (f.jeune) badges.push(`<span class="t-badge jeune">Tarif étudiant ou apprenti ${f.jeune[0]} €</span>`);
    if (!free && f.normal) badges.push(`<span class="t-badge">Plein tarif ${f.normal[0]} à ${f.normal[1]} €</span>`);
    const trainNo = t.legs ? `Trains ${t.legs.map((l) => esc(l.train)).join(" + ")}` : `Train ${esc(t.train)}`;
    const label = `${name(t.to)}, départ ${t.dep}, arrivée ${t.arr}, ${free ? "place MAX JEUNE à 0 euro" : ""}. Réserver sur SNCF Connect`;
    return `<a class="t-card" href="${SNCF}" target="_blank" rel="noopener" aria-label="${esc(label)}">
      <div class="t-head"><span class="t-to">${esc(name(t.to))}</span>${priceHtml(t)}</div>
      <div class="t-line" aria-hidden="true"><span>${t.dep}</span><span class="t-track"></span><span>${t.arr}</span>
        <span class="t-mid">${mid}</span></div>
      ${badges.length ? `<div class="t-badges">${badges.join("")}</div>` : ""}
      <p class="t-meta"><span>${hm(t.min)} · ${trainNo}</span><span class="go">Réserver ›</span></p>
    </a>`;
  }

  function renderMj() {
    $("#tmj").innerHTML = switchRow("", "J'ai l'abonnement MAX JEUNE", mj() ? "Places à 0 € affichées" : "Pour voir les places à 0 €", 'data-tmj="1"', mj());
  }

  /** Coche / decoche MAX JEUNE ; sans abonnement, plus d'alertes 0 € (elles ne serviraient a rien). */
  function setMj(on) {
    state.prefs.trains.mj = on;
    T.seg = on ? "max" : "all";
    T.limit = 60;
    if (!on && state.prefs.trains.max) {
      state.prefs.trains.max = false;
      state.reg = null;  // previent le bot
      renderNotif();
    }
    savePrefs();
    fillDests();
    renderAll();
  }

  function renderSeg() {
    $("#tseg").hidden = !mj();
    if (!mj()) return;
    const all = upcoming();
    const n = (fn) => all.filter((t) => fn(t) && (!T.dest || t.to === T.dest) && inWhen(t.date)).length;
    const items = [["max", "Places à 0 €", n((t) => t.max)], ["all", "Tous les trains", n((t) => !t.via)]];
    $("#tseg").innerHTML = items
      .map(([k, label, c]) => `<button role="tab" data-seg="${k}" aria-selected="${T.seg === k}">${label}<span class="count">${num(c)}</span></button>`)
      .join("");
  }

  function renderList() {
    const list = trips();
    let html = "";
    let day = "";
    for (const t of list.slice(0, T.limit)) {
      if (t.date !== day) {
        day = t.date;
        html += `<p class="t-day">${dayLabel(day)}</p>`;
      }
      html += card(t);
    }
    if (list.length > T.limit) html += `<button class="t-more" id="tmore" type="button">Voir plus (${list.length - T.limit})</button>`;
    $("#tlist").innerHTML = html;
    $("#tempty").hidden = list.length > 0;
    $("#tmore")?.addEventListener("click", () => { T.limit += 60; renderList(); });
  }

  // ------------------------------------------------------------ carte
  function renderMap() {
    const d = T.data;
    const home = proj(d.origin.coords || [46.6, 2.4]);
    const on = mj();
    const dests = shownDests().filter(([, x]) => x.coords);
    // abonne : la taille du point suit les places 0 € ; sinon, le nombre de trains
    const weight = (x) => (on ? x.max : x.trains);
    const land = `<path class="land" d="M${FRANCE.map(([lon, lat]) => proj([lat, lon]).join(" ")).join(" L")} Z"/>`;
    // une ligne par destination directe avec places 0 € ; les correspondances passent par Paris
    const rails = dests.filter(([, x]) => weight(x) && x.direct).map(([, x]) => {
      const [x2, y2] = proj(x.coords);
      return `<path class="rail" d="M${home.join(" ")} L${x2} ${y2}"/>`;
    }).join("");
    const BIG = ["PARIS", "LYON", "MARSEILLE", "BORDEAUX", "NANTES", "RENNES", "LILLE", "TOULOUSE", "MONTPELLIER", "STRASBOURG", "NICE", "BREST", "DIJON"];
    const top = new Set(dests.filter(([c]) => BIG.some((b) => c.startsWith(b))).map(([c]) => c));
    const labelled = new Set();
    // les points sans place d'abord, pour que ceux qui en ont restent au-dessus
    const ordered = [...dests].sort((a, b) => (weight(a[1]) > 0) - (weight(b[1]) > 0) || weight(a[1]) - weight(b[1]));
    const hits = [];
    const stops = ordered.map(([code, x]) => {
      const [cx, cy] = proj(x.coords);
      const w = weight(x);
      const r = w ? Math.min(9, 2.8 + Math.sqrt(w) * (on ? 0.9 : 0.5)) : 2.4;
      // zone de toucher plus large que le point (~28 pt a l'ecran)
      hits.push(`<circle class="hit" cx="${cx}" cy="${cy}" r="17" data-dest="${esc(code)}"><title>${esc(x.name)}${on && x.max ? ` · ${x.max} places à 0 €` : !on ? ` · ${x.trains} trains` : ""}</title></circle>`);
      return `<circle class="stop ${w ? "" : "dim"}" cx="${cx}" cy="${cy}" r="${r.toFixed(1)}"/>` +
        (top.has(code) && !labelled.has(x.name.split(" ")[0]) && labelled.add(x.name.split(" ")[0]) ? `<text x="${(+cx + r + 3).toFixed(1)}" y="${(+cy + 4).toFixed(1)}">${esc(x.name.split(" ")[0])}</text>` : "");
    }).join("");
    $("#tmap").innerHTML = `<svg viewBox="0 0 430 400" role="img" aria-label="Carte des destinations depuis ${esc(originName())} ; la liste en dessous donne les mêmes informations">
        ${land}${rails}${stops}
        <circle class="home" cx="${home[0]}" cy="${home[1]}" r="5.5"/><text x="${(+home[0] + 8).toFixed(1)}" y="${(+home[1] + 4).toFixed(1)}">${esc(originName().split(" (")[0])}</text>
        ${hits.join("")}
      </svg>
      ${on ? `<div class="legend"><span><i></i>Places à 0 €</span><span><i class="dim"></i>Aucune place à 0 €</span></div>` : `<div class="legend"><span><i></i>Plus le point est gros, plus il y a de trains directs</span></div>`}`;
    const nMax = d.trips.filter((t) => t.max).length;
    const nDirect = d.trips.filter((t) => !t.via).length;
    $("#tdests-header").textContent = `Destinations depuis ${originName()}`;
    $("#tmap-caption").textContent = on
      ? `${num(Object.keys(d.destinations).length)} destinations, ${num(nMax)} places à 0 € sur 30 jours. Touche une ville pour voir ses trains.`
      : `${num(dests.length)} destinations directes, ${num(nDirect)} trains sur 30 jours. Touche une ville pour voir ses trains.`;

    const rows = shownDests().sort((a, b) => weight(b[1]) - weight(a[1]) || a[1].name.localeCompare(b[1].name, "fr"));
    $("#tdests").innerHTML = rows.map(([code, x]) => {
      const lo = x.fares?.normal?.[0];
      const sub = [
        !on ? `${num(x.trains)} train${x.trains > 1 ? "s" : ""} sur 30 jours`
          : x.max ? `${num(x.max)} place${x.max > 1 ? "s" : ""} à 0 €, la prochaine ${dayLabel(x.next_max).replace(/^.* · /, "")}` : "Aucune place à 0 €",
        x.fastest ? hm(x.fastest) : null,
        x.direct ? "direct" : "via Paris",
      ].filter(Boolean).join(" · ");
      return `<li><span class="t-row" data-dest="${esc(code)}" role="button" tabindex="0">
        <span class="t">${esc(x.name)}</span><span class="p">${lo !== undefined ? `dès ${lo} €` : ""}</span>
        <span class="s">${sub}</span>
      </span></li>`;
    }).join("");
  }

  function openDest(code) {
    T.dest = code;
    T.seg = mj() && T.data.destinations[code]?.max ? "max" : "all";
    T.when = "";
    T.limit = 60;
    $("#tdest").value = code;
    $("#twhen").value = "";
    syncMenus();
    renderSeg();
    renderList();
    show("trains");
  }

  // ------------------------------------------------------------ reglages
  async function renderSettings() {
    const p = state.prefs.trains;
    let status = "";
    try {
      const reg = await swRegistration(1500);
      const sub = reg && (await reg.pushManager.getSubscription());
      status = sub && Notification.permission === "granted"
        ? iconRow("var(--green)", ICON.bell, "Ce téléphone", state.reg?.ok ? "relié au bot" : "notifications activées")
        : `<div class="row"><button class="row-action" id="tnotif-on" type="button">Activer les notifications du téléphone</button></div>`;
    } catch (_) {
      status = `<div class="row"><span class="row-main row-sub">Notifications non prises en charge ici.</span></div>`;
    }
    const mjRow = switchRow("", "J'ai l'abonnement MAX JEUNE", "", 'data-tmj="1"', mj());
    $("#tnotif").innerHTML = mj()
      ? mjRow + switchRow("", "Nouvelles places à 0 €", `MAX JEUNE ou MAX SENIOR, au départ de ${esc(originName())}`, 'data-tmax="1"', p.max) + status
      : mjRow;
    $("#tpref-dests").hidden = !mj();
    $("#tpref-dests-header").hidden = !mj();
    $("#tnotif-footer").textContent = !mj()
      ? "Les alertes trains servent aux places à 0 € réservées aux abonnés MAX JEUNE (16-27 ans). Coche la case si tu l'as."
      : `Une notification quand une place à 0 € (MAX JEUNE / MAX SENIOR) se libère au départ de ${originName()}. Pour une autre gare, change-la en haut de l'onglet Trains. Le bot vérifie l'open data SNCF chaque matin.`;
    $("#tnotif-on")?.addEventListener("click", () => setMode("fly", "settings"));

    const dests = Object.entries(T.data?.destinations || {}).sort((a, b) => b[1].max - a[1].max || a[1].name.localeCompare(b[1].name, "fr"));
    const all = p.dests.length === 0;
    $("#tpref-dests").innerHTML =
      switchRow("", "Toutes les destinations", all ? "" : `${p.dests.length} choisie${p.dests.length > 1 ? "s" : ""}`, 'data-tall="1"', all || T.pickDests) +
      (all && !T.pickDests ? "" : chipsBlock("Directes", dests.filter(([, d]) => d.direct).map(([c, d]) => [c, d.name]), p.dests, "data-tdest") +
        chipsBlock("Avec correspondance à Paris", dests.filter(([, d]) => !d.direct).map(([c, d]) => [c, d.name]), p.dests, "data-tdest"));
    if (T.pickDests) $("#tpref-dests [data-tall]").checked = false;

    const d = T.data;
    $("#tsource").innerHTML = d
      ? iconRow("var(--tint)", ICON.chart, "Mise à jour SNCF", d.source_updated ? ago(d.source_updated) : "n/c") +
        iconRow("var(--green)", ICON.route, "Trajets sur 30 jours", d.trips.filter((t) => !t.via).length) +
        (mj() ? iconRow("var(--orange)", ICON.pin, "Places 0 €", d.trips.filter((t) => t.max).length) : "")
      : `<div class="row"><span class="row-main row-sub">Pas encore de données.</span></div>`;
  }

  function onTrainPrefs() {
    savePrefs();
    state.reg = null;  // renvoie les choix au bot (liaison geree par renderNotif)
    renderNotif();
    renderSettings();
  }

  // ------------------------------------------------------------ mode
  function setMode(mode, view) {
    state.mode = mode;
    document.body.classList.toggle("mode-train", mode === "train");
    document.querySelectorAll("[data-mode-switch]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.modeSwitch === mode)));
    try { localStorage.setItem("flydeals-mode", mode); } catch (_) { /* rien */ }
    document.querySelectorAll('meta[name="theme-color"]').forEach((m) => {
      const isDark = (m.getAttribute("media") || "").includes("dark");
      m.setAttribute("content", mode === "train" ? (isDark ? "#0e1612" : "#f4f1ea") : (isDark ? "#000000" : "#f2f2f7"));
    });
    show(view || (mode === "train" ? "trains" : "deals"));
    if (mode === "train") (T.data ? Promise.resolve() : load()).then(renderSettings);
  }

  function renderAll() {
    const d = T.data;
    const h = d.source_updated ? hoursSince(d.source_updated) : 99;
    const when = d.source_updated ? ago(d.source_updated) : "";
    setStatus(`dot ${h < 30 ? "ok" : h < 54 ? "late" : "bad"}`, mj()
      ? `Places relevées par la SNCF ${when} · ${num(d.trips.filter((t) => t.max).length)} à 0 €`
      : `Horaires SNCF relevés ${when} · ${num(d.trips.filter((t) => !t.via).length)} trains`);
    renderMj();
    renderSeg();
    renderList();
    renderMap();
    renderSettings();
  }

  // ------------------------------------------------------------ evenements
  document.querySelectorAll("[data-mode-switch]").forEach((b) => b.addEventListener("click", () => {
    if (b.dataset.modeSwitch !== state.mode) setMode(b.dataset.modeSwitch);
  }));
  $("#tseg").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    T.seg = b.dataset.seg;
    T.limit = 60;
    renderSeg();
    renderList();
  });
  $("#torigin").addEventListener("change", (e) => setOrigin(e.target.value));
  const onMj = (e) => { if (e.target.dataset.tmj) setMj(e.target.checked); };
  $("#tmj").addEventListener("change", onMj);
  $("#tnotif").addEventListener("change", onMj);
  $("#tdest").addEventListener("change", (e) => { T.dest = e.target.value; T.limit = 60; renderSeg(); renderList(); });
  $("#twhen").addEventListener("change", (e) => { T.when = e.target.value; T.limit = 60; renderSeg(); renderList(); });
  const pick = (e) => {
    const el = e.target.closest("[data-dest]");
    if (el && T.data) openDest(el.dataset.dest);
  };
  $("#tmap").addEventListener("click", pick);
  $("#tdests").addEventListener("click", pick);
  $("#tdests").addEventListener("keydown", (e) => { if (e.key === "Enter") pick(e); });
  $("#tnotif").addEventListener("change", (e) => {
    if (!e.target.dataset.tmax) return;
    state.prefs.trains.max = e.target.checked;
    state.prefs.trains.origin = T.origin;  // les notifs suivent la gare affichee
    onTrainPrefs();
  });
  $("#tpref-dests").addEventListener("change", (e) => {
    if (!e.target.dataset.tall) return;
    T.pickDests = !e.target.checked;
    if (e.target.checked) state.prefs.trains.dests = [];
    onTrainPrefs();
  });
  $("#tpref-dests").addEventListener("click", (e) => {
    const chip = e.target.closest(".chip");
    if (!chip) return;
    const set = new Set(state.prefs.trains.dests);
    set.has(chip.dataset.tdest) ? set.delete(chip.dataset.tdest) : set.add(chip.dataset.tdest);
    state.prefs.trains.dests = [...set].sort();
    T.pickDests = set.size === 0;
    onTrainPrefs();
  });

  window.TrainDeals = { load, setMode };

  // ------------------------------------------------------------ demarrage
  const params = new URLSearchParams(location.search);
  let mode = params.get("mode");
  if (!mode) {
    try { mode = localStorage.getItem("flydeals-mode"); } catch (_) { mode = null; }
  }
  const v = params.get("view");
  if (mode === "train" || TRAIN_VIEWS.includes(v)) setMode("train", TRAIN_VIEWS.includes(v) ? v : undefined);
})();
