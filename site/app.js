/* FlyDeals — appli web (PWA). Lit data/meta.json, data/deals.json et data/live.json produits par le bot. */
"use strict";

const REPO_ENV_SECRETS = "https://github.com/bribripatapim17-bot/FlyDeals/settings/environments";
const TIERS = {
  error: { short: "🚨 Jackpot", rank: 3 },
  great: { short: "🔥 Gros deal", rank: 2 },
  good: { short: "🟢 Bonne affaire", rank: 1 },
};
const MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];

const state = { meta: null, deals: [], live: [], tier: "all", from: "", q: "", sort: "recent", liveFrom: "", liveGood: false, view: "deals" };
const $ = (sel) => document.querySelector(sel);

// ---------------------------------------------------------------- utilitaires
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fold = (s) => String(s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
function flag(cc) {
  if (!cc || cc.length !== 2) return "";
  return String.fromCodePoint(...[...cc.toUpperCase()].map((c) => 0x1f1e6 + c.charCodeAt(0) - 65));
}
function day(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return `${d} ${MONTHS[m - 1]}`;
}
const range = (a, b) => `${day(a)} → ${day(b)}`;
const stops = (n) => (n === 0 ? "direct" : `${n} escale${n > 1 ? "s" : ""}`);
const duration = (min) => `${Math.floor(min / 60)}h${String(min % 60).padStart(2, "0")}`;
const airlines = (list) => (!list || !list.length ? "n/c" : list.length === 1 ? list[0] : `${list[0]} +${list.length - 1}`);
function ago(iso) {
  const s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (s < 60) return "à l'instant";
  if (s < 3600) return `il y a ${Math.round(s / 60)} min`;
  if (s < 86400) return `il y a ${Math.round(s / 3600)} h`;
  return `il y a ${Math.round(s / 86400)} j`;
}
const hoursSince = (iso) => (Date.now() - new Date(iso).getTime()) / 3.6e6;
const originName = (c) => state.meta?.origins?.[c]?.name || c;
const originFlag = (c) => flag(state.meta?.origins?.[c]?.country);
const destName = (c) => state.meta?.destinations?.[c]?.name || c;
const destFlag = (c) => flag(state.meta?.destinations?.[c]?.country);
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), 2200);
}
function save() {
  try {
    localStorage.setItem("flydeals", JSON.stringify({ from: state.from, sort: state.sort, liveFrom: state.liveFrom, liveGood: state.liveGood }));
  } catch (_) { /* navigation privee : pas grave */ }
}
function restore() {
  try {
    Object.assign(state, JSON.parse(localStorage.getItem("flydeals") || "{}"));
  } catch (_) { /* rien */ }
}

// ---------------------------------------------------------------- donnees
async function getJSON(name) {
  const res = await fetch(`data/${name}?t=${Date.now()}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`${name} : HTTP ${res.status}`);
  return res.json();
}
async function load(manual = false) {
  const btn = $("#status");
  btn.classList.add("spin");
  try {
    const [meta, deals, live] = await Promise.all([getJSON("meta.json"), getJSON("deals.json"), getJSON("live.json")]);
    Object.assign(state, { meta, deals, live });
    renderAll();
    if (manual) toast("À jour");
  } catch (err) {
    $("#status-text").textContent = "Hors ligne";
    $("#status-dot").className = "dot bad";
    if (manual) toast("Impossible de charger les données");
    console.error(err);
  } finally {
    btn.classList.remove("spin");
  }
}

// ---------------------------------------------------------------- rendu
function renderStatus() {
  const s = state.meta?.last_scan;
  const dot = $("#status-dot");
  if (!s) {
    $("#status-text").textContent = "Pas encore de scan";
    dot.className = "dot";
    return;
  }
  const h = hoursSince(s.at);
  dot.className = "dot " + (s.aborted ? "bad" : h < 3 ? "ok" : h < 6 ? "late" : "bad");
  $("#status-text").textContent = s.aborted ? `Scan interrompu ${ago(s.at)}` : `Scan ${ago(s.at)} · ${s.requests} vols`;
}

function fillOrigins(select, value) {
  const origins = state.meta?.origins || {};
  const current = value || "";
  select.innerHTML =
    `<option value="">Tous les aéroports</option>` +
    Object.entries(origins).map(([c, o]) => `<option value="${esc(c)}">${esc(o.name)} (${esc(c)})</option>`).join("");
  select.value = origins[current] ? current : "";
}

function filteredDeals(ignoreTier = false) {
  const q = fold(state.q.trim());
  return state.deals.filter((d) => {
    if (!ignoreTier && state.tier !== "all" && d.tier !== state.tier) return false;
    if (state.from && d.origin !== state.from) return false;
    if (q && !fold(`${destName(d.dest)} ${d.dest}`).includes(q)) return false;
    return true;
  });
}

function renderTiers() {
  const base = filteredDeals(true);
  const count = (t) => (t === "all" ? base.length : base.filter((d) => d.tier === t).length);
  const items = [["all", "Tout"], ["error", TIERS.error.short], ["great", TIERS.great.short], ["good", TIERS.good.short]];
  $("#tiers").innerHTML = items
    .map(([t, label]) => `<button class="chip" role="tab" data-tier="${t}" aria-selected="${state.tier === t}">${label}<span class="n">${count(t)}</span></button>`)
    .join("");
}

function dealCard(d, firstOfRoute) {
  const old = hoursSince(d.ts) > 24;
  const rows = d.dates
    .map(
      (x) => `<li>
        <div class="when"><b>${range(x.depart, x.ret)}</b><small>${x.stay} j · ${esc(airlines(x.airlines))} · ${stops(x.stops)}</small></div>
        <span class="dprice">${x.price} €</span>
        <a class="btn" href="${esc(x.sky)}" target="_blank" rel="noopener">Skyscanner</a>
      </li>`
    )
    .join("");
  const routeId = `${d.origin}-${d.dest}`;
  return `<article class="card tier-${d.tier}" ${firstOfRoute ? `id="${routeId}"` : ""} data-route="${routeId}">
    ${d.sample ? `<p class="sample-note">🧪 Exemple fictif : ce vol n'existe pas</p>` : ""}
    <div class="card-head">
      <span class="badge">${TIERS[d.tier]?.short || d.label}</span>
      <span class="age ${old ? "old" : ""}" title="${esc(new Date(d.ts).toLocaleString("fr-FR"))}">${ago(d.ts)}${old ? " · peut-être expiré" : ""}</span>
    </div>
    <h3 class="route">${esc(originName(d.origin))} ${originFlag(d.origin)} <span class="arrow">→</span> ${esc(destName(d.dest))} ${destFlag(d.dest)}</h3>
    <div class="price-row">
      <span class="price">${d.price} €</span>
      <s class="ref">${d.ref} €</s>
      <span class="pct">−${Math.round(d.pct)} %</span>
    </div>
    <div class="meter" aria-hidden="true"><span style="width:${Math.min(100, Math.max(4, d.pct))}%"></span></div>
    <p class="meta">${esc(d.best.airlines.join(", ") || "n/c")} · ${stops(d.best.stops)} · ${duration(d.best.minutes)} de vol · économie ≈ ${d.saving} € · <code>${esc(d.best.route)}</code></p>
    <ul class="dates">${rows}</ul>
    <div class="card-foot">
      <span>Prix habituel : ${esc(d.ref_source)} · A/R, 1 adulte, éco</span>
      <a href="${esc(d.google)}" target="_blank" rel="noopener">Google Flights ↗</a>
    </div>
  </article>`;
}

function renderDeals() {
  const list = filteredDeals();
  const sorters = {
    recent: (a, b) => b.ts.localeCompare(a.ts),
    pct: (a, b) => b.pct - a.pct || b.ts.localeCompare(a.ts),
    price: (a, b) => a.price - b.price || b.ts.localeCompare(a.ts),
  };
  list.sort(sorters[state.sort] || sorters.recent);
  const seen = new Set();
  $("#deals").innerHTML = list
    .map((d) => {
      const key = `${d.origin}-${d.dest}`;
      const first = !seen.has(key);
      seen.add(key);
      return dealCard(d, first);
    })
    .join("");
  $("#deals-empty").hidden = list.length > 0;
}

function renderLive() {
  let rows = state.live;
  if (state.liveFrom) rows = rows.filter((r) => r.origin === state.liveFrom);
  if (state.liveGood) rows = rows.filter((r) => r.pct > 0);
  rows = rows.slice(0, 200);
  $("#live").innerHTML = rows
    .map((r) => {
      const cls = r.pct >= 15 ? "down" : "up";
      const delta = r.pct > 0 ? `−${Math.round(r.pct)} %` : `+${Math.round(-r.pct)} %`;
      return `<li><a href="${esc(r.sky)}" target="_blank" rel="noopener">
        <span class="r">${esc(originName(r.origin))} → ${esc(destName(r.dest))} ${destFlag(r.dest)}</span>
        <span class="p">${r.price} €<small class="${cls}">${delta}</small></span>
        <span class="d">${range(r.depart, r.ret)} · ${esc(airlines(r.airlines))} · ${stops(r.stops)} · ${ago(r.ts)}</span>
        <span class="d" style="text-align:right">habituel ${r.ref} €</span>
      </a></li>`;
    })
    .join("");
  $("#live-empty").hidden = rows.length > 0;
}

function renderCalibration() {
  const c = state.meta?.calibration;
  if (!c) {
    $("#calib").innerHTML = `<p class="sub">Pas encore de données.</p>`;
    return;
  }
  const pct = Math.round((100 * c.routes_with_history) / Math.max(1, c.routes_total));
  $("#calib").innerHTML = `
    <div class="stats">
      <div class="stat"><b>${c.observations}</b><span>prix relevés (60 j)</span></div>
      <div class="stat"><b>${c.routes_with_history}<small>/${c.routes_total}</small></b><span>routes calibrées</span></div>
      <div class="stat"><b>${c.dests_with_history}<small>/${c.dests_total}</small></b><span>destinations calibrées</span></div>
    </div>
    <div class="bar" aria-label="routes calibrées"><span style="width:${Math.max(2, pct)}%"></span></div>
    <p class="sub">Une route est « calibrée » quand le bot a relevé au moins ${c.min_route} prix dessus : son prix habituel est alors mesuré, plus estimé.
    <b>Les jackpots n'apparaissent que sur des routes calibrées</b>, pour éviter les fausses alertes. Plus le bot tourne, plus cette barre se remplit.</p>`;
  const t = state.meta.thresholds;
  $("#legend").innerHTML = `
    <li><span class="badge" style="--tier:var(--error);color:var(--error);background:color-mix(in srgb,var(--error) 14%,transparent)">${TIERS.error.short}</span><span>${t.error} % et plus sous l'habituel, sur une route calibrée : erreur de tarif probable.</span></li>
    <li><span class="badge" style="color:var(--great);background:color-mix(in srgb,var(--great) 14%,transparent)">${TIERS.great.short}</span><span>${t.great} à ${t.error} % sous l'habituel.</span></li>
    <li><span class="badge" style="color:var(--good);background:color-mix(in srgb,var(--good) 14%,transparent)">${TIERS.good.short}</span><span>${t.good} à ${t.great} % sous l'habituel.</span></li>`;
}

function renderAll() {
  renderStatus();
  fillOrigins($("#from"), state.from);
  fillOrigins($("#live-from"), state.liveFrom);
  $("#sort").value = state.sort;
  $("#live-good").checked = state.liveGood;
  renderTiers();
  renderDeals();
  renderLive();
  renderCalibration();
  renderNotif();
  focusHash();
}

// ---------------------------------------------------------------- navigation
function show(view) {
  state.view = view;
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  document.querySelectorAll(".tabbar button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.view === view)));
  window.scrollTo({ top: 0 });
}
function focusHash() {
  const id = decodeURIComponent(location.hash.slice(1));
  if (!/^[A-Z]{3}-[A-Z]{3}$/.test(id)) return;
  if (state.tier !== "all" || state.from || state.q) {
    Object.assign(state, { tier: "all", from: "", q: "" });
    $("#q").value = "";
    renderTiers();
    renderDeals();
  }
  show("deals");
  const card = document.getElementById(id);
  if (card) {
    card.scrollIntoView({ behavior: "smooth", block: "start" });
    card.classList.remove("flash");
    void card.offsetWidth;
    card.classList.add("flash");
  }
}

// ---------------------------------------------------------------- notifications
function b64ToBytes(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}
const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
const isStandalone = () => matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;

/** Le service worker actif, ou null s'il n'a pas demarre a temps (ne bloque jamais l'affichage). */
async function swRegistration(timeoutMs = 4000) {
  if (!("serviceWorker" in navigator)) return null;
  const reg = await navigator.serviceWorker.getRegistration();
  if (reg && reg.active) return reg;
  return Promise.race([navigator.serviceWorker.ready, new Promise((r) => setTimeout(() => r(null), timeoutMs))]);
}

async function renderNotif() {
  const box = $("#notif");
  if (!box.innerHTML) box.innerHTML = `<p class="sub">Vérification…</p>`;
  const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  if (isIOS() && !isStandalone()) {
    box.innerHTML = `
      <p class="note warn">Sur iPhone, les notifications ne marchent que si FlyDeals est sur l'écran d'accueil.</p>
      <ol class="steps">
        <li>Dans Safari, touche le bouton <b>Partager</b> (le carré avec la flèche ⬆️).</li>
        <li>Choisis <b>« Sur l'écran d'accueil »</b>, puis <b>Ajouter</b>.</li>
        <li>Ouvre <b>FlyDeals depuis l'icône</b> et reviens ici, dans Réglages.</li>
      </ol>`;
    return;
  }
  if (!supported) {
    box.innerHTML = `<p class="note warn">Ce navigateur ne gère pas les notifications web. Sur iPhone, il faut iOS 16.4 ou plus récent.</p>`;
    return;
  }
  const key = state.meta?.vapidPublicKey;
  if (!key) {
    box.innerHTML = `<p class="note warn">Les notifications ne sont pas encore configurées côté bot (secret <b>VAPID_PRIVATE_KEY</b> manquant).</p>`;
    return;
  }
  const reg = await swRegistration();
  if (!reg) {
    box.innerHTML = `<p class="note warn">Le moteur de l'appli n'a pas démarré. Ferme complètement FlyDeals et rouvre-le, puis reviens ici.</p>`;
    return;
  }
  const sub = await reg.pushManager.getSubscription();
  if (!sub || Notification.permission !== "granted") {
    box.innerHTML = `
      <p class="sub" style="margin-bottom:12px">Reçois une notification dès qu'un bon plan est annoncé, même app fermée. C'est gratuit.</p>
      <button class="btn" id="notif-on" type="button">Activer les notifications</button>
      ${Notification.permission === "denied" ? `<p class="note warn" style="margin-top:12px">Les notifications sont bloquées. Autorise-les dans Réglages → Notifications → FlyDeals, puis réessaie.</p>` : ""}`;
    $("#notif-on").addEventListener("click", () => subscribe(key));
    return;
  }
  const code = JSON.stringify(sub.toJSON());
  box.innerHTML = `
    <p class="note ok">✅ Notifications autorisées sur cet appareil.</p>
    <p class="sub">Dernière étape (une seule fois) : le bot doit connaître ton appareil.</p>
    <ol class="steps">
      <li>Touche <b>Copier mon code</b>.</li>
      <li>Ouvre <a href="${REPO_ENV_SECRETS}" target="_blank" rel="noopener">GitHub → Settings → Environments</a> → <b>DISCORD_BOT_TOKEN</b>.</li>
      <li>Dans <b>Environment secrets</b> : <b>Add environment secret</b>, nom <b>WEBPUSH_SUBSCRIPTIONS</b>, colle le code, enregistre.</li>
    </ol>
    <textarea class="code" id="notif-code" readonly>${esc(code)}</textarea>
    <div class="row">
      <button class="btn" id="notif-copy" type="button">Copier mon code</button>
      <button class="btn ghost" id="notif-test" type="button">Tester sur ce téléphone</button>
    </div>
    <p class="muted">Plusieurs appareils ? Mets les codes dans une liste : <code>[code1, code2]</code>. Ce code n'est pas un mot de passe, mais garde-le pour toi.</p>`;
  $("#notif-copy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(code);
      toast("Code copié");
    } catch (_) {
      const area = $("#notif-code");
      area.focus();
      area.select();
      toast("Sélectionné : copie-le à la main");
    }
  });
  $("#notif-test").addEventListener("click", () =>
    reg.showNotification("✈️ FlyDeals", { body: "Les notifications marchent sur ce téléphone.", icon: "icons/icon-192.png", tag: "flydeals-test" })
  );
}

async function subscribe(key) {
  try {
    const perm = await Notification.requestPermission();
    if (perm !== "granted") {
      toast("Notifications refusées");
      return renderNotif();
    }
    const reg = await swRegistration(8000);
    if (!reg) throw new Error("le moteur de l'appli n'a pas démarré");
    await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) });
    toast("Notifications activées");
  } catch (err) {
    console.error(err);
    toast("Échec de l'activation : " + (err.message || err));
  }
  renderNotif();
}

// ---------------------------------------------------------------- demarrage
function bind() {
  document.querySelectorAll(".tabbar button").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
  $("#tiers").addEventListener("click", (e) => {
    const chip = e.target.closest(".chip");
    if (!chip) return;
    state.tier = chip.dataset.tier;
    renderTiers();
    renderDeals();
  });
  $("#from").addEventListener("change", (e) => { state.from = e.target.value; save(); renderTiers(); renderDeals(); });
  $("#sort").addEventListener("change", (e) => { state.sort = e.target.value; save(); renderDeals(); });
  $("#q").addEventListener("input", (e) => { state.q = e.target.value; renderTiers(); renderDeals(); });
  $("#live-from").addEventListener("change", (e) => { state.liveFrom = e.target.value; save(); renderLive(); });
  $("#live-good").addEventListener("change", (e) => { state.liveGood = e.target.checked; save(); renderLive(); });
  $("#status").addEventListener("click", () => load(true));
  window.addEventListener("hashchange", focusHash);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") load(); });
  setInterval(() => { if (document.visibilityState === "visible") load(); }, 5 * 60 * 1000);
}

restore();
bind();
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(console.error);
load();
