"""Детермінована перевірка дизайну сайту (без LLM).
Запуск: python3 tools/design_audit.py http://localhost:8780/index.html
Перевіряє: шрифти, шкалу розмірів, КАПС, контраст тексту (WCAG AA) у світлій і темній темі."""
import sys, json
from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8780/index.html"
TABS = ["grafik", "kalendar", "pidsumok", "avariini"]
ALLOWED_FONTS = {"fira sans", "carlito"}
MAX_SIZES = 6

JS = r"""
() => {
  const parse = c => { const m = c.match(/[\d.]+/g); return m ? m.map(Number) : null; };
  const lum = ([r,g,b]) => { const f = v => (v/=255) <= .03928 ? v/12.92 : ((v+.055)/1.055)**2.4; return .2126*f(r)+.7152*f(g)+.0722*f(b); };
  const bgOf = el => {
    for (let e = el; e; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (cs.backgroundImage && cs.backgroundImage !== "none") {
        const cols = cs.backgroundImage.match(/rgba?\([^)]+\)/g);
        const solid = cols ? cols.map(parse).filter(c => c.length < 4 || c[3] > .5) : [];
        if (solid.length) return solid;
      }
      const c = parse(cs.backgroundColor);
      if (c && (c.length < 4 || c[3] > .5)) return [c];
    }
    return [[255,255,255]];
  };
  const out = { fonts: {}, sizes: {}, caps: [], lowContrast: [] };
  for (const el of document.querySelectorAll("body *")) {
    if (!el.offsetParent && getComputedStyle(el).position !== "fixed") continue;
    const own = [...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim());
    if (!own) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || +cs.opacity < .2) continue;
    const fam = cs.fontFamily.split(",")[0].replace(/["']/g, "").trim().toLowerCase();
    out.fonts[fam] = (out.fonts[fam] || 0) + 1;
    out.sizes[cs.fontSize] = (out.sizes[cs.fontSize] || 0) + 1;
    if (cs.textTransform === "uppercase") out.caps.push(el.className || el.tagName);
    const fg = parse(cs.color); const L1 = lum(fg);
    let worst = 99;
    for (const bg of bgOf(el)) { const L2 = lum(bg); const r = (Math.max(L1,L2)+.05)/(Math.min(L1,L2)+.05); worst = Math.min(worst, r); }
    const big = parseFloat(cs.fontSize) >= 24 || (parseFloat(cs.fontSize) >= 18.6 && +cs.fontWeight >= 700);
    if (worst < (big ? 3 : 4.5)) out.lowContrast.push(`${worst.toFixed(2)} ${el.tagName.toLowerCase()}.${el.className} «${el.textContent.trim().slice(0,30)}»`);
  }
  return out;
}
"""

fails = 0
with sync_playwright() as p:
    b = p.chromium.launch()
    for theme in ["light", "dark"]:
        pg = b.new_page(viewport={"width": 1280, "height": 900})
        pg.add_init_script(f"localStorage.setItem('loe-theme','{theme}')")
        fonts, sizes, caps, low = {}, {}, set(), set()
        for t in TABS:
            pg.goto(f"{URL}#{t}"); pg.wait_for_timeout(700)
            r = pg.evaluate(JS)
            for k, v in r["fonts"].items(): fonts[k] = fonts.get(k, 0) + v
            for k, v in r["sizes"].items(): sizes[k] = sizes.get(k, 0) + v
            caps |= set(r["caps"]); low |= {f"#{t} {x}" for x in r["lowContrast"]}
        bad_fonts = set(fonts) - ALLOWED_FONTS
        print(f"== {theme}")
        print("  шрифти:", fonts, "✗ зайві: " + ", ".join(bad_fonts) if bad_fonts else "✓")
        print(f"  розміри ({len(sizes)}):", dict(sorted(sizes.items(), key=lambda x: float(x[0][:-2]))), "✓" if len(sizes) <= MAX_SIZES else "✗")
        print("  КАПС:", sorted(caps) or "✓")
        print(f"  низький контраст ({len(low)}):", "✓" if not low else "")
        for x in sorted(low)[:25]: print("   ", x)
        fails += bool(bad_fonts) + (len(sizes) > MAX_SIZES) + bool(caps) + bool(low)
    b.close()
print("РЕЗУЛЬТАТ:", "OK" if not fails else f"{fails} проблем")
sys.exit(1 if fails else 0)
