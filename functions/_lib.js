// Registre des telephones abonnes (Cloudflare KV, binding SUBS) : partage par les routes /api/*.
// Une entree = "sub:<sha256 de l'adresse push>" -> {endpoint, keys, prefs, updated}.

export const MAX_DEVICES = 50;
// Seuls les vrais services push sont acceptes (evite qu'on remplisse le registre de n'importe quoi).
const PUSH_HOSTS = [/(^|\.)push\.apple\.com$/, /^fcm\.googleapis\.com$/, /(^|\.)push\.services\.mozilla\.com$/, /\.notify\.windows\.com$/];
const TIERS = ["good", "great", "error"];
const CODE = /^[A-Z0-9]{3}$/;

export function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
  });
}

export async function sha256(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Adresse push valide d'un service connu, sinon null. */
export function cleanEndpoint(raw) {
  try {
    const url = new URL(String(raw || ""));
    if (url.protocol !== "https:" || url.href.length > 1000) return null;
    return PUSH_HOSTS.some((re) => re.test(url.hostname)) ? url.href : null;
  } catch (_) {
    return null;
  }
}

const codes = (v) => (Array.isArray(v) ? [...new Set(v.map((x) => String(x).trim().toUpperCase()).filter((x) => CODE.test(x)))].slice(0, 200).sort() : []);

const stations = (v) => (Array.isArray(v) ? [...new Set(v.map((x) => String(x).trim().slice(0, 60)).filter(Boolean))].slice(0, 200).sort() : []);

/** Meme regles que flightbot.webpush._prefs : tiers absent = regle par defaut du bot. */
export function cleanPrefs(raw) {
  const p = raw && typeof raw === "object" ? raw : {};
  const out = { dests: codes(p.dests), origins: codes(p.origins) };
  if (Array.isArray(p.tiers)) out.tiers = TIERS.filter((t) => p.tiers.includes(t));
  const t = p.trains && typeof p.trains === "object" ? p.trains : {};
  out.trains = { max: t.max === true, dests: stations(t.dests), from: typeof t.from === "string" ? t.from.trim().slice(0, 60) : "" };
  return out;
}

const KEY = /^[A-Za-z0-9_-]{8,200}$/;

/** {endpoint, keys} propre, ou null. */
export function cleanSubscription(raw) {
  const endpoint = cleanEndpoint(raw?.endpoint);
  const p256dh = raw?.keys?.p256dh;
  const auth = raw?.keys?.auth;
  if (!endpoint || !KEY.test(p256dh || "") || !KEY.test(auth || "")) return null;
  return { endpoint, keys: { p256dh, auth } };
}

/** Comparaison a temps constant (cle du bot). */
export function sameSecret(a, b) {
  if (!a || !b || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}
