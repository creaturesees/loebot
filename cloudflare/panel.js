// loepanel — приватна адмінка графіків.
// Бере файли сайту з репозиторію creaturesees/loebot (гілка main) і віддає їх.
// Доступ закриває Cloudflare Access (вмикається в налаштуваннях Worker'а), тут логіну немає.
// Змінних і секретів не потрібно.

const RAW = "https://raw.githubusercontent.com/creaturesees/loebot/main/";

// Лише ці файли можна відкрити через панель.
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

export default {
  async fetch(request) {
    const url = new URL(request.url);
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
  },
};
