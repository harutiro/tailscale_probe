# /// script
# requires-python = ">=3.11"
# dependencies = ["playwright==1.48.0"]
# ///
"""report.html を JPEG にする（HTML が見られない環境向け）。

使い方:
    uv run analysis/export_jpeg.py 2026-12-13
    → analysis/2026-12-13/report.jpg
    uv run analysis/export_jpeg.py week_2026-12-13_2026-12-20   （analysis/ の下のフォルダ名でもよい）

- Playwright の headless Chromium（~/.cache/ms-playwright/chromium_headless_shell-1148）で開いて全体を撮る
- sudo が無い環境向けに、Chromium が要るライブラリを ~/.cache/tsprobe-chromium-libs から読む
"""
import os
import sys
from pathlib import Path

LIBS = Path.home() / ".cache" / "tsprobe-chromium-libs"
if LIBS.is_dir() and str(LIBS) not in os.environ.get("LD_LIBRARY_PATH", ""):
    os.environ["LD_LIBRARY_PATH"] = f"{LIBS}:{os.environ.get('LD_LIBRARY_PATH', '')}"
    os.execv(sys.executable, [sys.executable, *sys.argv])  # ライブラリの場所を反映して起動し直す

from playwright.sync_api import sync_playwright  # noqa: E402

OUT_DIR = Path(__file__).resolve().parent


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: uv run analysis/export_jpeg.py YYYY-MM-DD|フォルダ名")
    date = sys.argv[1]
    src = OUT_DIR / date / "report.html"
    out = src.with_suffix(".jpg")
    shells = sorted((Path.home() / ".cache" / "ms-playwright").glob("chromium_headless_shell-*/chrome-linux/headless_shell"))
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(shells[-1])) if shells else p.chromium.launch()
        page = browser.new_page(viewport={"width": 1200, "height": 900}, device_scale_factor=2, color_scheme="light")
        page.goto(src.as_uri())
        page.wait_for_timeout(300)
        page.screenshot(path=str(out), full_page=True, type="jpeg", quality=88)
        browser.close()
    print(out)


if __name__ == "__main__":
    main()
