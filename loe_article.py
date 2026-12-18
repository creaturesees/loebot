"""Аварійні відключення як стаття Telegram (Rich Message, Bot API 10.1+).

Тестовий режим: надсилає два варіанти лише в приватний чат (CHAT_ID):
  A — Rich Markdown з таблицями по населених пунктах;
  B — Rich HTML, де кожен населений пункт у розгортному блоці <details>.
"""
import html
import json
import os
import sys
from collections import defaultdict
from datetime import datetime

import requests

import loe_accidents as acc

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
CHAT_IDS = [c.strip() for c in os.environ.get("CHAT_ID", "").split(",") if c.strip()]
LIMIT = 32000  # ліміт Telegram — 32 768 символів, лишаємо запас

KIND = {
    "emergency": "Аварійне",
    "possible": "Можливе аварійне",
    "gav": "ГАВ",
    "sgav": "СГАВ",
}


def hm(iso, today):
    t = datetime.fromisoformat(iso).astimezone(acc.KYIV)
    return t.strftime("%H:%M") if t.date() == today else t.strftime("%H:%M %d.%m")


def load_rows():
    with open(acc.OUT_FILE, encoding="utf-8") as f:
        rows = json.load(f)["rows"]
    rows = [r for r in rows if r["kind"] in acc.NOTIFY_KINDS
            and (not acc.CHANNEL_CITIES or r["city"] in acc.CHANNEL_CITIES)]
    by_city = defaultdict(list)
    for r in rows:
        by_city[r["city"]].append(r)
    # спершу Львів, далі — за кількістю адрес
    return sorted(by_city.items(), key=lambda kv: (kv[0] != "Львів", -len(kv[1]), kv[0]))


def md_cell(s):
    return str(s).replace("|", "\\|").replace("\n", " ").strip() or "—"


TOTAL = {"addr": 0, "cities": 0}


DOT = {"emergency": "🔴", "possible": "🟠", "gav": "🟤", "sgav": "🟤"}


def compress_houses(houses):
    """1, 2, 3, 5, 7-А → 1–3, 5, 7-А (поспіль ідучі цілі номери стискаються)."""
    out, run = [], []

    def flush():
        if len(run) >= 3:
            out.append(f"{run[0]}–{run[-1]}")
        else:
            out.extend(str(x) for x in run)
        run.clear()

    for h in houses:
        h = h.strip()
        if h.isdigit() and run and int(h) == run[-1] + 1:
            run.append(int(h))
            continue
        flush()
        if h.isdigit():
            run.append(int(h))
        else:
            out.append(h)
    flush()
    return ", ".join(out)


def build_markdown(cities, now, part=None):
    today = now.date()
    out = ["# ⚠️ Аварійні відключення",
           f"*станом на {now.strftime('%H:%M %d.%m.%Y')}*"]
    if part:
        out.append(f"***Частина {part[0]} з {part[1]}***")
    out += ["", f"**{TOTAL['addr']}** адрес у **{TOTAL['cities']}** населених пунктах · 🔴 аварійне · 🟠 можливе", ""]
    for city, rows in cities:
        out += [f"## {city} · {len(rows)}", "",
                "| Вулиця | Будинки | Час |",
                "|---|---|---|"]
        for r in sorted(rows, key=lambda r: r["street"]):
            t = hm(r["from"], today) + "–" + (hm(r["to"], today) if r.get("to") else "?")
            out.append(f"| {DOT.get(r['kind'], '⚪')} **{md_cell(r['street'])}** | {md_cell(compress_houses(r['houses']))} | {t} |")
        out.append("")
    out += ["---", "🆘 @lvivsosoutage", "⚡️ @lvivpoweroutage"]
    return "\n".join(out)


def build_html(cities, now, part=None):
    today = now.date()
    e = html.escape
    out = ["<h1>⚠️ Аварійні відключення</h1>",
           f"<p><i>станом на {now.strftime('%H:%M %d.%m.%Y')}</i></p>"]
    if part:
        out.append(f"<p><b><i><u>Частина {part[0]} з {part[1]}</u></i></b></p>")
    out.append(f"<p><b>{TOTAL['addr']}</b> адрес у <b>{TOTAL['cities']}</b> населених пунктах</p>")
    for i, (city, rows) in enumerate(cities):
        trs = []
        for r in sorted(rows, key=lambda r: r["street"]):
            kind = e(KIND.get(r["kind"], r["kind"]))
            if r.get("comment"):
                kind += f"<br><i>{e(r['comment'][:40])}</i>"
            trs.append(f"<tr><td><b>{e(r['street'])}</b></td><td>{e(', '.join(r['houses']))}</td><td>{kind}</td>"
                       f"<td>{hm(r['from'], today)}</td><td>{hm(r['to'], today) if r.get('to') else '—'}</td></tr>")
        open_attr = " open" if i == 0 else ""
        out.append(f"<details{open_attr}><summary>{e(city)} · {len(rows)}</summary>"
                   "<table><tr><th>Вулиця</th><th>Будинки</th><th>Тип</th><th>Вимкнено</th><th>Увімкнуть</th></tr>"
                   + "".join(trs) + "</table></details>")
    out += ["<hr>", "<p>🆘 @lvivsosoutage<br>⚡️ @lvivpoweroutage</p>"]
    return "\n".join(out)


def split_by_city(cities, builder, now):
    """Кілька статей, якщо одна не влазить у ліміт."""
    TOTAL.update(addr=sum(len(v) for _, v in cities), cities=len(cities))
    parts, cur = [], []
    for c in cities:
        if cur and len(builder(cur + [c], now, (99, 99))) > LIMIT:
            parts.append(cur)
            cur = []
        cur.append(c)
    if cur:
        parts.append(cur)
    n = len(parts)
    return [builder(p, now, (i, n) if n > 1 else None) for i, p in enumerate(parts, 1)]


def send(kind, text):
    ok = True
    for chat in CHAT_IDS:
        r = requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendRichMessage",
                          json={"chat_id": chat, "rich_message": {kind: text}}, timeout=60)
        print(f"sendRichMessage ({kind}, {len(text)} символів) → чат №{CHAT_IDS.index(chat) + 1}: {r.status_code} {r.text[:120]}")
        ok = ok and r.ok
    return ok


def note(text):
    for chat in CHAT_IDS:
        requests.post(f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage", json={"chat_id": chat, "text": text}, timeout=30)


def main():
    if not BOT_TOKEN or not CHAT_IDS:
        sys.exit("Немає BOT_TOKEN або CHAT_ID")
    now = datetime.now(acc.KYIV)
    cities = load_rows()
    print(f"Населених пунктів: {len(cities)}, адрес: {sum(len(v) for _, v in cities)}")
    variant = os.environ.get("ARTICLE_VARIANT", "both").lower()
    ok_a = ok_b = False
    if variant == "a":
        note("🧪 Тест: аварійні статтею (варіант A)")
    if variant in ("both", "a"):
        if variant == "both":
            note("🧪 Варіант A — Markdown із таблицями:")
        ok_a = all(send("markdown", t) for t in split_by_city(cities, build_markdown, now))
    if variant in ("both", "b"):
        if variant == "both":
            note("🧪 Варіант B — розгортні блоки по населених пунктах:")
        ok_b = all(send("html", t) for t in split_by_city(cities, build_html, now))
    print("A:", "ok" if ok_a else "помилка", "| B:", "ok" if ok_b else "помилка")
    if not (ok_a or ok_b):
        sys.exit(1)


if __name__ == "__main__":
    main()
