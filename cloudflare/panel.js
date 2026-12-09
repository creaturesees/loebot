// loepanel — приватна адмінка графіків.
// 1) Віддає файли сайту з репозиторію creaturesees/loebot (гілка main).
// 2) /api/settings — читає й змінює налаштування бота (змінні GitHub Actions).
//
// Доступ закриває Cloudflare Access (вмикається в налаштуваннях Worker'а).
// API додатково перевіряє ctx.access: без входу через Access зміни заборонені,
// навіть якщо Access колись вимкнуть.
//
// Секрет: GH_TOKEN — fine-grained токен лише на репозиторій loebot з правом
// "Variables: Read and write". Без нього сайт працює, а налаштування — ні.

const REPO = "creaturesees/loebot";
const RAW = `https://raw.githubusercontent.com/${REPO}/main/`;

// ---------- налаштування бота ----------
const SETTINGS = {
  gpv: { variable: "GPV_TARGET", fallback: "both", values: ["both", "channel", "bot", "off"] },
  discord: { variable: "DISCORD_MODE", fallback: "ping", values: ["ping", "noping", "off"] },
  sos: { variable: "ACC_MODE", fallback: "on", values: ["on", "off"] },
};
const LOG_VAR = "PANEL_LAST_CHANGE";

const GH = env => ({
  "Authorization": `Bearer ${env.GH_TOKEN}`,
  "Accept": "application/vnd.github+json",
  "X-GitHub-Api-Version": "2022-11-28",
  "User-Agent": "loepanel",
});

async function getVar(env, name) {
  const r = await fetch(`https://api.github.com/repos/${REPO}/actions/variables/${name}`, { headers: GH(env) });
  if (r.status === 404) return null;
  if (!r.ok) throw new Error(`GitHub ${r.status}`);
  return (await r.json()).value;
}

async function setVar(env, name, value) {
  let r = await fetch(`https://api.github.com/repos/${REPO}/actions/variables/${name}`, {
    method: "PATCH", headers: GH(env), body: JSON.stringify({ name, value }),
  });
  if (r.status === 404) {
    r = await fetch(`https://api.github.com/repos/${REPO}/actions/variables`, {
      method: "POST", headers: GH(env), body: JSON.stringify({ name, value }),
    });
  }
  if (!r.ok) throw new Error(`GitHub ${r.status}`);
}

async function readState(env) {
  const names = [...Object.values(SETTINGS).map(s => s.variable), LOG_VAR];
  const vals = await Promise.all(names.map(n => getVar(env, n)));
  const state = {};
  Object.entries(SETTINGS).forEach(([k, s], i) => {
    const v = (vals[i] || "").trim().toLowerCase();
    state[k] = s.values.includes(v) ? v : s.fallback;
  });
  let last = null;
  try { last = JSON.parse(vals[names.length - 1] || "null"); } catch { /* старий формат */ }
  return { state, last };
}

const json = (data, status = 200) => new Response(JSON.stringify(data), {
  status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store", "x-robots-tag": "noindex" },
});

async function api(request, env, ctx, url) {
  // Без підтвердженого входу через Access — нічого не робимо.
  if (!ctx || !ctx.access) return json({ error: "Потрібен вхід через Cloudflare Access" }, 403);
  const identity = await ctx.access.getIdentity().catch(() => null);
  const who = (identity && identity.email) || "невідомо";
  if (!env.GH_TOKEN) return json({ error: "У loepanel не додано секрет GH_TOKEN", me: who }, 503);

  if (request.method === "GET") {
    return json({ ...(await readState(env)), me: who });
  }
  if (request.method !== "POST") return json({ error: "method not allowed" }, 405);

  // Захист від запитів з чужих сайтів: лише JSON з нашої ж сторінки.
  if (request.headers.get("origin") !== url.origin) return json({ error: "Чужий Origin" }, 403);
  if (request.headers.get("x-loe-panel") !== "1") return json({ error: "Немає заголовка панелі" }, 403);
  if (!(request.headers.get("content-type") || "").startsWith("application/json")) return json({ error: "Очікую JSON" }, 415);

  let body;
  try { body = await request.json(); } catch { return json({ error: "Некоректний JSON" }, 400); }
  const s = SETTINGS[body && body.key];
  if (!s || !s.values.includes(body.value)) return json({ error: "Невідоме налаштування" }, 400);

  const before = await readState(env);
  const from = before.state[body.key];
  if (from !== body.value) {
    await setVar(env, s.variable, body.value);
    const entry = { who, at: new Date().toISOString(), key: body.key, from, to: body.value };
    await setVar(env, LOG_VAR, JSON.stringify(entry));
    console.log(`Налаштування ${body.key}: ${from} → ${body.value} (${who})`);
  }
  return json({ ...(await readState(env)), me: who });
}

// ---------- файли сайту ----------
const DATA = ["accidents.json", "history.csv", "status.json", "acc_status.json"];
const TYPES = {
  html: "text/html; charset=utf-8",
  json: "application/json; charset=utf-8",
  csv: "text/csv; charset=utf-8",
  png: "image/png",
  ico: "image/x-icon",
  ttf: "font/ttf",
};

function allowed(path) {
  if (path === "index.html" || DATA.includes(path)) return true;
  return /^assets\/[\w.-]+\.(png|ico|ttf)$/.test(path);
}

async function file(request, url) {
  if (request.method !== "GET" && request.method !== "HEAD") {
    return new Response("method not allowed", { status: 405 });
  }
  let path = decodeURIComponent(url.pathname).replace(/^\/+/, "");
  if (path === "") path = "index.html";
  if (!allowed(path)) return new Response("not found", { status: 404 });

  const isData = DATA.includes(path) || path === "index.html";
  // Дані й сторінку беремо щохвилини свіжими, шрифти й картинки кешуємо на добу.
  const bust = isData ? `?m=${Math.floor(Date.now() / 60000)}` : "";
  const r = await fetch(RAW + path + bust, {
    cf: { cacheTtl: isData ? 30 : 86400, cacheEverything: true },
  });
  if (!r.ok) return new Response("not found", { status: r.status === 404 ? 404 : 502 });

  const ext = path.split(".").pop();
  return new Response(request.method === "HEAD" ? null : r.body, {
    headers: {
      "content-type": TYPES[ext] || "application/octet-stream",
      "cache-control": isData ? "no-store" : "public, max-age=86400",
      "x-robots-tag": "noindex, nofollow",
      "x-content-type-options": "nosniff",
      "referrer-policy": "no-referrer",
    },
  });
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname === "/api/settings") {
      try { return await api(request, env, ctx, url); }
      catch (e) { console.log("api:", e.message); return json({ error: e.message }, 502); }
    }
    return file(request, url);
  },
};
