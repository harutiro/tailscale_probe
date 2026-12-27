# /// script
# requires-python = ">=3.11"
# dependencies = ["pandas", "playwright==1.48.0"]
# ///
"""本（Tailscale の本）に載せるグラフを PNG 画像で作る。

使い方:
    uv run analysis/book_figures.py 2026-12-13 2026-12-20
    → analysis/book_figures/fig1_loss_by_env.png など

- 集計は week_report.py と同じ処理を使う
- グラフは SVG で書いてから、headless Chromium で 1 枚ずつ PNG にする（export_jpeg.py と同じ仕組み）
"""
import importlib.util
import math
import os
import sys
from datetime import date as Date, timedelta
from pathlib import Path

LIBS = Path.home() / ".cache" / "tsprobe-chromium-libs"
if LIBS.is_dir() and str(LIBS) not in os.environ.get("LD_LIBRARY_PATH", ""):
    os.environ["LD_LIBRARY_PATH"] = f"{LIBS}:{os.environ.get('LD_LIBRARY_PATH', '')}"
    os.execv(sys.executable, [sys.executable, *sys.argv])

import pandas as pd  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("week_report", HERE / "week_report.py")
wr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wr)

VARIANTS = wr.VARIANTS
ENV_BOOK = {"cellular": "モバイル回線", "wifi_home": "自宅 Wi-Fi", "wifi_other": "外出先の Wi-Fi"}
LEG_VAR = '<span><i class="sw direct"></i>ダイレクト（VPN から外したアプリ）</span><span><i class="sw tailscale"></i>VPN 経由（Tailscale の Exit Node）</span>'
LEG_KIND = ('<span><i class="sw both"></i>両方とも切れた（回線そのもの）</span>'
            '<span><i class="sw tailscale"></i>VPN 経由だけ切れた</span><span><i class="sw direct"></i>ダイレクトだけ切れた</span>')


def loss(g):
    s = g.sent.sum()
    return 100 * (s - g.received.sum()) / s if s else None


def any_loss(g):
    return 100 * (g.received < g.sent).mean() if len(g) else None


W = wr.W
COL = {"direct": "f-direct", "tailscale": "f-tailscale"}


def _ticks(vmax, n=4):
    step = next((s for s in (0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200) if vmax / s <= n), 500)
    top = math.ceil(vmax / step) * step
    return step, top


def day_panels(cats, panels, l=90, r=150) -> str:
    """日付を横軸にした折れ線を、指標ごとに縦に並べる。panels = [(見出し, 単位, {variant: [値...]}, 桁)]"""
    ph, gap, t = 190, 34, 6
    h = t + len(panels) * (ph + gap) + 10
    x = lambda i: l + (i + 0.5) / len(cats) * (W - l - r)
    parts = []
    for pi, (title, unit, ser, dg) in enumerate(panels):
        y0 = t + pi * (ph + gap)
        top_y, bot_y = y0 + 36, y0 + ph - 8
        vals = [v for vs in ser.values() for v in vs if v is not None]
        step, top = _ticks(max(vals) * 1.15)
        y = lambda v: bot_y - v / top * (bot_y - top_y)
        parts.append(f'<text x="{l - 70}" y="{y0 + 18}" style="font-size:19px;font-weight:600;fill:var(--fg)">{wr.esc(title)}</text>')
        k = 0.0
        while k <= top + 1e-9:
            parts.append(f'<line class="gridl" x1="{l}" x2="{W - r}" y1="{y(k):.1f}" y2="{y(k):.1f}"/>'
                         f'<text x="{l - 8}" y="{y(k) + 5:.1f}" text-anchor="end">{k:g}</text>')
            k += step
        for v in VARIANTS:
            pts = [(x(i), y(val)) for i, val in enumerate(ser[v]) if val is not None]
            parts.append(f'<path class="s-{v}" style="stroke-width:3" d="' + "".join(f'{"M" if n == 0 else "L"}{a:.1f},{b:.1f}' for n, (a, b) in enumerate(pts)) + '"/>')
            for i, val in enumerate(ser[v]):
                if val is None:
                    continue
                other = ser["direct" if v == "tailscale" else "tailscale"][i]
                above = other is None or val >= other
                parts.append(f'<circle class="{COL[v]}" cx="{x(i):.1f}" cy="{y(val):.1f}" r="5"/>')
                parts.append(f'<text x="{x(i):.1f}" y="{y(val) + (-11 if above else 22):.1f}" text-anchor="middle" style="font-size:14px">{val:.{dg}f}</text>')
            last = max(i for i, val in enumerate(ser[v]) if val is not None)
            other_last = ser["direct" if v == "tailscale" else "tailscale"][last]
            dy = (-4 if other_last is None or ser[v][last] >= other_last else 16)
            parts.append(f'<text class="{COL[v]}" x="{x(last) + 18:.1f}" y="{y(ser[v][last]) + dy:.1f}" style="font-size:16px;font-weight:600">{ROW_JA[v]}</text>')
        if pi == len(panels) - 1:
            for i, c in enumerate(cats):
                parts.append(f'<text x="{x(i):.1f}" y="{bot_y + 26:.1f}" text-anchor="middle" style="font-size:15px">{wr.esc(c)}</text>')
    return wr.svg(h + 20, parts, "日ごとの推移")


ROW_JA = {"direct": "ダイレクト", "tailscale": "VPN 経由"}


def timeline_day(P, day, env, bucket="30min", l=70, r=150, h=300) -> str:
    """1 日のロス率の推移（bucket ごと）"""
    X = P[(P.day == day) & (P.env == env)].copy()
    X["b"] = X.t.dt.floor(bucket)
    t, b = 30, 40
    x = lambda ts: l + (ts.hour + ts.minute / 60) / 24 * (W - l - r)
    ser = {v: [(k, loss(g)) for k, g in X[X.variant == v].groupby("b")] for v in VARIANTS}
    vmax = max(val for s in ser.values() for _, val in s)
    step, top = _ticks(vmax * 1.1)
    y = lambda v: h - b - v / top * (h - t - b)
    parts = []
    k = 0.0
    while k <= top + 1e-9:
        parts.append(f'<line class="gridl" x1="{l}" x2="{W - r}" y1="{y(k):.1f}" y2="{y(k):.1f}"/><text x="{l - 8}" y="{y(k) + 5:.1f}" text-anchor="end">{k:g}%</text>')
        k += step
    for hr in range(0, 25, 3):
        xx = l + hr / 24 * (W - l - r)
        parts.append(f'<text x="{xx:.1f}" y="{h - b + 24}" text-anchor="middle" style="font-size:15px">{hr}時</text>')
    for v in VARIANTS:
        pts = [(x(k.to_pydatetime() + pd.Timedelta(bucket) / 2), y(val)) for k, val in ser[v]]
        parts.append(f'<path class="s-{v}" style="stroke-width:3" d="' + "".join(f'{"M" if n == 0 else "L"}{a:.1f},{c:.1f}' for n, (a, c) in enumerate(pts)) + '"/>')
        avg = loss(X[X.variant == v])
        parts.append(f'<text class="{COL[v]}" x="{W - r + 12}" y="{pts[-1][1] + 5:.1f}" style="font-size:16px;font-weight:600">{ROW_JA[v]}</text>')
    return wr.svg(h, parts, "1 日のロス率")


def outage_strip(P, groups, dates, l=150, r=20) -> str:
    """日付ごとの行に、切れた時刻を並べる。灰色の帯はモバイル回線を使っていた時間"""
    row, t = 40, 10
    days = [d for d in dates if any(g["day"] == d for g in groups)]
    h = t + row * len(days) + 40
    x = lambda ts: l + (ts.hour + ts.minute / 60 + ts.second / 3600) / 24 * (W - l - r)
    parts = []
    D = P[P.variant == "direct"].sort_values("t")
    for i, d in enumerate(days):
        y0 = t + i * row
        parts.append(f'<text x="{l - 12}" y="{y0 + row / 2 + 6:.1f}" text-anchor="end" style="font-size:16px">{wr.esc(wr.day_label(d))}</text>')
        parts.append(f'<line class="gridl" x1="{l}" x2="{W - r}" y1="{y0 + row / 2:.1f}" y2="{y0 + row / 2:.1f}"/>')
        dd = D[D.day == d]
        cell = (dd.env == "cellular").astype(int)
        run = (cell.diff() != 0).cumsum()
        for _, g in dd[cell == 1].groupby(run[cell == 1]):
            x0, x1 = x(g.t.iloc[0]), x(g.t.iloc[-1])
            parts.append(f'<rect class="band" style="opacity:.22" x="{x0:.1f}" y="{y0 + 3}" width="{max(1, x1 - x0):.1f}" height="{row - 6}"/>')
        for g in [g for g in groups if g["day"] == d]:
            a, b_ = pd.Timestamp(g["start"]), pd.Timestamp(g["end"])
            cls = "f-both" if g["kind"] == "both" else COL[g["kind"]]
            yy = {"both": y0 + 8, "tailscale": y0 + 8, "direct": y0 + 8}[g["kind"]]
            parts.append(f'<rect class="{cls}" x="{x(a) - 1.5:.1f}" y="{yy}" width="{max(3, x(b_) - x(a)):.1f}" height="{row - 16}"/>')
    for hr in range(0, 25, 3):
        xx = l + hr / 24 * (W - l - r)
        parts.append(f'<text x="{xx:.1f}" y="{h - 12}" text-anchor="middle" style="font-size:15px">{hr}時</text>')
    return wr.svg(h, parts, "切断のタイムライン")


def figures(dates):
    P, SP, groups = wr.collect(dates)
    P = wr.add_dur(P)
    D = P[P.variant == "direct"]
    figs = []

    def per_day(env, min_hours=1.0):
        days = [d for d in dates if D[(D.day == d) & (D.env == env)].dur.sum() >= min_hours * 3600]
        sel = lambda d, v: P[(P.day == d) & (P.env == env) & (P.variant == v)]
        spd = lambda d, v: SP[(SP.day == d) & (SP.env == env) & (SP.variant == v) & (SP.direction == "download") & SP.success].mbps.median()
        rtt = lambda d, v: (lambda g: g[g.received > 0].rtt_median_ms.median())(sel(d, v))
        panels = [("パケットロス率 %（低いほど良い）", "%", {v: [loss(sel(d, v)) for d in days] for v in VARIANTS}, 1),
                  ("応答時間の中央値 ms（低いほど良い）", "ms", {v: [rtt(d, v) for d in days] for v in VARIANTS}, 0),
                  ("下り速度の中央値 Mbps（高いほど良い）", "Mbps", {v: [None if pd.isna(spd(d, v)) else spd(d, v) for d in days] for v in VARIANTS}, 0 if env != "cellular" else 1)]
        return [wr.day_label(d) for d in days], panels

    cats, panels = per_day("cellular")
    figs.append(("a1_cellular_days", "モバイル回線：VPN 経由だと、ロスが増え、応答が遅れ、速度も伸びない", LEG_VAR, day_panels(cats, panels)))
    figs.append(("a2_cellular_one_day", "モバイル回線で過ごした 1 日（12/19）のパケットロス率（30 分ごと）", LEG_VAR,
                 timeline_day(P, "2026-12-19", "cellular")))
    figs.append(("a3_outage_timeline", "いつ通信が切れたか（1 週間）",
                 LEG_KIND + '<span><i class="sw band"></i>モバイル回線を使っていた時間</span>', outage_strip(P, groups, dates)))
    cats, panels = per_day("wifi_home")
    figs.append(("b1_home_days", "自宅 Wi-Fi：2 本がほぼ重なる", LEG_VAR, day_panels(cats, panels)))
    cats, panels = per_day("wifi_other")
    figs.append(("c1_other_days", "外出先の Wi-Fi：VPN 経由だと速度が 4 分の 1 に", LEG_VAR, day_panels(cats, panels)))

    # 時間帯（コラム）
    C = P[P.env == "cellular"].copy()
    C["hour"] = C.t.dt.hour
    hser, hcnt = {v: [] for v in VARIANTS}, []
    for hr in range(24):
        g = C[C.hour == hr]
        hcnt.append(int((g.variant == "direct").sum()))
        for v in VARIANTS:
            gv = g[g.variant == v]
            hser[v].append(loss(gv) if len(gv) >= 30 else None)
    G = pd.DataFrame(groups)
    G["hour"] = pd.to_datetime(G.start).dt.hour
    stacks = {k: [int(((G.hour == h) & (G.kind == k)).sum()) for h in range(24)] for k in ["both", "direct", "tailscale"]}
    figs.append(("t1_hourly_outages", "時間帯ごとの切断回数（全回線・1 週間）", LEG_KIND + "<span>横軸は何時台か</span>",
                 wr.stacked_bars([f"{h}" for h in range(24)], stacks, h=300)))
    figs.append(("t2_hourly_loss_cellular", "時間帯ごとのパケットロス率（モバイル回線）", LEG_VAR + "<span>0〜6 時台は 1 晩分だけ</span>",
                 wr.hour_lines(hser, hcnt, h=300)))
    return figs


def main():
    a, b = Date.fromisoformat(sys.argv[1]), Date.fromisoformat(sys.argv[2])
    dates = [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]
    figs = figures(dates)
    tmpl = (HERE / "report_template.html").read_text(encoding="utf-8")
    style = tmpl[tmpl.index("<style>"):tmpl.index("</style>")] + """
  body { background: #ffffff; }
  .fig { width: 1100px; padding: 20px 20px 12px; background: #ffffff; }
  .fig h3 { font-size: 22px; margin-bottom: 6px; }
  .fig .legend { font-size: 16px; margin-bottom: 6px; }
  .fig .chart svg { min-width: 0; }
  .fig .chart text { font-size: 15px; }
</style>"""
    body = "".join(f'<div class="fig" id="{name}"><h3>{title}</h3><div class="legend">{leg}</div><div class="chart">{svg.replace("font-size:11px", "font-size:14px")}</div></div>'
                   for name, title, leg, svg in figs)
    out_dir = HERE / "book_figures"
    out_dir.mkdir(exist_ok=True)
    page = out_dir / "figures.html"
    # 図だけのページは明るい配色に固定する（本に載せるため）
    page.write_text(f'<!doctype html><html lang="ja"><head><meta charset="utf-8">{style}</head><body>{body}</body></html>', encoding="utf-8")
    shells = sorted((Path.home() / ".cache" / "ms-playwright").glob("chromium_headless_shell-*/chrome-linux/headless_shell"))
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(shells[-1])) if shells else p.chromium.launch()
        pg = browser.new_page(viewport={"width": 1140, "height": 900}, device_scale_factor=2, color_scheme="light")
        pg.goto(page.as_uri())
        for name, *_ in figs:
            pg.locator(f"#{name}").screenshot(path=str(out_dir / f"{name}.png"))
            print(out_dir / f"{name}.png")
        browser.close()


if __name__ == "__main__":
    main()
