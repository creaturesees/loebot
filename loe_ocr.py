import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile

import requests
from PIL import Image

BASE = "https://api.loe.lviv.ua"
TG_CHANNEL = os.environ.get("LOE_TG_CHANNEL", "lvivoblenergo")
TG_POSTS = 5
VERSION = 7
VARIANTS = [(2160, 150), (1620, 150), (2160, 130), (2700, 150), (1080, 150), (1620, 130)]
STATE = "last_images.json"
GROUPS = [f"{a}.{b}" for a in range(1, 7) for b in (1, 2)]
RE_LABEL = re.compile(r"^\s*([1-6])[.,]?\s?([12])\s*$")
RE_IV = re.compile(r"(\d{1,2}[:.]\d{2})\s*по\s*(\d{1,2}[:.]\d{2})")
RE_DATE = re.compile(r"(\d{2})[.,](\d{2})[.,](20\d{2})")
RE_UPD = re.compile(r"станом\s+на\s+(\d{1,2}[:.]\d{2})\s+(\d{2})[.,](\d{2})[.,](20\d{2})")


def ensure_tesseract():
    if shutil.which("tesseract") and "ukr" in langs():
        return True
    if not shutil.which("apt-get"):
        return False
    print("OCR: встановлюю tesseract")
    sudo = ["sudo"] if shutil.which("sudo") and os.geteuid() != 0 else []
    cmd = sudo + ["apt-get", "install", "-y", "-qq", "tesseract-ocr", "tesseract-ocr-ukr"]
    if subprocess.run(cmd, capture_output=True).returncode != 0:
        subprocess.run(sudo + ["apt-get", "update", "-qq"], capture_output=True)
        subprocess.run(cmd, capture_output=True)
    return bool(shutil.which("tesseract")) and "ukr" in langs()


def langs():
    try:
        args = ["tesseract", "--list-langs"]
        if os.environ.get("TESSDATA_DIR"):
            args += ["--tessdata-dir", os.environ["TESSDATA_DIR"]]
        out = subprocess.run(args, capture_output=True, text=True).stdout
        return out.split()
    except OSError:
        return []


def ocr(img, psm=6):
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        img.save(f.name)
        path = f.name
    try:
        args = ["tesseract", path, "-", "-l", "ukr", "--psm", str(psm)]
        if os.environ.get("TESSDATA_DIR"):
            args += ["--tessdata-dir", os.environ["TESSDATA_DIR"]]
        return subprocess.run(args, capture_output=True, text=True, timeout=60).stdout
    finally:
        os.unlink(path)


def norm_time(t):
    h, m = re.split(r"[:.]", t)
    h, m = int(h), int(m)
    if not (0 <= h <= 24 and m in (0, 30) and (h < 24 or m == 0)):
        raise ValueError(t)
    return f"{h:02d}:{m:02d}"


RE_LABEL = re.compile(r"^\s*([1-6])\s*[.,]\s*([12])\s*$")


def parse_by_labels(text, side):
    """Картки за підписами груп (1.1, 2.1 …): працює й тоді, коли в групи немає відключень
    і в її картці немає тексту «Електроенергії немає»."""
    cards, order = {}, []
    cur = None
    for line in text.splitlines():
        m = RE_LABEL.match(line)
        if m and m.group(2) == side:
            cur = f"{m.group(1)}.{side}"
            if cur in cards:
                raise ValueError(f"двічі {cur}")
            cards[cur] = {"off": False, "iv": []}
            order.append(int(m.group(1)))
            continue
        if cur is None:
            continue
        if re.search(r"ектро\s?ен|енергі|лектро", line):
            cards[cur]["off"] = cards[cur]["off"] or "нема" in line
        for a, b in RE_IV.findall(line):
            a, b = norm_time(a), norm_time(b)
            if a >= b and b != "24:00":
                raise ValueError(f"{a}–{b}")
            cards[cur]["iv"].append([a, b])
    if order != [1, 2, 3, 4, 5, 6]:
        raise ValueError(f"підписи груп {order}")
    groups = {}
    for g, c in cards.items():
        if c["off"] and not c["iv"]:
            raise ValueError(f"{g}: «немає», але без годин")
        groups[g] = c["iv"]
    return groups


def parse_column(text, side):
    try:
        return parse_by_labels(text, side)
    except ValueError as e:
        label_err = e
    cards = []
    for line in text.splitlines():
        if re.search(r"ектро\s?ен|енергі|лектро", line):
            cards.append({"off": "нема" in line, "iv": []})
            continue
        if not cards:
            continue
        for a, b in RE_IV.findall(line):
            a, b = norm_time(a), norm_time(b)
            if a >= b and b != "24:00":
                raise ValueError(f"{a}–{b}")
            cards[-1]["iv"].append([a, b])
    if len(cards) != 6:
        raise ValueError(f"карток {len(cards)} з 6, за підписами: {label_err} (колонка {side}: " + " | ".join(x for x in text.splitlines() if x.strip())[:400] + ")")
    groups = {}
    for n, c in enumerate(cards, 1):
        g = f"{n}.{side}"
        if c["off"] != bool(c["iv"]):
            raise ValueError(f"{g}: не збігається «немає» і години")
        groups[g] = c["iv"]
    return groups


def read_variant(gray, width, threshold):
    w, h = gray.size
    k = width / w
    im = gray.resize((width, round(h * k)), Image.LANCZOS).point(lambda v: 255 if v > threshold else 0)
    w, h = im.size
    head = ocr(im.crop((0, 0, w, int(h * 0.12))))
    foot = ocr(im.crop((0, int(h * 0.88), w, h)))
    left, right = ocr(im.crop((0, 0, w // 2, h))), ocr(im.crop((w // 2, 0, w, h)))
    try:
        groups = {}
        groups.update(parse_column(left, "1"))
        groups.update(parse_column(right, "2"))
        if sorted(groups) != sorted(GROUPS):
            raise ValueError(f"розпізнано груп {len(groups)} з 12")
    except ValueError:
        raise
    d = RE_DATE.search(head)
    u = RE_UPD.search(foot.replace("\n", " "))
    if not d or not u:
        raise ValueError("не знайдено дату або «станом на»")
    uh, um = map(int, re.split(r"[:.]", u.group(1)))
    if not (0 <= uh < 24 and 0 <= um < 60):
        raise ValueError("неправильний час «станом на»")
    return {"kind": "schedule", "date": f"{d.group(1)}.{d.group(2)}.{d.group(3)}",
            "updated": f"{uh:02d}:{um:02d} {u.group(2)}.{u.group(3)}.{u.group(4)}",
            "groups": {g: groups[g] for g in GROUPS}, "source": "image"}


def read_image(data):
    gray = Image.open(io.BytesIO(data)).convert("L")
    if gray.width > gray.height:
        raise ValueError("горизонтальна картинка, очікую мобільну")
    ok, errors = [], []
    for width, threshold in VARIANTS:
        try:
            ok.append(read_variant(gray, width, threshold))
        except ValueError as e:
            errors.append(f"{width}/{threshold}: {e}")
        if len(ok) >= 2:
            break
    if len(ok) < 2:
        raise ValueError("мало вдалих прочитань: " + "; ".join(errors)[:300])
    if ok[0] != ok[1]:
        raise ValueError("прочитання не збіглися")
    return ok[0]


def image_urls(items):
    urls = []
    for it in items:
        if not isinstance(it, dict) or it.get("children"):
            continue
        for key in ("slug", "imageUrl"):
            v = (it.get(key) or "").strip()
            if v and re.search(r"\.(png|jpe?g|webp)(\?|$)", v, re.I):
                url = v if v.startswith("http") else BASE + "/" + v.lstrip("/")
                if url not in urls:
                    urls.append(url)
    return urls


def telegram_image_urls():
    try:
        r = requests.get(f"https://t.me/s/{TG_CHANNEL}", headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        r.raise_for_status()
    except Exception as e:
        print(f"OCR: канал @{TG_CHANNEL} недоступний: {e}")
        return []
    posts = re.split(r'(?=<div class="tgme_widget_message_wrap)', r.text)
    urls = []
    for post in posts[-TG_POSTS:]:
        for u in re.findall(r"tgme_widget_message_photo_wrap[^>]*background-image:url\('([^']+)'\)", post):
            if u not in urls:
                urls.append(u)
    print(f"OCR: у каналі @{TG_CHANNEL} картинок в останніх постах: {len(urls)}")
    return urls


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(st):
    keep = dict(list(st.items())[-30:])
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(keep, f, ensure_ascii=False, indent=1)


def new_image_schedules(items, headers):
    st = load_state()
    found, changed = [], False
    for url in image_urls(items) + telegram_image_urls():
        try:
            r = requests.get(url, headers=headers, timeout=60)
            r.raise_for_status()
        except Exception as e:
            print(f"OCR: не завантажено {url}: {e}")
            continue
        h = hashlib.sha256(r.content).hexdigest()
        if h in st and st[h].get("v") == VERSION:
            continue
        changed = True
        if not ensure_tesseract():
            print("OCR: tesseract недоступний")
            return found
        try:
            s = read_image(r.content)
            st[h] = {"url": url[:200], "date": s["date"], "updated": s["updated"], "v": VERSION}
            print(f"OCR: {url} → {s['date']} станом на {s['updated']}")
            found.append(s)
        except Exception as e:
            st[h] = {"url": url[:200], "error": str(e)[:200], "v": VERSION}
            print(f"OCR: {url} не розпізнано: {e}")
    if changed:
        save_state(st)
    return found
