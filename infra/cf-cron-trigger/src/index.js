/**
 * Cloudflare Worker Cron Trigger (free tier) that dispatches GitHub Actions
 * paper-orb.yml at 09:15 IST (03:45 UTC) Mon-Fri.
 */
async function triggerWorkflow(env) {
  const url = `https://api.github.com/repos/${env.GITHUB_OWNER}/${env.GITHUB_REPO}/actions/workflows/${env.WORKFLOW_FILE}/dispatches`;
  const resp = await fetch(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "nse-paper-orb-cf-cron/1.0",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      ref: env.GITHUB_REF || "main",
      inputs: { once: "false" },
    }),
  });
  return { ok: resp.ok, status: resp.status, text: await resp.text() };
}

export default {
  async scheduled(_event, env, ctx) {
    ctx.waitUntil(triggerWorkflow(env));
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/health") {
      return Response.json({ ok: true, cron: "45 3 * * 1-5 (09:15 IST Mon-Fri)" });
    }
    return Response.json({ ok: true, message: "Use Cloudflare Cron Trigger or /health" });
  },
};
