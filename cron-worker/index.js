// Minuteur fiable pour FlyDeals : Cloudflare lance le scan GitHub toutes les heures, a l'heure pile
// (les crons de GitHub Actions sautent souvent des passages, parfois 12 h d'affilee).
// Secret GH_TOKEN = jeton GitHub "fine-grained" limite au depot FlyDeals, droit "Actions: Read and write".
// Pas de route web : rien a appeler de l'exterieur, seul le cron declenche.

const URL = "https://api.github.com/repos/bribripatapim17-bot/FlyDeals/actions/workflows/scan.yml/dispatches";

export default {
  async scheduled(_event, env, ctx) {
    ctx.waitUntil(dispatch(env));
  },
};

async function dispatch(env) {
  if (!env.GH_TOKEN) throw new Error("secret GH_TOKEN absent");
  const res = await fetch(URL, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GH_TOKEN}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "flydeals-cron",
    },
    body: JSON.stringify({ ref: "main" }),
  });
  if (res.status !== 204) throw new Error(`GitHub a refuse le lancement (${res.status}) : ${(await res.text()).slice(0, 200)}`);
  console.log("scan lance");
}
