# /// script
# requires-python = ">=3.11"
# dependencies = ["pandas"]
# ///
"""TailscaleProbe の CSV から、複数日まとめのレポート（1 つの HTML ファイル）を作る。

使い方:
    uv run analysis/week_report.py 2026-12-13 2026-12-20
    → analysis/week_2026-12-13_2026-12-20/report.html

- 1 日ごとの集計は build_report.py と同じ処理（回線の判定・切断のまとめ方）を使う
- JavaScript は使わず、グラフは SVG を直接書き込む。外から見た IP アドレスは含めない
"""
import html
import math
import importlib.util
import re
import sys
from datetime import date as Date, timedelta
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("build_report", HERE / "build_report.py")
br = importlib.util.module_from_spec(spec)
spec.loader.exec_module(br)

VARIANTS = br.VARIANTS
LABEL = {"direct": "Direct", "tailscale": "Tailscale"}
ENVS = ["cellular", "wifi_home", "wifi_other"]
ENV_JA = {"cellular": "モバイル回線", "wifi_home": "自宅 Wi-Fi", "wifi_other": "外の Wi-Fi"}
KIND_JA = br.KIND_JA
W = 1060
WD = "月火水木金土日"


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def num(v, d=1) -> str:
    return "—" if v is None or pd.isna(v) else f"{v:.{d}f}"


def day_label(d: str) -> str:
    x = Date.fromisoformat(d)
    return f"{x.month}/{x.day}（{WD[x.weekday()]}）"


# ---------------------------------------------------------------- 集計
def collect(dates: list[str]):
    pings, speeds, groups = [], [], []
    for d in dates:
        P, SP, outages = br.prepare(d)
        P["day"], SP["day"] = d, d
        pings.append(P)
        speeds.append(SP)
        # 切断がどの回線のときに起きたか（Direct の直前の行で決める）
        dp = P[P.variant == "direct"].sort_values("t")[["t", "env"]]
        for g in br.group_outages(outages):
            t = pd.Timestamp(g["start"])
            prev = dp[dp.t <= t]
            g["env"] = prev.env.iloc[-1] if len(prev) else (dp.env.iloc[0] if len(dp) else "wifi_home")
            g["day"] = d
            groups.append(g)
    return pd.concat(pings, ignore_index=True), pd.concat(speeds, ignore_index=True), groups


def stats(g: pd.DataFrame, sp: pd.DataFrame) -> dict:
    ok = g[g.received > 0]
    s, r = g.sent.sum(), g.received.sum()
    dl, ul = sp[sp.direction == "download"], sp[sp.direction == "upload"]
    return {
        "rows": len(g),
        "loss": 100 * (s - r) / s if s else None,
        "any_loss": 100 * (g.received < g.sent).mean() if len(g) else None,
        "rtt": ok.rtt_median_ms.median(), "jitter": ok.jitter_ms.median(),
        "dl": dl[dl.success].mbps.median(), "ul": ul[ul.success].mbps.median(),
        "dl_fail": int((~dl.success).sum()), "dl_n": len(dl),
        "ul_fail": int((~ul.success).sum()), "ul_n": len(ul),
    }


def add_dur(P: pd.DataFrame) -> pd.DataFrame:
    """各行が受け持つ時間（次の行までの秒数。60 秒で打ち切る）。時間の合計に使う"""
    P = P.sort_values(["variant", "t"]).copy()
    P["dur"] = (-P.groupby("variant").t.diff(-1).dt.total_seconds()).clip(upper=60).fillna(0)
    return P


def interval_sec(P: pd.DataFrame) -> float:
    d = P[P.variant == "direct"].sort_values("t").t.diff().dt.total_seconds()
    return float(d[(d > 0) & (d < 120)].median())


# ---------------------------------------------------------------- SVG
def svg(h: int, parts: list[str], label: str) -> str:
    return f'<svg viewBox="0 0 {W} {h}" role="img" aria-label="{esc(label)}">' + "".join(parts) + "</svg>"


def nice_max(v: float) -> tuple[float, float]:
    v = max(v, 1e-9)
    step = next((s for s in (0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 500) if v / s <= 5), 1000)
    return step, math.ceil(v / step) * step


def grouped_bars(cats: list[str], series: dict[str, list], unit: str, h=220, l=52, tip_extra=None) -> str:
    """カテゴリごとに Direct / Tailscale の 2 本の棒"""
    t, b, r = 40, 30, 12
    vals = [v for vs in series.values() for v in vs if v is not None and not pd.isna(v)]
    step, top = nice_max(max(vals, default=1))
    y = lambda v: h - b - v / top * (h - t - b)
    parts = []
    k = 0.0
    while k <= top + 1e-9:
        yy = y(k)
        parts.append(f'<line class="gridl" x1="{l}" x2="{W - r}" y1="{yy:.1f}" y2="{yy:.1f}"/>'
                     f'<text x="{l - 6}" y="{yy + 4:.1f}" text-anchor="end">{k:g}{unit if unit == "%" else ""}</text>')
        k += step
    if unit != "%":
        parts.append(f'<text x="{l - 6}" y="{t - 10}" text-anchor="end">{unit}</text>')
    cw = (W - l - r) / len(cats)
    bw = min(26, cw * 0.32)
    for i, c in enumerate(cats):
        cx = l + cw * (i + 0.5)
        parts.append(f'<text x="{cx:.1f}" y="{h - b + 18}" text-anchor="middle">{esc(c)}</text>')
        for j, v in enumerate(VARIANTS):
            val = series[v][i]
            if val is None or pd.isna(val):
                continue
            x = cx + (j - 1) * bw - (1 if j == 0 else -1)
            tip = f"{c}　{LABEL[v]} {num(val, 1)} {unit}" + (f"\n{tip_extra(i, v)}" if tip_extra else "")
            parts.append(f'<rect class="f-{v} pt" x="{x:.1f}" y="{y(val):.1f}" width="{bw:.1f}" height="{max(0.5, y(0) - y(val)):.1f}"><title>{esc(tip)}</title></rect>')
            if cw > 60:
                parts.append(f'<text x="{x + bw / 2:.1f}" y="{y(val) - 4:.1f}" text-anchor="middle" style="font-size:11px">{num(val, 1)}</text>')
    parts.append(f'<line class="axis" x1="{l}" x2="{W - r}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>')
    return svg(h, parts, "棒グラフ")


def stacked_bars(cats: list[str], stacks: dict[str, list], h=220, l=52) -> str:
    """切断の回数を、両方 / Direct だけ / Tailscale だけ で積み上げる"""
    t, b, r = 40, 30, 12
    totals = [sum(stacks[k][i] for k in stacks) for i in range(len(cats))]
    step, top = nice_max(max(totals, default=1))
    y = lambda v: h - b - v / top * (h - t - b)
    parts = []
    k = 0.0
    while k <= top + 1e-9:
        yy = y(k)
        parts.append(f'<line class="gridl" x1="{l}" x2="{W - r}" y1="{yy:.1f}" y2="{yy:.1f}"/>'
                     f'<text x="{l - 6}" y="{yy + 4:.1f}" text-anchor="end">{k:g}</text>')
        k += step
    parts.append(f'<text x="{l - 6}" y="{t - 10}" text-anchor="end">回</text>')
    cw = (W - l - r) / len(cats)
    bw = min(48, cw * 0.5)
    for i, c in enumerate(cats):
        cx = l + cw * (i + 0.5)
        parts.append(f'<text x="{cx:.1f}" y="{h - b + 18}" text-anchor="middle">{esc(c)}</text>')
        acc = 0
        for kind in ["both", "direct", "tailscale"]:
            n = stacks[kind][i]
            if not n:
                continue
            cls = "f-both" if kind == "both" else f"f-{kind}"
            parts.append(f'<rect class="{cls} pt" x="{cx - bw / 2:.1f}" y="{y(acc + n):.1f}" width="{bw:.1f}" height="{y(acc) - y(acc + n):.1f}"><title>{esc(f"{c}　{KIND_JA[kind]} {n} 回")}</title></rect>')
            acc += n
        parts.append(f'<text x="{cx:.1f}" y="{y(acc) - 4:.1f}" text-anchor="middle" style="font-size:11px">{acc}</text>')
    parts.append(f'<line class="axis" x1="{l}" x2="{W - r}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>')
    return svg(h, parts, "切断の回数")


def hour_lines(series: dict[str, list], counts: list[int], h=220, l=52) -> str:
    """時刻（0〜23 時）ごとのロス率の折れ線"""
    t, b, r = 40, 30, 12
    vals = [v for vs in series.values() for v in vs if v is not None]
    step, top = nice_max(max(vals, default=1))
    x = lambda hr: l + (hr + 0.5) / 24 * (W - l - r)
    y = lambda v: h - b - v / top * (h - t - b)
    parts = []
    k = 0.0
    while k <= top + 1e-9:
        yy = y(k)
        parts.append(f'<line class="gridl" x1="{l}" x2="{W - r}" y1="{yy:.1f}" y2="{yy:.1f}"/>'
                     f'<text x="{l - 6}" y="{yy + 4:.1f}" text-anchor="end">{k:g}%</text>')
        k += step
    for hr in range(0, 24, 2):
        parts.append(f'<text x="{x(hr):.1f}" y="{h - b + 18}" text-anchor="middle">{hr}時</text>')
    for v in VARIANTS:
        d = "".join(f'{"M" if i == 0 or series[v][i - 1] is None else "L"}{x(i):.1f},{y(val):.1f}'
                    for i, val in enumerate(series[v]) if val is not None)
        parts.append(f'<path class="s-{v}" style="stroke-width:2" d="{d}"/>')
        for i, val in enumerate(series[v]):
            if val is not None:
                parts.append(f'<circle class="f-{v} pt" cx="{x(i):.1f}" cy="{y(val):.1f}" r="3"><title>{esc(f"{i}時台　{LABEL[v]} {num(val)}%（{counts[i]} 回分）")}</title></circle>')
    parts.append(f'<line class="axis" x1="{l}" x2="{W - r}" y1="{y(0):.1f}" y2="{y(0):.1f}"/>')
    return svg(h, parts, "時刻ごとのロス率")


def legend(*items) -> str:
    return '<div class="legend">' + "".join(f"<span>{i}</span>" for i in items) + "</div>"


SW = {v: f'<i class="sw {v}"></i>{LABEL[v]}' for v in VARIANTS}
SW_BOTH = '<i class="sw both"></i>両方'


# ---------------------------------------------------------------- ページ
def render(dates: list[str]) -> str:
    P, SP, groups = collect(dates)
    P = add_dur(P)
    D = P[P.variant == "direct"]
    days = [day_label(d) for d in dates]
    ival = interval_sec(P)

    env_stats = {(e, v): stats(P[(P.env == e) & (P.variant == v)], SP[(SP.env == e) & (SP.variant == v)])
                 for e in ENVS for v in VARIANTS}
    present = [e for e in ENVS if env_stats[(e, "direct")]["rows"]]
    hours = {e: D[D.env == e].dur.sum() / 3600 for e in ENVS}

    # 日ごと
    day_stats = {(d, e, v): stats(P[(P.day == d) & (P.env == e) & (P.variant == v)],
                                  SP[(SP.day == d) & (SP.env == e) & (SP.variant == v)])
                 for d in dates for e in ENVS for v in VARIANTS}

    # 文章
    c, h = env_stats[("cellular", "direct")], env_stats[("cellular", "tailscale")]
    hd, ht = env_stats[("wifi_home", "direct")], env_stats[("wifi_home", "tailscale")]
    od, ot = env_stats[("wifi_other", "direct")], env_stats[("wifi_other", "tailscale")]
    cell_days = [d for d in dates if D[(D.day == d) & (D.env == "cellular")].dur.sum() >= 600]
    worse = sum(1 for d in cell_days if day_stats[(d, "cellular", "tailscale")]["loss"] > day_stats[(d, "cellular", "direct")]["loss"])
    lead = [f"{day_label(dates[0])}〜{day_label(dates[-1])} の {len(dates)} 日分。"]
    if c["rows"]:
        lead.append(f"モバイル回線では Tailscale のロス率が <b>{num(h['loss'])}%</b>、Direct が <b>{num(c['loss'])}%</b>（約 {num(h['loss'] / c['loss'])} 倍）で、"
                    + (f"モバイル回線を使った {len(cell_days)} 日すべてで Tailscale の方が悪くなっています。" if worse == len(cell_days) else f"モバイル回線を使った {len(cell_days)} 日のうち {worse} 日で Tailscale の方が悪くなっています。"))
    if hd["rows"]:
        lead.append(f"自宅 Wi-Fi ではロス率 {num(hd['loss'])}% と {num(ht['loss'])}% で差はありません。")
    if od["rows"]:
        lead.append(f"外の Wi-Fi では、ロス率 {num(od['loss'])}% と {num(ot['loss'])}% に加えて、Tailscale のダウンロードが {num(ot['dl'], 0)}Mbps（Direct は {num(od['dl'], 0)}Mbps）に落ちています。")
    kinds = {k: [g for g in groups if g["kind"] == k] for k in ["both", "direct", "tailscale"]}
    lead.append(f"切断は {len(groups)} 回で、そのうち両方同時が {len(kinds['both'])} 回、Tailscale だけが {len(kinds['tailscale'])} 回、Direct だけが {len(kinds['direct'])} 回でした。")

    # 回線ごとのカード
    cards = []
    for e in present:
        rows = ""
        for title, key, unit, d in [("ロス率", "loss", "%", 1), ("応答時間", "rtt", "ms", 0), ("ダウンロード", "dl", "Mbps", 1), ("アップロード", "ul", "Mbps", 1)]:
            rows += (f'<div class="kpi"><span class="name">{title}</span><span>'
                     + " ／ ".join(f'<span class="val v-{v}">{num(env_stats[(e, v)][key], d)}</span>' for v in VARIANTS)
                     + f'<span class="unit">{unit}</span></span></div>')
        cards.append(f'<div class="card"><h3>{ENV_JA[e]}</h3><p class="sub">計 {hours[e]:.0f} 時間（Direct ／ Tailscale）</p>{rows}</div>')

    # 日ごとのロス率（回線別）
    loss_charts = []
    for e in present:
        cats, ser, n = [], {v: [] for v in VARIANTS}, []
        for d, lab in zip(dates, days):
            hrs = D[(D.day == d) & (D.env == e)].dur.sum() / 3600
            if hrs < 1 / 6:  # 10 分未満の日は省く
                continue
            cats.append(lab)
            n.append(hrs)
            for v in VARIANTS:
                ser[v].append(day_stats[(d, e, v)]["loss"])
        if cats:
            loss_charts.append(f'<div class="card"><h3>{ENV_JA[e]}</h3>'
                               f'<div class="chart">{grouped_bars(cats, ser, "%", tip_extra=lambda i, v, n=n: f"この日の{ENV_JA[e]} {n[i]:.1f} 時間")}</div></div>')

    # 切断（日ごと・種類別）
    stacks = {k: [sum(1 for g in kinds[k] if g["day"] == d) for d in dates] for k in kinds}
    out_rows = []
    for k in ["both", "direct", "tailscale"]:
        gs = kinds[k]
        by_env = {e: sum(1 for g in gs if g["env"] == e) for e in ENVS}
        lg = max(gs, key=lambda g: g["seconds"], default=None)
        sw = SW_BOTH if k == "both" else f'<i class="sw {k}"></i>{KIND_JA[k]}'
        out_rows.append(f"<tr><td>{sw}</td><td>{len(gs)} 回</td><td>{sum(g['seconds'] for g in gs) / 60:.1f} 分</td>"
                        + "".join(f"<td>{by_env[e]}</td>" for e in ENVS)
                        + f"<td>{(str(round(lg['seconds'])) + ' 秒（' + day_label(lg['day']) + ' ' + lg['start'][11:16] + '）') if lg else '—'}</td></tr>")

    # 時刻ごとのロス率（モバイル回線）
    C = P[P.env == "cellular"].copy()
    C["hour"] = C.t.dt.hour
    hser, hcnt = {v: [] for v in VARIANTS}, []
    for hr in range(24):
        g = C[C.hour == hr]
        hcnt.append(int((g.variant == "direct").sum()))
        for v in VARIANTS:
            gv = g[g.variant == v]
            hser[v].append(100 * (gv.sent.sum() - gv.received.sum()) / gv.sent.sum() if len(gv) >= 30 else None)

    # 日ごとの表
    day_rows = []
    for d, lab in zip(dates, days):
        dd = P[(P.day == d) & (P.variant == "direct")]
        hrs = {e: dd[dd.env == e].dur.sum() / 3600 for e in ENVS}
        cd_, ct_ = day_stats[(d, "cellular", "direct")], day_stats[(d, "cellular", "tailscale")]
        cnt = {k: stacks[k][dates.index(d)] for k in stacks}
        day_rows.append(
            f'<tr><td><a href="../{d}/report.html">{lab}</a></td>'
            f'<td>{dd.t.min().strftime("%H:%M")}〜{dd.t.max().strftime("%H:%M")}</td>'
            + "".join(f"<td>{hrs[e]:.1f}</td>" for e in ENVS)
            + (f"<td>{num(cd_['loss'])}</td><td>{num(ct_['loss'])}</td>" if d in cell_days else "<td>—</td><td>—</td>")
            + f"<td>{cnt['both']}</td><td>{cnt['direct']}</td><td>{cnt['tailscale']}</td></tr>")

    # 回線ごとの表
    sum_rows = []
    for e in present:
        for v in VARIANTS:
            s = env_stats[(e, v)]
            sum_rows.append(f"<tr><td>{ENV_JA[e]}</td><td>{LABEL[v]}</td><td>{hours[e]:.0f}</td><td>{num(s['loss'])}</td><td>{num(s['any_loss'])}</td>"
                            f"<td>{num(s['rtt'])}</td><td>{num(s['jitter'])}</td><td>{num(s['dl'])}</td><td>{num(s['ul'])}</td>"
                            f"<td>{s['dl_fail']}/{s['dl_n']}</td><td>{s['ul_fail']}/{s['ul_n']}</td></tr>")

    tmpl = (HERE / "report_template.html").read_text(encoding="utf-8")
    style = re.search(r"<style>.*?</style>", tmpl, re.S).group(0)
    style = style.replace("</style>", """  .v-direct { color: var(--c0); } .v-tailscale { color: var(--c1); }
  .kpi .val { font-size: 20px; }
  td a { color: inherit; }
</style>""")
    body = f"""
<main>
  <header>
    <h1>TailscaleProbe {day_label(dates[0])}〜{day_label(dates[-1])} のまとめ</h1>
    <p class="sub">同じスマホで Direct（普通の回線）と Tailscale（自宅の Exit Node 経由）を同時に測定。ping は {ival:.0f} 秒ごと、速度は 15 分ごと</p>
  </header>
  <p class="lead">{"".join(lead)}</p>

  <section>
    <h2>回線ごとの 1 週間の値</h2>
    {legend('<span class="v-direct">左</span> ＝ Direct', '<span class="v-tailscale">右</span> ＝ Tailscale', "応答時間・速度は中央値")}
    <div class="grid">{"".join(cards)}</div>
  </section>

  <section>
    <h2>日ごとのロス率</h2>
    {legend(SW["direct"], SW["tailscale"], "その回線を 10 分以上使った日だけ")}
  </section>
  {"".join(loss_charts)}

  <section>
    <h2>通信が切れた回数</h2>
    {legend(SW_BOTH + "（スマホ側の回線の瞬断）", f'<i class="sw direct"></i>Direct だけ', f'<i class="sw tailscale"></i>Tailscale だけ（Tailscale 経路の問題）')}
  </section>
  <div class="card">
    <div class="chart">{stacked_bars(days, stacks)}</div>
    <table class="outage-table">
      <thead><tr><th>種類</th><th>回数</th><th>合計</th><th>モバイル</th><th>自宅 Wi-Fi</th><th>外の Wi-Fi</th><th>最長</th></tr></thead>
      <tbody>{"".join(out_rows)}</tbody>
    </table>
    <p class="sub" style="margin-top:8px">経路の確認（1.1.1.1 への HTTPS）が失敗してから戻るまでを 1 回とし、2 つのアプリの切断が重なるか {br.JOIN_GAP_S} 秒以内に続いていれば「両方」としています。</p>
  </div>

  <section>
    <h2>時刻ごとのロス率（モバイル回線のみ）</h2>
    {legend(SW["direct"], SW["tailscale"], "1 週間分を時刻（何時台か）でまとめたもの。点にマウスを乗せると件数が出ます")}
  </section>
  <div class="card"><div class="chart">{hour_lines(hser, hcnt)}</div></div>

  <section>
    <h2>日ごとの一覧</h2>
    <div class="card table-wrap">
      <table>
        <thead><tr><th>日付</th><th>記録</th><th>モバイル h</th><th>自宅 Wi-Fi h</th><th>外の Wi-Fi h</th>
          <th>モバイル ロス率 Direct %</th><th>同 Tailscale %</th><th>切断 両方</th><th>Direct だけ</th><th>Tailscale だけ</th></tr></thead>
        <tbody>{"".join(day_rows)}</tbody>
      </table>
    </div>
    <p class="sub">日付を押すと、その日のレポートが開きます。</p>
  </section>

  <section>
    <h2>回線ごとのまとめ（1 週間）</h2>
    <div class="card table-wrap">
      <table>
        <thead><tr><th>回線</th><th>アプリ</th><th>時間 h</th><th>ロス率 %</th><th>ロスがあった回 %</th><th>応答 中央値 ms</th>
          <th>ジッター ms</th><th>DL Mbps</th><th>UL Mbps</th><th>DL 失敗</th><th>UL 失敗</th></tr></thead>
        <tbody>{"".join(sum_rows)}</tbody>
      </table>
    </div>
  </section>

  <details>
    <summary>測り方と読み方</summary>
    <p>「外の Wi-Fi」は、自宅以外の Wi-Fi（外から見た IP アドレスが自宅と違うもの）です。IP アドレスそのものはこのファイルに含めていません。</p>
    <p>Tailscale の経路では、通信がいったん自宅を通ります。ダウンロードは「自宅回線で受けて、自宅の上り回線でスマホへ送る」ので、自宅の上り速度や Tailscale の中継（DERP）の速さで頭打ちになります。</p>
    <p>ロス率は、送った ping のうち返ってこなかった割合です（10 発ずつ送っています）。</p>
  </details>
  <footer>analysis/week_report.py で作成（csv/ の {dates[0]}〜{dates[-1]} のファイルから）。JavaScript は使っていません。</footer>
</main>"""
    return f"""<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TailscaleProbe {dates[0]}〜{dates[-1]}</title>
{style}
</head>
<body>{body}
</body>
</html>
"""


def main():
    if len(sys.argv) != 3:
        sys.exit("usage: uv run analysis/week_report.py YYYY-MM-DD YYYY-MM-DD")
    a, b = Date.fromisoformat(sys.argv[1]), Date.fromisoformat(sys.argv[2])
    dates = [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]
    out = HERE / f"week_{dates[0]}_{dates[-1]}" / "report.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(dates), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
