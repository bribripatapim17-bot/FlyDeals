// Reserve au bot (en-tete Authorization: Bearer <SUBS_READ_KEY>, secret du projet Cloudflare Pages).
// GET    /api/subscriptions            : tous les telephones enregistres.
// DELETE /api/subscriptions?id=<hash>  : retire un abonnement expire (404/410 du service push).
import { json, sameSecret } from "../_lib.js";

function authorized(request, env) {
  const header = request.headers.get("authorization") || "";
  return sameSecret(header.replace(/^Bearer\s+/i, ""), env.SUBS_READ_KEY || "");
}

export async function onRequestGet({ request, env }) {
  if (!env.SUBS || !env.SUBS_READ_KEY) return json({ ok: false, error: "registre non configuré" }, 503);
  if (!authorized(request, env)) return json({ ok: false, error: "accès refusé" }, 401);
  const out = [];
  let cursor;
  do {
    const page = await env.SUBS.list({ prefix: "sub:", cursor });
    for (const { name } of page.keys) {
      const value = await env.SUBS.get(name, "json");
      if (value) out.push({ id: name.slice(4), ...value });
    }
    cursor = page.list_complete ? undefined : page.cursor;
  } while (cursor);
  return json({ ok: true, subscriptions: out });
}

export async function onRequestDelete({ request, env }) {
  if (!env.SUBS || !env.SUBS_READ_KEY) return json({ ok: false, error: "registre non configuré" }, 503);
  if (!authorized(request, env)) return json({ ok: false, error: "accès refusé" }, 401);
  const id = new URL(request.url).searchParams.get("id") || "";
  if (!/^[0-9a-f]{64}$/.test(id)) return json({ ok: false, error: "id invalide" }, 400);
  await env.SUBS.delete(`sub:${id}`);
  return json({ ok: true });
}
