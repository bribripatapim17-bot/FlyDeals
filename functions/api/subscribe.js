// POST /api/subscribe   {subscription, prefs}  : l'appli enregistre (ou met a jour) ce telephone.
// DELETE /api/subscribe {endpoint}             : l'appli se desabonne.
import { MAX_DEVICES, cleanEndpoint, cleanPrefs, cleanSubscription, json, sha256 } from "../_lib.js";

async function body(request) {
  if ((request.headers.get("content-length") || 0) > 8000) return null;
  try {
    return await request.json();
  } catch (_) {
    return null;
  }
}

export async function onRequestPost({ request, env }) {
  if (!env.SUBS) return json({ ok: false, error: "registre non configuré" }, 503);
  const data = await body(request);
  const sub = cleanSubscription(data?.subscription);
  if (!sub) return json({ ok: false, error: "abonnement invalide" }, 400);
  const key = `sub:${await sha256(sub.endpoint)}`;
  if (!(await env.SUBS.get(key))) {
    const { keys } = await env.SUBS.list({ prefix: "sub:", limit: MAX_DEVICES + 1 });
    if (keys.length >= MAX_DEVICES) return json({ ok: false, error: "trop d'appareils enregistrés" }, 429);
  }
  const entry = { ...sub, prefs: cleanPrefs(data?.prefs), updated: new Date().toISOString() };
  await env.SUBS.put(key, JSON.stringify(entry));
  return json({ ok: true, device: "…" + sub.endpoint.replace(/\/$/, "").slice(-6), updated: entry.updated });
}

export async function onRequestDelete({ request, env }) {
  if (!env.SUBS) return json({ ok: false, error: "registre non configuré" }, 503);
  const endpoint = cleanEndpoint((await body(request))?.endpoint);
  if (!endpoint) return json({ ok: false, error: "adresse invalide" }, 400);
  await env.SUBS.delete(`sub:${await sha256(endpoint)}`);
  return json({ ok: true });
}
