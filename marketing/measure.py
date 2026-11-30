import sys, json
from pathlib import Path
from playwright.sync_api import sync_playwright
html, q = sys.argv[1], sys.argv[2]
checks = json.loads(sys.argv[3])  # {"t": [ids]}
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")
    pg = b.new_page(viewport={"width": 1080, "height": 1920})
    pg.goto(Path(html).resolve().as_uri() + "?frames=1" + q); pg.evaluate("document.fonts.ready"); pg.wait_for_timeout(600)
    for t, ids in checks.items():
        pg.evaluate(f"render({t})")
        for i in ids:
            r = pg.evaluate(f"(()=>{{const r=document.getElementById('{i}').getBoundingClientRect();return [Math.round(r.left),Math.round(r.top),Math.round(r.right),Math.round(r.bottom)]}})()")
            flag = " <-- BAS" if r[3] > 1440 else ""
            flag += " <-- HAUT" if r[1] < 230 else ""
            print(t, i, r, flag)
    b.close()
