"""Rend launch.html image par image (Chrome installe, via Playwright) puis encode en MP4 H.264 (ffmpeg d'imageio)."""

import os
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
FPS = 30
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "flydeals-lancement.mp4"
STILLS = [float(x) for x in sys.argv[2:]]  # ex. 2.5 5 12 : captures fixes seulement (verification)

with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome", args=["--force-color-profile=srgb"])
    page = browser.new_page(viewport={"width": 1080, "height": 1920}, device_scale_factor=1)
    page.goto((HERE / os.environ.get("PAGE", "launch.html")).as_uri() + "?frames=1&hook=" + os.environ.get("HOOK", "A") + os.environ.get("QS", ""))
    page.evaluate("document.fonts.ready")
    page.wait_for_timeout(800)
    if STILLS:
        for t in STILLS:
            page.evaluate(f"render({t})")
            page.screenshot(path=str(HERE / f"still-{t:05.2f}.png"))
        browser.close()
        sys.exit(0)
    duration = page.evaluate("DURATION")
    ff = subprocess.Popen(
        [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-f", "image2pipe", "-framerate", str(FPS), "-i", "-",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "slow", "-crf", "18", "-movflags", "+faststart", str(OUT)],
        stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
    )
    n = int(duration * FPS)
    for i in range(n):
        page.evaluate(f"render({i / FPS})")
        ff.stdin.write(page.screenshot(type="png"))
        if i % 60 == 0:
            print(f"image {i}/{n}", flush=True)
    ff.stdin.close()
    ff.wait()
    browser.close()
print("ok", OUT)
