// 毎日の実行（本番と開発）を workflow_dispatch で動かす（#325）。
// GitHub Actions の schedule は、公開リポジトリに 60 日動きがないと止まり、開始も数時間遅れることがあるので、Cloudflare の Cron Trigger から動かす。
// トークンの期限が近いと、token-expiry.yml を動かして「トークンを作り直す」Issue を作らせる（PAT に Issues の権限を持たせないため）。

export const DAILY = ["master-adventure.yml", "develop-adventure.yml"];
export const EXPIRY_WORKFLOW = "token-expiry.yml";
export const WARN_DAYS = 30;

const DAY = 24 * 60 * 60 * 1000;

// 応答ヘッダー GitHub-Authentication-Token-Expiration（例: "2027-11-29 07:17:00 UTC" / "2027-11-29 07:17:00 +0900"）
const EXPIRATION = /^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2}) (UTC|[+-]\d{2}:?\d{2})$/;

/** 期限の文字列を Date に。読めなければ null。 */
export function parseExpiration(value) {
  const match = EXPIRATION.exec((value ?? "").trim());
  if (!match) return null;
  const [, day, time, zone] = match;
  const offset = zone === "UTC" ? "Z" : zone.replace(/^([+-]\d{2}):?(\d{2})$/, "$1:$2");
  const date = new Date(`${day}T${time}${offset}`);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** 期限までの残りの日数（切り捨て。過ぎていれば負）。 */
export function daysLeft(expiration, now) {
  return Math.floor((expiration.getTime() - now.getTime()) / DAY);
}

async function dispatch(env, workflow, inputs) {
  const response = await fetch(`https://api.github.com/repos/${env.REPOSITORY}/actions/workflows/${workflow}/dispatches`, {
    method: "POST",
    headers: {
      Accept: "application/vnd.github+json",
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      "Content-Type": "application/json",
      "User-Agent": "warriors-road-scheduler",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    body: JSON.stringify(inputs ? { ref: env.REF, inputs } : { ref: env.REF }),
  });
  if (!response.ok) {
    const text = (await response.text()).replace(/\s+/g, " ").trim().slice(0, 300);
    throw new Error(`${workflow} を動かせませんでした: HTTP ${response.status} ${text}`);
  }
  return response.headers.get("github-authentication-token-expiration");
}

/** 毎日の実行を動かし、トークンの期限が近ければ token-expiry.yml も動かす。どれかが失敗したら、最後に例外を投げる（Worker の失敗として記録される）。 */
export async function run(env, now = new Date()) {
  const errors = [];
  let expiration = null;
  // 片方が失敗しても、もう片方は動かす
  for (const workflow of DAILY) {
    try {
      expiration = (await dispatch(env, workflow)) ?? expiration;
      console.log(`${workflow} を動かしました`);
    } catch (e) {
      errors.push(e);
      console.error(e.message);
    }
  }

  const expires = parseExpiration(expiration);
  if (expires) {
    const days = daysLeft(expires, now);
    console.log(`トークンの期限: ${expiration}（残り ${days} 日）`);
    if (days < WARN_DAYS) {
      try {
        await dispatch(env, EXPIRY_WORKFLOW, { days: String(days), expires: expiration });
        console.log(`${EXPIRY_WORKFLOW} を動かしました`);
      } catch (e) {
        errors.push(e);
        console.error(e.message);
      }
    }
  } else if (expiration) {
    console.warn(`トークンの期限を読めませんでした: ${expiration}`);
  }

  if (errors.length) {
    throw new AggregateError(errors, errors.map((e) => e.message).join(" / "));
  }
}
