// External timer for the data workflows.
//
// GitHub's own scheduler is best-effort: it can start a scheduled workflow hours late or skip it. This Worker runs on
// Cloudflare's cron triggers, which fire on time, and does one thing: it asks GitHub to start a workflow, exactly as
// a person pressing "Run workflow" would. Four times a day it also looks at the live site and raises an alarm when the
// data has not been updated, whatever the reason. It writes no data and serves no pages.
//
// Settings (see scheduler/README.md):
//   GITHUB_REPOSITORY  "owner/name" of the repository, set at deploy time
//   GITHUB_TOKEN       secret: a fine-grained token for that one repository with "Actions: read and write" and
//                      "Issues: read and write" (for the alarm)
//   MANIFEST_URL, MAX_AGE_HOURS   what the alarm reads, and the age at which it speaks up
//   ALARM_WEBHOOK_URL  optional secret: an address that receives the alarm too (Slack, Discord or ntfy), so that it
//                      still arrives when the GitHub token has expired

/** Which workflow each cron trigger starts. The cron strings must match wrangler.toml exactly (a test checks this). */
export const PLAN = {
  // notice check every two hours, never in the hours of the full update (which reads the same feeds)
  '47 */2 * * *': { workflow: 'check-notices.yml', inputs: {} },
  // daily full update: always rebuilds and deploys
  '17 5 * * *': { workflow: 'update-data.yml', inputs: {} },
  // the other three six-hourly updates: deploy only when something changed
  '17 11,17,23 * * *': { workflow: 'update-data.yml', inputs: { only_if_changed: 'true' } },
};

/** The alarm: four times a day, at times when nothing is being started. */
export const ALARM_CRON = '33 */6 * * *';
export const ALARM_TITLE = '[alarm] The live site is not being updated';

export function planFor(cron) { return PLAN[cron] ?? null; }

const githubHeaders = (env) => ({
  authorization: `Bearer ${env.GITHUB_TOKEN}`,
  accept: 'application/vnd.github+json',
  'x-github-api-version': '2022-11-28',
  'user-agent': 'workflow-timer',
  'content-type': 'application/json',
});

/** Start one workflow on the main branch. Resolves to the HTTP status; throws after two failed attempts. */
export async function dispatch(env, plan, fetchImpl = fetch) {
  if (!env.GITHUB_TOKEN || !env.GITHUB_REPOSITORY) throw new Error('scheduler is not configured: GITHUB_TOKEN or GITHUB_REPOSITORY is missing');
  const url = `https://api.github.com/repos/${env.GITHUB_REPOSITORY}/actions/workflows/${plan.workflow}/dispatches`;
  let last = '';
  for (let attempt = 1; attempt <= 2; attempt++) {
    const res = await fetchImpl(url, {
      method: 'POST',
      headers: githubHeaders(env),
      body: JSON.stringify({ ref: 'main', inputs: plan.inputs }),
    });
    if (res.status === 204) return res.status;
    last = `${res.status} ${(await res.text()).slice(0, 200)}`;
    // a wrong or expired token will not start working on a second try
    if (res.status === 401 || res.status === 403 || res.status === 404 || res.status === 422) break;
  }
  throw new Error(`GitHub did not start ${plan.workflow}: ${last}`);
}

/** What is wrong with the live data, in one sentence, or null when it is fresh. */
export async function staleness(env, now = Date.now(), fetchImpl = fetch) {
  const limit = Number(env.MAX_AGE_HOURS) || 36;
  let why = '';
  for (let attempt = 1; attempt <= 2; attempt++) {
    try {
      const res = await fetchImpl(env.MANIFEST_URL, { headers: { 'user-agent': 'workflow-timer' }, cf: { cacheTtl: 0 } });
      if (!res.ok) { why = `The data index answered with status ${res.status}.`; continue; }
      const at = Date.parse((await res.json()).generated_at);
      if (!Number.isFinite(at)) return 'The data index does not say when it was written.';
      const hours = (now - at) / 3600000;
      return hours > limit ? `The data on the live site is ${Math.round(hours)} hours old (limit ${limit}). It was last written ${new Date(at).toISOString()}.` : null;
    } catch (e) { why = `The data index could not be read: ${String(e.message ?? e).slice(0, 200)}`; }
  }
  return why;
}

/** Tell a person: one GitHub issue (GitHub emails the owner), and the optional webhook. One issue stays open; it is not
 *  repeated while open. Returns where the alarm arrived; throws when it arrived nowhere. */
export async function raiseAlarm(env, problem, fetchImpl = fetch) {
  const body = `${problem}\n\nVisitors still see the last good data. Likely causes: the scheduled workflows are switched off, the GitHub Actions minutes of the month are used up, or updates keep failing. Look at the Actions tab first, then start "Update data and deploy" by hand.\n\nRaised by the timer on Cloudflare (scheduler/). Close this issue once the site is fresh again.`;
  const sent = []; const failed = [];
  if (env.GITHUB_TOKEN && env.GITHUB_REPOSITORY) {
    const api = `https://api.github.com/repos/${env.GITHUB_REPOSITORY}/issues`;
    const list = await fetchImpl(`${api}?state=open&per_page=100`, { headers: githubHeaders(env) });
    const open = list.ok ? await list.json() : [];
    if (open.some((i) => i.title === ALARM_TITLE)) return ['already open'];
    const res = await fetchImpl(api, { method: 'POST', headers: githubHeaders(env), body: JSON.stringify({ title: ALARM_TITLE, body }) });
    if (res.status === 201) sent.push('github'); else failed.push(`GitHub ${res.status}`);
  } else failed.push('GitHub: not configured');
  if (env.ALARM_WEBHOOK_URL) {
    const text = `${ALARM_TITLE}: ${problem}`;
    const res = await fetchImpl(env.ALARM_WEBHOOK_URL, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ text, content: text }) });
    if (res.ok) sent.push('webhook'); else failed.push(`webhook ${res.status}`);
  }
  if (!sent.length) throw new Error(`the alarm could not be delivered (${failed.join('; ')}): ${problem}`);
  return sent;
}

export async function checkLiveSite(env, now = Date.now(), fetchImpl = fetch) {
  const problem = await staleness(env, now, fetchImpl);
  if (!problem) return 'fresh';
  return `alarm (${(await raiseAlarm(env, problem, fetchImpl)).join(', ')}): ${problem}`;
}

export default {
  async scheduled(event, env, ctx) {
    if (event.cron === ALARM_CRON) { ctx.waitUntil(checkLiveSite(env).then((r) => console.log(JSON.stringify({ check: 'live-site', result: r })))); return; }
    const plan = planFor(event.cron);
    if (!plan) { console.error(`no workflow is planned for cron "${event.cron}"`); return; }
    ctx.waitUntil(dispatch(env, plan).then(() => console.log(`started ${plan.workflow} ${JSON.stringify(plan.inputs)}`)));
  },
  // The Worker has no public address (workers_dev is off and it has no route). This is only a safe default.
  async fetch() { return new Response('Not found', { status: 404 }); },
};
