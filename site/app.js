/* FlyDeals — appli web (PWA), style iOS. Lit data/meta.json, data/deals.json et data/live.json produits par le bot. */
"use strict";

const REPO_ENV_SECRETS = "https://github.com/bribripatapim17-bot/FlyDeals/settings/environments";
const TIERS = {
  error: { label: "Jackpot", seg: "Jackpots", rank: 3 },
  great: { label: "Gros deal", seg: "Gros deals", rank: 2 },
  good: { label: "Bonne affaire", seg: "Affaires", rank: 1 },
};
const MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."];
const ICON = {
  plane: `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M21 15.6v-1.8l-7.6-4.7V4.3c0-.8-.6-1.5-1.4-1.5s-1.4.7-1.4 1.5v4.8L3 13.8v1.8l7.6-2.3v4.9l-2 1.5v1.4l3.4-1 3.4 1v-1.4l-2-1.5v-4.9z"/></svg>`,
  chevron: `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m9 5 7 7-7 7" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
  bell: `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 2.5a6 6 0 0 0-6 6v3.6L4.3 15c-.4.7.1 1.5.9 1.5h13.6c.8 0 1.3-.8.9-1.5L18 12.1V8.5a6 6 0 0 0-6-6zM9.5 18.5a2.5 2.5 0 0 0 5 0z"/></svg>`,
  chart: `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M4 19h16v1.8H4zM5.5 11h3v6.5h-3zm5-4h3v10.5h-3zm5 2.5h3v8h-3z"/></svg>`,
  route: `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M6 3a3 3 0 0 1 3 3c0 2-3 5-3 5S3 8 3 6a3 3 0 0 1 3-3zm12 10a3 3 0 0 1 3 3c0 2-3 5-3 5s-3-3-3-5a3 3 0 0 1 3-3zM6 13h6.5a2.5 2.5 0 0 0 0-5H11V6.5h1.5a4 4 0 0 1 0 8H6z"/></svg>`,
  link: `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/></svg>`,
  pin: `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 2a7 7 0 0 1 7 7c0 5-7 13-7 13S5 14 5 9a7 7 0 0 1 7-7zm0 4.5A2.5 2.5 0 1 0 12 11.5a2.5 2.5 0 0 0 0-5z"/></svg>`,
};

const state = { meta: null, deals: [], live: [], periods: [], period: "", tier: "all", from: "", q: "", sort: "recent", liveFrom: "", liveGood: false, view: "deals", mode: "fly" };
const $ = (sel) => document.querySelector(sel);

// ---------------------------------------------------------------- utilitaires
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fold = (s) => String(s ?? "").normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase();
function flag(cc) {
  if (!cc || cc.length !== 2) return "";
  return String.fromCodePoint(...[...cc.toUpperCase()].map((c) => 0x1f1e6 + c.charCodeAt(0) - 65));
}
function day(iso) {
  const [, m, d] = iso.split("-").map(Number);
  return `${d} ${MONTHS[m - 1]}`;
}
const range = (a, b) => `${day(a)} – ${day(b)}`;
const stops = (n) => (n === 0 ? "direct" : `${n} escale${n > 1 ? "s" : ""}`);
const duration = (min) => `${Math.floor(min / 60)} h ${String(min % 60).padStart(2, "0")}`;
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
  toast._t = setTimeout(() => t.classList.remove("show"), 2000);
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
  const btn = $("#refresh");
  btn.classList.add("spin");
  try {
    const [meta, deals, live, periods] = await Promise.all([
      getJSON("meta.json"), getJSON("deals.json"), getJSON("live.json"),
      getJSON("periods.json").catch(() => []),  // absent avant le premier export avec periodes
    ]);
    Object.assign(state, { meta, deals, live, periods: Array.isArray(periods) ? periods : [] });
    renderAll();
    if (manual) toast("À jour");
  } catch (err) {
    document.querySelectorAll(".status").forEach((el) => {
      el.querySelector(".dot").className = "dot bad";
      el.querySelector(".txt").textContent = "Hors ligne · touche pour réessayer";
    });
    if (manual) toast("Impossible de charger");
    console.error(err);
  } finally {
    btn.classList.remove("spin");
  }
}

// ---------------------------------------------------------------- rendu
function renderStatus() {
  const s = state.meta?.last_scan;
  let cls = "dot";
  let txt = "Pas encore de scan";
  if (s) {
    const h = hoursSince(s.at);
    cls = "dot " + (s.aborted ? "bad" : h < 3 ? "ok" : h < 6 ? "late" : "bad");
    txt = s.aborted ? `Scan interrompu ${ago(s.at)}` : `Mis à jour ${ago(s.at)} · ${s.requests} vols analysés`;
  }
  document.querySelectorAll(".status").forEach((el) => {
    el.querySelector(".dot").className = cls;
    el.querySelector(".txt").textContent = txt;
  });
}

function fillOrigins(select, value) {
  const origins = state.meta?.origins || {};
  select.innerHTML =
    `<option value="">Tous les départs</option>` +
    Object.entries(origins).map(([c, o]) => `<option value="${esc(c)}">${esc(o.name)}</option>`).join("");
  select.value = origins[value] ? value : "";
}

function filteredDeals(ignoreTier = false) {
  const q = fold(state.q.trim());
  return state.deals.filter((d) => {
    if (!ignoreTier && state.tier !== "all" && d.tier !== state.tier) return false;
    if (state.from && d.origin !== state.from) return false;
    if (state.period && !inPeriod(d, state.period)) return false;
    if (q && !fold(`${destName(d.dest)} ${d.dest}`).includes(q)) return false;
    return true;
  });
}

function renderTiers() {
  const base = filteredDeals(true);
  const count = (t) => (t === "all" ? base.length : base.filter((d) => d.tier === t).length);
  const items = [["all", "Tout"], ["error", TIERS.error.seg], ["great", TIERS.great.seg], ["good", TIERS.good.seg]];
  $("#tiers").innerHTML = items
    .map(([t, label]) => `<button role="tab" data-tier="${t}" aria-selected="${state.tier === t}">${label}<span class="count">${count(t)}</span></button>`)
    .join("");
}

// ---------------------------------------------------------------- periodes de vacances
const MINE = "mine";  // pseudo-periode « Mes dates » (plages perso de ce telephone)
const inRanges = (dep, ret) => (state.prefs?.custom || []).some((r) => r.from <= dep && ret <= r.to);
function inPeriod(d, id) {
  if (id === MINE) return (d.dates || []).some((x) => inRanges(x.depart, x.ret));
  return (d.periods || []).some((p) => p.id === id);
}
function periodSpan(p) {
  return `${day(p.first)} – ${day(p.last)} ${p.last.slice(0, 4)}`;
}
function renderPeriods() {
  const mine = (state.prefs?.custom || []).length > 0;
  const items = state.periods.map((p) => [p.id, `${p.emoji} ${p.name}`]);
  if (mine) items.push([MINE, "📅 Mes dates"]);
  if (state.period && !items.some(([id]) => id === state.period)) state.period = "";
  const bar = $("#periods");
  bar.hidden = items.length === 0;
  bar.innerHTML = [["", "Toutes les dates"], ...items]
    .map(([id, label]) => `<button type="button" class="chip" role="tab" data-period="${esc(id)}" aria-selected="${state.period === id}" aria-pressed="${state.period === id}">${esc(label)}</button>`)
    .join("");
  const box = $("#period-best");
  if (!state.period) {
    box.hidden = true;
    return;
  }
  let title, foot, rows;
  if (state.period === MINE) {
    rows = bestPerDest(state.live.filter((o) => inRanges(o.depart, o.ret)));
    title = "📅 Mes dates · moins chers relevés";
    foot = "Prix relevés ces dernières 48 h dans tes plages (Réglages › Mes dates).";
  } else {
    const p = state.periods.find((x) => x.id === state.period);
    rows = p.best || [];
    title = `${p.emoji} ${p.name} · ${periodSpan(p)}`;
    foot = "Le prix le plus bas relevé ces 7 derniers jours par destination, pour un voyage qui part et revient dans la période. Le pourcentage compare au prix habituel de la route (dates ordinaires).";
  }
  $("#period-best-title").textContent = title;
  $("#period-best-foot").textContent = rows.length ? foot : "Pas encore de prix relevé pour ces dates : le bot y consacre une partie de chaque passage, les premiers arrivent au prochain scan.";
  $("#period-best-list").innerHTML = rows.slice(0, 20).map(liveRow).join("");
  $("#period-best-list").hidden = rows.length === 0;
  box.hidden = false;
}
function bestPerDest(rows) {
  const best = new Map();
  for (const o of rows) if (!best.has(o.dest) || o.price < best.get(o.dest).price) best.set(o.dest, o);
  return [...best.values()].sort((a, b) => a.price - b.price);
}
function liveRow(r) {
  const has = typeof r.pct === "number";
  const down = has && r.pct > 0;
  const delta = !has ? "" : down ? `−${Math.round(r.pct)} %` : `+${Math.round(-r.pct)} %`;
  return `<li><a href="${esc(r.sky)}" target="_blank" rel="noopener">
    <span class="t">${esc(originName(r.origin))} → ${esc(destName(r.dest))} ${destFlag(r.dest)}</span>
    <span class="p">${r.price} €</span>
    <span class="s">${range(r.depart, r.ret)} · ${esc(airlines(r.airlines))} · ${ago(r.ts)}</span>
    ${delta ? `<span class="d ${down ? "down" : "up"}">${delta}</span>` : ""}
  </a></li>`;
}

function dealCard(d, firstOfRoute) {
  const old = hoursSince(d.ts) > 24;
  const rows = d.dates
    .map(
      (x) => `<li>
        <div class="when"><b>${range(x.depart, x.ret)}</b><small>${x.stay} jours · ${esc(airlines(x.airlines))} · ${stops(x.stops)}</small></div>
        <span class="dprice">${x.price} €</span>
        <a class="btn-tinted" href="${esc(x.sky)}" target="_blank" rel="noopener" aria-label="Voir sur Skyscanner">Voir${ICON.chevron}</a>
      </li>`
    )
    .join("");
  const routeId = `${d.origin}-${d.dest}`;
  return `<article class="deal tier-${d.tier}" ${firstOfRoute ? `id="${routeId}"` : ""} data-route="${routeId}">
    ${d.sample ? `<p class="sample-note">Exemple fictif : ce vol n'existe pas</p>` : ""}
    <div class="deal-top">
      <span class="tier-label"><i></i>${TIERS[d.tier]?.label || esc(d.label)}</span>
      <span class="deal-age ${old ? "old" : ""}" title="${esc(new Date(d.ts).toLocaleString("fr-FR"))}">${ago(d.ts)}${old ? " · peut-être expiré" : ""}</span>
    </div>
    ${badges(d)}
    <div class="route">
      <div class="city"><span class="code">${esc(d.origin)}</span><span class="name">${esc(originName(d.origin))} ${originFlag(d.origin)}</span></div>
      <div class="route-mid">${ICON.plane}</div>
      <div class="city end"><span class="code">${esc(d.dest)}</span><span class="name">${esc(destName(d.dest))} ${destFlag(d.dest)}</span></div>
    </div>
    <div class="price-row">
      <span class="price">${d.price} €</span>
      <span class="was">${d.ref} €</span>
      <span class="pct">−${Math.round(d.pct)} %</span>
    </div>
    <p class="deal-sub">${esc(d.best.airlines.join(", ") || "n/c")} · ${stops(d.best.stops)} · ${duration(d.best.minutes)} · économie ${d.saving} €</p>
    <div class="perf" aria-hidden="true"><i></i><i></i></div>
    <ul class="dates">${rows}</ul>
    <div class="deal-foot">
      <span>Prix habituel : ${esc(d.ref_source)}</span>
      <a href="${esc(d.google)}" target="_blank" rel="noopener">Google Flights</a>
    </div>
  </article>`;
}

function badges(d) {
  const list = (d.periods || []).map((p) => `${p.emoji} ${p.name}`);
  if ((d.dates || []).some((x) => inRanges(x.depart, x.ret))) list.push("📅 Mes dates");
  return list.length ? `<div class="deal-badges">${list.map((t) => `<span class="deal-badge">${esc(t)}</span>`).join("")}</div>` : "";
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
  $("#live").innerHTML = rows.map(liveRow).join("");
  $("#live").hidden = rows.length === 0;
  $("#live-empty").hidden = rows.length > 0;
}

function iconRow(color, icon, title, value, extra = "") {
  return `<div class="row with-icon">
    <span class="row-icon" style="background:${color}">${icon}</span>
    <span class="row-main"><span class="row-title">${title}</span>${extra}</span>
    ${value !== undefined ? `<span class="row-value">${value}</span>` : ""}
  </div>`;
}

function renderCalibration() {
  const c = state.meta?.calibration;
  if (!c) {
    $("#calib").innerHTML = `<div class="row"><span class="row-main row-sub">Pas encore de données.</span></div>`;
    return;
  }
  const pct = Math.round((100 * c.routes_with_history) / Math.max(1, c.routes_total));
  $("#calib").innerHTML =
    iconRow("var(--tint)", ICON.chart, "Prix relevés", c.observations, `<span class="row-sub">sur les 60 derniers jours</span>`) +
    iconRow("var(--green)", ICON.route, "Routes calibrées", `${c.routes_with_history} / ${c.routes_total}`,
      `<span class="progress"><span style="width:${Math.max(1.5, pct)}%"></span></span>`) +
    iconRow("var(--orange)", ICON.pin, "Destinations calibrées", `${c.dests_with_history} / ${c.dests_total}`);
  const t = state.meta.thresholds;
  const legendRow = (color, name, desc) => `<div class="row">
    <span class="dot" style="background:${color};width:10px;height:10px"></span>
    <span class="row-main"><span class="row-title">${name}</span><span class="row-sub">${desc}</span></span>
  </div>`;
  $("#legend").innerHTML =
    legendRow("var(--red)", "Jackpot", `${t.error} % et plus sous le prix habituel, sur une route calibrée`) +
    legendRow("var(--orange)", "Gros deal", `${t.great} à ${t.error} % sous le prix habituel`) +
    legendRow("var(--green)", "Bonne affaire", `${t.good} à ${t.great} % sous le prix habituel`);
}

/** Recopie l'option choisie de chaque menu dans son etiquette visible. */
function syncMenus() {
  document.querySelectorAll(".menu").forEach((m) => {
    const sel = m.querySelector("select");
    m.querySelector(".menu-label").textContent = sel.options[sel.selectedIndex]?.text || "";
  });
}

// ---------------------------------------------------------------- preferences de notification
const DEFAULT_PREFS = { tiers: ["error", "great"], allDests: true, dests: [], allOrigins: true, origins: [], trains: { max: false, dests: [], origin: "", mj: false },
  periods: [], custom: [], maxPrice: null, direct: false };
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;
const MAX_CUSTOM = 3;
function cleanCustom(list) {
  return (Array.isArray(list) ? list : []).filter((r) => r && ISO_DAY.test(r.from) && ISO_DAY.test(r.to) && r.to > r.from).slice(0, MAX_CUSTOM);
}
function loadPrefs() {
  const fresh = () => ({ ...DEFAULT_PREFS, tiers: [...DEFAULT_PREFS.tiers], trains: { max: false, dests: [], origin: "", mj: false }, periods: [], custom: [] });
  try {
    const p = JSON.parse(localStorage.getItem("flydeals-prefs") || "null");
    if (p && Array.isArray(p.tiers)) {
      const t = p.trains && typeof p.trains === "object" ? p.trains : {};
      // sans gare enregistree, un telephone qui suivait deja les trains (v1) reste sur Nancy
      const origin = typeof t.origin === "string" && t.origin ? t.origin : t.max === true ? "nancy" : "";
      return {
        ...fresh(), ...p,
        trains: { max: t.max === true, dests: Array.isArray(t.dests) ? t.dests : [], origin, mj: t.mj === true || t.max === true },
        periods: Array.isArray(p.periods) ? p.periods.filter((x) => typeof x === "string") : [],
        custom: cleanCustom(p.custom),
        maxPrice: Number.isInteger(p.maxPrice) && p.maxPrice > 0 ? p.maxPrice : null,
        direct: p.direct === true,
      };
    }
  } catch (_) { /* rien */ }
  return fresh();
}
function savePrefs() {
  try {
    localStorage.setItem("flydeals-prefs", JSON.stringify(state.prefs));
  } catch (_) { /* rien */ }
}
/** Ce qui part dans le code d'abonnement (une liste vide = tout). */
function prefsForCode() {
  const p = state.prefs;
  return {
    tiers: [...p.tiers], dests: p.allDests ? [] : [...p.dests], origins: p.allOrigins ? [] : [...p.origins],
    trains: { max: p.trains.max, dests: [...p.trains.dests], ...(p.trains.origin ? { origin: p.trains.origin } : {}) },
    periods: [...p.periods], custom: p.custom.map((r) => ({ from: r.from, to: r.to })),
    ...(p.maxPrice ? { maxPrice: p.maxPrice } : {}), direct: p.direct,
  };
}
function switchRow(color, title, sub, attrs, checked) {
  return `<label class="row switch-row">
    ${color ? `<span class="dot big" style="background:${color}"></span>` : ""}
    <span class="row-main"><span class="row-title">${title}</span>${sub ? `<span class="row-sub">${sub}</span>` : ""}</span>
    <input type="checkbox" class="switch" role="switch" ${attrs} ${checked ? "checked" : ""}>
  </label>`;
}
function chipsBlock(label, items, selected, attr) {
  return `<p class="chips-label">${label}</p><div class="chips">${items
    .map(([code, name]) => `<button type="button" class="chip" ${attr}="${esc(code)}" aria-pressed="${selected.includes(code)}">${esc(name)}</button>`)
    .join("")}</div>`;
}
function renderPrefs() {
  const p = state.prefs;
  const t = state.meta?.thresholds || { good: 25, great: 42, error: 60 };
  $("#pref-tiers").innerHTML =
    switchRow("var(--red)", "Jackpots", `${t.error} % et plus sous l'habituel`, 'data-tier="error"', p.tiers.includes("error")) +
    switchRow("var(--orange)", "Gros deals", `${t.great} à ${t.error} %`, 'data-tier="great"', p.tiers.includes("great")) +
    switchRow("var(--green)", "Bonnes affaires", `${t.good} à ${t.great} %`, 'data-tier="good"', p.tiers.includes("good"));

  const dests = Object.entries(state.meta?.destinations || {});
  const short = dests.filter(([, d]) => d.kind === "short").map(([c, d]) => [c, `${d.name} ${flag(d.country)}`]);
  const long = dests.filter(([, d]) => d.kind === "long").map(([c, d]) => [c, `${d.name} ${flag(d.country)}`]);
  const nDest = p.dests.length;
  $("#pref-dests").innerHTML =
    switchRow("", "Toutes les destinations", p.allDests ? "" : nDest ? `${nDest} choisie${nDest > 1 ? "s" : ""}` : "Aucune choisie = toutes", 'data-all="dests"', p.allDests) +
    (p.allDests ? "" : chipsBlock("Europe et proche", short, p.dests, "data-dest") + chipsBlock("Long-courrier", long, p.dests, "data-dest"));

  const origins = Object.entries(state.meta?.origins || {}).map(([c, o]) => [c, o.name]);
  const nOrig = p.origins.length;
  $("#pref-origins").innerHTML =
    switchRow("", "Tous les départs", p.allOrigins ? "" : nOrig ? `${nOrig} choisi${nOrig > 1 ? "s" : ""}` : "Aucun choisi = tous", 'data-all="origins"', p.allOrigins) +
    (p.allOrigins ? "" : chipsBlock("Aéroports", origins, p.origins, "data-origin"));

  $("#pref-periods").innerHTML = state.periods.length
    ? state.periods.map((x) => switchRow("", `${x.emoji} ${esc(x.name)}`, periodSpan(x), `data-period="${esc(x.id)}"`, p.periods.includes(x.id))).join("")
    : `<div class="row"><span class="row-main row-sub">Les périodes apparaissent après le prochain scan du bot.</span></div>`;

  const today = new Date().toISOString().slice(0, 10);
  const ranges = p.custom
    .map((r, i) => `<div class="row">
      <span class="row-main"><span class="row-title">📅 ${range(r.from, r.to)} ${r.to.slice(0, 4)}</span>
      <span class="row-sub">${Math.round((new Date(r.to) - new Date(r.from)) / 864e5)} jours${r.to < today ? " · passée" : ""}</span></span>
      <button type="button" class="row-remove" data-remove="${i}" aria-label="Supprimer la plage ${range(r.from, r.to)}">Supprimer</button>
    </div>`)
    .join("");
  const add = p.custom.length < MAX_CUSTOM
    ? `<div class="custom-add">
        <label>Départ à partir du<input type="date" id="custom-from" min="${today}"></label>
        <label>Retour au plus tard le<input type="date" id="custom-to" min="${today}"></label>
      </div>
      <button type="button" class="row row-action" id="custom-add">Ajouter ces dates</button>`
    : "";
  $("#pref-custom").innerHTML = ranges + add;

  $("#pref-budget").innerHTML =
    `<label class="row"><span class="row-main"><span class="row-title">Budget max</span><span class="row-sub">${p.maxPrice ? `jusqu'à ${p.maxPrice} €` : "pas de limite"}</span></span>
      <input type="number" class="row-input" id="max-price" inputmode="numeric" min="1" max="20000" step="10" placeholder="€" value="${p.maxPrice || ""}" aria-label="Budget maximum en euros"></label>` +
    switchRow("", "Vols directs seulement", "sans escale", 'id="direct-only"', p.direct);
}
function onPrefsChange() {
  savePrefs();
  renderPrefs();
  state.reg = null;  // renderNotif relance la liaison avec les nouveaux choix
  renderNotif();
}
function bindPrefs() {
  $("#pref-periods").addEventListener("change", (e) => {
    const id = e.target.dataset.period;
    if (!id) return;
    const set = new Set(state.prefs.periods);
    e.target.checked ? set.add(id) : set.delete(id);
    state.prefs.periods = [...set];
    onPrefsChange();
  });
  $("#pref-custom").addEventListener("click", (e) => {
    const rm = e.target.closest("[data-remove]");
    if (rm) {
      state.prefs.custom.splice(Number(rm.dataset.remove), 1);
      onPrefsChange();
      renderPeriods();
      renderDeals();
      return;
    }
    if (!e.target.closest("#custom-add")) return;
    const from = $("#custom-from").value, to = $("#custom-to").value;
    if (!ISO_DAY.test(from) || !ISO_DAY.test(to)) return toast("Choisis les deux dates");
    if (to <= from) return toast("Le retour doit être après le départ");
    if (state.prefs.custom.some((r) => r.from === from && r.to === to)) return toast("Déjà ajoutée");
    state.prefs.custom = cleanCustom([...state.prefs.custom, { from, to }]);
    onPrefsChange();
    renderPeriods();
    renderDeals();
    toast("Dates ajoutées");
  });
  $("#pref-budget").addEventListener("change", (e) => {
    if (e.target.id === "max-price") {
      const v = parseInt(e.target.value, 10);
      state.prefs.maxPrice = v > 0 && v <= 20000 ? v : null;
      onPrefsChange();
    } else if (e.target.id === "direct-only") {
      state.prefs.direct = e.target.checked;
      onPrefsChange();
    }
  });
  $("#pref-tiers").addEventListener("change", (e) => {
    const tier = e.target.dataset.tier;
    if (!tier) return;
    const set = new Set(state.prefs.tiers);
    e.target.checked ? set.add(tier) : set.delete(tier);
    state.prefs.tiers = ["good", "great", "error"].filter((x) => set.has(x));
    onPrefsChange();
  });
  for (const [box, key, all] of [["#pref-dests", "dests", "allDests"], ["#pref-origins", "origins", "allOrigins"]]) {
    $(box).addEventListener("change", (e) => {
      if (e.target.dataset.all) {
        state.prefs[all] = e.target.checked;
        onPrefsChange();
      }
    });
    $(box).addEventListener("click", (e) => {
      const chip = e.target.closest(".chip");
      if (!chip) return;
      const code = chip.dataset.dest || chip.dataset.origin;
      const list = new Set(state.prefs[key]);
      list.has(code) ? list.delete(code) : list.add(code);
      state.prefs[key] = [...list].sort();
      onPrefsChange();
    });
  }
}

function renderAll() {
  renderStatus();
  fillOrigins($("#from"), state.from);
  fillOrigins($("#live-from"), state.liveFrom);
  $("#sort").value = state.sort;
  $("#live-good").checked = state.liveGood;
  renderPeriods();
  renderTiers();
  renderDeals();
  renderLive();
  renderCalibration();
  renderPrefs();
  renderNotif();
  syncMenus();
  focusHash();
}

// ---------------------------------------------------------------- navigation
function show(view) {
  state.view = view;
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  document.querySelectorAll(".tabbar button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.view === view)));
  $("#nav-title").textContent = document.getElementById(`view-${view}`).dataset.title;
  window.scrollTo({ top: 0 });
  onScroll();
}
function onScroll() {
  $("#navbar").classList.toggle("scrolled", window.scrollY > 36);
}
function focusHash() {
  const id = decodeURIComponent(location.hash.slice(1));
  if (!/^[A-Z]{3}-[A-Z]{3}$/.test(id)) return;
  if (state.tier !== "all" || state.from || state.q) {
    Object.assign(state, { tier: "all", from: "", q: "" });
    $("#q").value = "";
    $("#from").value = "";
    renderTiers();
    renderDeals();
  }
  if (state.view !== "deals") show("deals");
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

function notifState(title, value, color = "var(--red)") {
  return iconRow(color, ICON.bell, title, value);
}

async function renderNotif() {
  const box = $("#notif");
  const foot = $("#notif-footer");
  if (!box.innerHTML) box.innerHTML = notifState("Notifications", "Vérification…");
  foot.textContent = "";
  const supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  if (isIOS() && !isStandalone()) {
    box.innerHTML = notifState("Notifications", "Indisponibles") + `
      <ol class="steps">
        <li>Touche <b>Partager</b> en bas de Safari.</li>
        <li>Choisis <b>Sur l'écran d'accueil</b>, puis <b>Ajouter</b>.</li>
        <li>Ouvre <b>FlyDeals depuis l'icône</b> et reviens dans Réglages.</li>
      </ol>`;
    foot.textContent = "Sur iPhone, les notifications d'un site ne marchent que s'il est ajouté à l'écran d'accueil (iOS 16.4 ou plus récent).";
    return;
  }
  if (!supported) {
    box.innerHTML = notifState("Notifications", "Non prises en charge");
    foot.textContent = "Ce navigateur ne gère pas les notifications web.";
    return;
  }
  const key = state.meta?.vapidPublicKey;
  if (!key) {
    box.innerHTML = notifState("Notifications", "Pas configurées");
    foot.textContent = "Côté bot, le secret VAPID_PRIVATE_KEY manque ou est illisible.";
    return;
  }
  const swReg = await swRegistration();
  if (!swReg) {
    box.innerHTML = notifState("Notifications", "Démarrage…");
    foot.textContent = "Le moteur de l'appli démarre (première ouverture). Si ça dure, ferme complètement FlyDeals et rouvre-le.";
    if (!renderNotif._waiting && "serviceWorker" in navigator) {
      renderNotif._waiting = true;  // se met a jour tout seul des que le moteur est pret
      navigator.serviceWorker.ready.then(() => { renderNotif._waiting = false; renderNotif(); });
    }
    return;
  }
  const sub = await swReg.pushManager.getSubscription();
  if (!sub || Notification.permission !== "granted") {
    const denied = Notification.permission === "denied";
    box.innerHTML = notifState("Notifications", denied ? "Bloquées" : "Désactivées") +
      `<button class="btn-filled" id="notif-on" type="button">Activer les notifications</button>`;
    foot.textContent = denied
      ? "Les notifications sont bloquées : autorise-les dans Réglages iPhone → Notifications → FlyDeals, puis réessaie."
      : "Reçois une notification dès qu'un bon plan est annoncé, même app fermée. C'est gratuit.";
    $("#notif-on").addEventListener("click", () => subscribe(key));
    return;
  }
  const code = JSON.stringify({ ...sub.toJSON(), prefs: prefsForCode() });
  const reg = state.reg || {};
  const linked = reg.ok
    ? iconRow("var(--green)", ICON.link, "Relié au bot", `appareil ${esc(reg.device || "")}`)
    : reg.error
      ? iconRow("var(--red)", ICON.link, "Pas encore relié au bot", esc(reg.error))
      : iconRow("var(--label-3)", ICON.link, "Liaison avec le bot…", "");
  box.innerHTML = notifState("Notifications", "Activées", "var(--green)") + linked + `
    <div class="row"><button class="row-action" id="notif-test" type="button">Tester sur ce téléphone</button></div>
    ${reg.error ? `<div class="row"><button class="row-action" id="notif-retry" type="button">Réessayer la liaison</button></div>` : ""}
    <details class="advanced">
      <summary>Code de secours</summary>
      <p class="advanced-help">Inutile d'habitude : l'appli se relie toute seule. Seulement si la liaison échoue, copie ce code dans
        <a href="${REPO_ENV_SECRETS}" target="_blank" rel="noopener">GitHub → Environments</a> → <b>DISCORD_BOT_TOKEN</b> → secret <b>WEBPUSH_SUBSCRIPTIONS</b>.</p>
      <textarea class="sub-code" id="notif-code" readonly>${esc(code)}</textarea>
      <div class="row"><button class="row-action" id="notif-copy" type="button">Copier le code</button></div>
    </details>`;
  foot.textContent = reg.ok
    ? "Tes choix ci-dessous sont envoyés au bot automatiquement. Il passe toutes les 2 h."
    : "L'appli prévient le bot qu'il doit t'écrire sur ce téléphone, avec tes choix ci-dessous.";
  if (!reg.ok && !reg.busy && !reg.error) linkDevice(sub);
  $("#notif-retry")?.addEventListener("click", () => linkDevice(sub, true));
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
    swReg.showNotification("✈️ FlyDeals", { body: "Les notifications marchent sur ce téléphone.", icon: "icons/icon-192.png", tag: "flydeals-test" })
  );
}

// ---------------------------------------------------------------- liaison avec le bot (registre du site)
const LINK_KEY = "flydeals-linked";
/** Enregistre ce telephone (et ses choix) aupres du bot. Ne renvoie que si l'adresse ou les choix ont change, ou toutes les 12 h. */
async function linkDevice(sub, force = false) {
  const subscription = sub.toJSON();
  const prefs = prefsForCode();
  const sig = JSON.stringify([subscription.endpoint, prefs]);
  let last = null;
  try { last = JSON.parse(localStorage.getItem(LINK_KEY) || "null"); } catch (_) { /* rien */ }
  if (!force && last && last.sig === sig && hoursSince(last.at) < 12) {
    state.reg = { ok: true, device: last.device };
    return renderNotif();
  }
  state.reg = { busy: true };
  try {
    const res = await fetch("api/subscribe", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ subscription, prefs }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) throw new Error(data.error || `erreur ${res.status}`);
    state.reg = { ok: true, device: data.device };
    try { localStorage.setItem(LINK_KEY, JSON.stringify({ sig, at: data.updated, device: data.device })); } catch (_) { /* rien */ }
    if (force) toast("Relié au bot");
  } catch (err) {
    state.reg = { error: navigator.onLine === false ? "hors ligne" : err.message || "réseau" };
  }
  renderNotif();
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
    toast("Échec : " + (err.message || err));
  }
  renderNotif();
}

// ---------------------------------------------------------------- demarrage
function bind() {
  document.querySelectorAll(".tabbar button").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
  $("#tiers").addEventListener("click", (e) => {
    const seg = e.target.closest("button");
    if (!seg) return;
    state.tier = seg.dataset.tier;
    renderTiers();
    renderDeals();
  });
  $("#from").addEventListener("change", (e) => { state.from = e.target.value; save(); renderTiers(); renderDeals(); });
  $("#periods").addEventListener("click", (e) => {
    const chip = e.target.closest("[data-period]");
    if (!chip) return;
    state.period = chip.dataset.period;
    renderPeriods();
    renderTiers();
    renderDeals();
  });
  $("#sort").addEventListener("change", (e) => { state.sort = e.target.value; save(); renderDeals(); });
  $("#q").addEventListener("input", (e) => { state.q = e.target.value; renderTiers(); renderDeals(); });
  $("#live-from").addEventListener("change", (e) => { state.liveFrom = e.target.value; save(); renderLive(); });
  $("#live-good").addEventListener("change", (e) => { state.liveGood = e.target.checked; save(); renderLive(); });
  document.querySelectorAll(".menu select").forEach((s) => s.addEventListener("change", syncMenus));
  const reload = (manual) => (state.mode === "train" && window.TrainDeals ? TrainDeals.load(manual) : load(manual));
  $("#refresh").addEventListener("click", () => reload(true));
  document.querySelectorAll(".status").forEach((el) => el.addEventListener("click", () => reload(true)));
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("hashchange", focusHash);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") reload(); });
  setInterval(() => { if (document.visibilityState === "visible") reload(); }, 5 * 60 * 1000);
}

restore();
state.prefs = loadPrefs();
delete state.prefs.dirty;  // ancien indicateur « code a recopier »
bind();
bindPrefs();
syncMenus();
{
  const v = new URLSearchParams(location.search).get("view");  // ex : ?view=live (raccourcis, captures)
  if (["deals", "live", "settings"].includes(v)) show(v);
}
// le mode Trains (trains.js) choisit sa vue lui-meme : ?mode=train ou dernier mode utilise
if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(console.error);
load();
