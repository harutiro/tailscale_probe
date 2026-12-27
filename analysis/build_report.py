# /// script
# requires-python = ">=3.11"
# dependencies = ["pandas"]
# ///
"""TailscaleProbe の CSV から、1 日分のグラフ付きレポート（1 つの HTML ファイル）を作る。

使い方:
    uv run analysis/build_report.py 2026-12-13
    → analysis/2026-12-13/report.html

- CSV は csv/ にある ping_* / speed_* / events_*（日付つき）を読む
- グラフは SVG として HTML に直接書き込む。JavaScript を使わないので、どのビューアーでも表示でき、ネットにつながっていなくても開ける
- 外から見た IP アドレスはレポートに含めない
"""
import html
import math
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
CSV_DIR = ROOT / "csv"
OUT_DIR = Path(__file__).resolve().parent
TZ = "Asia/Tokyo"
VARIANTS = ["direct", "tailscale"]
ENV_JA = {"wifi_home": "自宅 Wi-Fi", "cellular": "モバイル回線", "wifi_other": "別の Wi-Fi"}


def csv_path(kind: str, variant: str, date: str) -> Path:
    """日付の CSV。端末から取り直した「… copy.csv」があれば、大きい方（＝続きまで入っている方）を使う"""
    cands = [p for p in (CSV_DIR / f"{kind}_{variant}_{date}.csv", CSV_DIR / f"{kind}_{variant}_{date} copy.csv") if p.exists()]
    if not cands:
        raise FileNotFoundError(CSV_DIR / f"{kind}_{variant}_{date}.csv")
    return max(cands, key=lambda p: p.stat().st_size)


def load(kind: str, variant: str, date: str) -> pd.DataFrame:
    df = pd.read_csv(csv_path(kind, variant, date))
    df["t"] = pd.to_datetime(df.epoch_ms, unit="ms", utc=True).dt.tz_convert(TZ)
    df["variant"] = variant
    return df


def home_ip(ping: pd.DataFrame) -> str | None:
    """Tailscale 側の外から見た IP（＝自宅の Exit Node）。Wi-Fi が自宅かどうかの判定にだけ使う"""
    ts = ping[(ping.variant == "tailscale") & ping.egress_ip.notna()]
    return ts.egress_ip.mode().iloc[0] if len(ts) else None


def env_of(df: pd.DataFrame, home: str | None) -> pd.Series:
    """cellular / wifi_home / wifi_other を決める。

    Direct の Wi-Fi で、外から見た IP が自宅と違えば「別の Wi-Fi」。
    経路の確認に失敗して IP が無い行は、同じアプリの直前の行に合わせる。
    Tailscale 側は常に自宅から出るので、同じ時刻の Direct の判定を使う（呼び出し側で上書き）。
    """
    env = pd.Series(np.where(df.network_type == "cellular", "cellular", None), index=df.index, dtype=object)
    wifi_known = (df.network_type == "wifi") & df.egress_ip.notna()
    env[wifi_known] = np.where(df.egress_ip[wifi_known] == home, "wifi_home", "wifi_other")
    order = df.sort_values(["variant", "t"]).index
    filled = env.loc[order].groupby(df.loc[order, "variant"]).ffill().fillna("wifi_home")
    return filled.reindex(df.index)


def clean(v):
    if v is None:
        return None
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        return None if np.isnan(v) else round(float(v), 2)
    return v


def rows_of(records):
    return [{k: clean(v) for k, v in r.items()} for r in records]


JOIN_GAP_S = 10  # 2 つのアプリの切断がこの秒数以内に続いていれば、同じ切断とみなす
KIND_JA = {"both": "両方", "direct": "Direct だけ", "tailscale": "Tailscale だけ"}


def group_outages(outages: list[dict]) -> list[dict]:
    """両方のアプリの切断を時刻順に並べ、重なる（または JOIN_GAP_S 秒以内に続く）ものを 1 つの切断にまとめる。

    まとめた中に 2 つのアプリが両方あれば both、片方だけなら direct / tailscale。
    """
    groups: list[dict] = []
    for o in sorted(outages, key=lambda r: r["start"]):
        a, b = datetime.fromisoformat(o["start"]), datetime.fromisoformat(o["end"])
        g = groups[-1] if groups else None
        if g and (a - g["_end"]).total_seconds() <= JOIN_GAP_S:
            g["_end"] = max(g["_end"], b)
            g["items"].append(o)
        else:
            groups.append({"_start": a, "_end": b, "items": [o]})
    out = []
    for g in groups:
        vs = {o["variant"] for o in g["items"]}
        sec = {v: sum(o["seconds"] for o in g["items"] if o["variant"] == v) for v in VARIANTS}
        out.append({
            "start": g["_start"].isoformat(timespec="seconds"), "end": g["_end"].isoformat(timespec="seconds"),
            "seconds": (g["_end"] - g["_start"]).total_seconds(),
            "kind": "both" if len(vs) == 2 else vs.pop(),
            "direct_s": sec["direct"], "tailscale_s": sec["tailscale"],
        })
    return out


def prepare(date: str):
    """1 日分の ping・速度・切断を読み、各行に回線の種類（env）を付けて返す"""
    P = pd.concat([load("ping", v, date) for v in VARIANTS], ignore_index=True)
    SP = pd.concat([load("speed", v, date) for v in VARIANTS], ignore_index=True)
    home = home_ip(P)

    P["env"] = env_of(P, home)
    SP["env"] = env_of(SP, home)
    # Tailscale 側の Wi-Fi は、同じ 10 秒枠の Direct の判定に合わせる
    d = P[P.variant == "direct"].copy()
    d["slot"] = d.t.dt.round("10s")
    slot_env = d.drop_duplicates("slot").set_index("slot").env
    for frame in (P, SP):
        m = (frame.variant == "tailscale") & (frame.network_type == "wifi")
        frame.loc[m, "env"] = frame.loc[m, "t"].dt.round("10s").map(slot_env).fillna("wifi_home").values
    return P, SP, load_outages(date)


def load_outages(date: str) -> list[dict]:
    """切れていた区間（経路の確認が失敗してから戻るまで）"""
    iso = lambda t: t.isoformat(timespec="seconds")
    outages = []
    for v in VARIANTS:
        e = load("events", v, date)
        start = None
        for _, r in e.iterrows():
            if r.event == "route_ng" and str(r.detail).startswith("trace"):
                start = r.t
            elif r.event == "route_ok" and start is not None:
                outages.append({"start": iso(start), "end": iso(r.t), "variant": v, "seconds": (r.t - start).total_seconds()})
                start = None
            elif r.event in ("service_stop", "service_start"):
                # 止める直前の測定の失敗が stop の後に記録されることがあるので、起動時にも区切る
                start = None
    outages.sort(key=lambda r: r["start"])
    return outages


def build(date: str) -> dict:
    P, SP, outages = prepare(date)
    iso = lambda t: t.isoformat(timespec="seconds")

    # 5 分ごとの ping
    P["bucket"] = P.t.dt.floor("5min")
    ping5 = []
    for (b, v), g in P.groupby(["bucket", "variant"]):
        ok = g[g.received > 0]
        s, r = g.sent.sum(), g.received.sum()
        ping5.append({
            "time": iso(b), "variant": v, "env": g.env.mode().iloc[0], "n": len(g),
            "loss_pct": 100 * (s - r) / s,
            "rtt_median": ok.rtt_median_ms.median() if len(ok) else None,
            "jitter_median": ok.jitter_ms.median() if len(ok) else None,
        })

    # 回線ごとのまとめ
    summary = []
    for (e, v), g in P.groupby(["env", "variant"]):
        ok = g[g.received > 0]
        s, r = g.sent.sum(), g.received.sum()
        sp = SP[(SP.env == e) & (SP.variant == v)]
        dl, ul = sp[sp.direction == "download"], sp[sp.direction == "upload"]
        summary.append({
            "env": e, "env_ja": ENV_JA[e], "variant": v, "rows": len(g),
            "start": iso(g.t.min()), "end": iso(g.t.max()),
            "loss_pct": 100 * (s - r) / s, "any_loss_pct": 100 * (g.received < g.sent).mean(),
            "rtt_median": ok.rtt_median_ms.median(), "rtt_min_median": ok.rtt_min_ms.median(),
            "jitter_median": ok.jitter_ms.median(),
            "dl_median": dl[dl.success].mbps.median(), "ul_median": ul[ul.success].mbps.median(),
            "dl_fail": int((~dl.success).sum()), "dl_tests": len(dl),
            "ul_fail": int((~ul.success).sum()), "ul_tests": len(ul),
        })

    # 通信速度（1 回ずつ）
    speed = []
    for _, x in SP.sort_values("t").iterrows():
        speed.append({
            "time": iso(x.t), "variant": x.variant, "env": x.env, "direction": x.direction,
            "mbps": x.mbps if x.success else None, "success": bool(x.success),
            "error": None if x.success else str(x.error).split(":")[0],
        })

    outage_groups = group_outages(outages)

    # 回線の区間（Direct の行から）
    d = P[P.variant == "direct"].sort_values("t")
    seg = (pd.Series(d.env.values) != pd.Series(d.env.values).shift()).cumsum().values
    segments = [{"start": iso(g.t.min()), "end": iso(g.t.max()), "env": g.env.iloc[0]} for _, g in d.groupby(seg)]

    return {
        "date": date,
        "range": [iso(P.t.min()), iso(P.t.max())],
        "ping5": rows_of(ping5), "summary": rows_of(summary), "speed": rows_of(speed),
        "outages": rows_of(outages), "outage_groups": outage_groups, "segments": segments, "env_ja": ENV_JA,
    }


# ---------------------------------------------------------------- 描画（JavaScript を使わず SVG を直接書く）
VARS_LABEL = {"direct": "Direct", "tailscale": "Tailscale"}
W = 1060


def esc(s) -> str:
    return html.escape(str(s), quote=True)


def num(v, digits=1) -> str:
    return "—" if v is None else f"{v:.{digits}f}"


def ts(s: str) -> datetime:
    return datetime.fromisoformat(s)


def hm(t: datetime) -> str:
    return t.strftime("%H:%M")


class Frame:
    def __init__(self, data, height, l=46, r=12, t=22, b=26):
        self.h, self.l, self.r, self.t, self.b = height, l, r, t, b
        self.T0 = ts(data["range"][0]) - timedelta(minutes=5)
        self.T1 = ts(data["range"][1]) + timedelta(minutes=5)
        self.parts: list[str] = []
        self.data = data

    @property
    def y0(self):
        return self.h - self.b

    def x(self, t: datetime) -> float:
        span = (self.T1 - self.T0).total_seconds()
        return self.l + (t - self.T0).total_seconds() / span * (W - self.l - self.r)

    def add(self, s: str):
        self.parts.append(s)

    def svg(self, label: str) -> str:
        return (f'<svg viewBox="0 0 {W} {self.h}" role="img" aria-label="{esc(label)}">'
                + "".join(self.parts) + "</svg>")

    def x_axis(self, y=None):
        y = self.y0 if y is None else y
        self.add(f'<line class="axis" x1="{self.l}" x2="{W - self.r}" y1="{y}" y2="{y}"/>')
        t = self.T0.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        while t <= self.T1:
            if t.hour % 2 == 0:
                x = self.x(t)
                self.add(f'<line class="axis" x1="{x:.1f}" x2="{x:.1f}" y1="{y}" y2="{y + 5}"/>'
                         f'<text x="{x:.1f}" y="{y + 18}" text-anchor="middle">{hm(t)}</text>')
            t += timedelta(hours=1)

    def y_grid(self, ticks, yfun, fmt):
        for v in ticks:
            y = yfun(v)
            self.add(f'<line class="gridl" x1="{self.l}" x2="{W - self.r}" y1="{y:.1f}" y2="{y:.1f}"/>'
                     f'<text x="{self.l - 6}" y="{y + 4:.1f}" text-anchor="end">{fmt(v)}</text>')

    def bands(self, gaps=()):
        hgt = self.y0 - self.t
        for s in self.data["segments"]:
            if s["env"] != "cellular":
                continue
            x0, x1 = self.x(ts(s["start"])), self.x(ts(s["end"]))
            self.add(f'<rect class="band" x="{x0:.1f}" y="{self.t}" width="{max(1, x1 - x0):.1f}" height="{hgt}"/>')
        for a, b in gaps:
            x0, x1 = self.x(a), self.x(b)
            self.add(f'<rect class="gap" x="{x0:.1f}" y="{self.t}" width="{max(1, x1 - x0):.1f}" height="{hgt}"/>')
            if x1 - x0 > 34:
                self.add(f'<text x="{(x0 + x1) / 2:.1f}" y="{self.t + 14}" text-anchor="middle">記録なし</text>')


def log_scale(lo, hi, top, bottom):
    a, b = math.log(lo), math.log(hi)
    return lambda v: bottom - (math.log(min(max(v, lo), hi)) - a) / (b - a) * (bottom - top)


def ping_gaps(data):
    times = sorted({ts(r["time"]) for r in data["ping5"]})
    return [(p + timedelta(minutes=5), q) for p, q in zip(times, times[1:]) if q - p > timedelta(minutes=15)]


def line_chart(data, field, unit, log):
    f = Frame(data, 210)
    rows = data["ping5"]
    vals = [r[field] for r in rows if r[field] is not None and r[field] > 0]
    if log:
        lo, hi = max(3, min(vals) * 0.8), max(vals) * 1.15
        y = log_scale(lo, hi, f.t, f.y0)
        ticks = [t for t in (5, 10, 20, 50, 100, 200, 500, 1000, 2000) if lo <= t <= hi]
    else:
        top = max(5, max(vals, default=0))
        step = next(s for s in (1, 2, 5, 10, 20, 25, 50) if top / s <= 5)
        hi = math.ceil(top / step) * step
        y = lambda v: f.y0 - v / hi * (f.y0 - f.t)
        ticks = list(range(0, int(hi) + 1, step))
    f.bands(ping_gaps(data))
    f.y_grid(ticks, y, lambda v: f"{v:g}%" if unit == "%" else f"{v:g}")
    if unit != "%":
        f.add(f'<text x="{f.l - 6}" y="{f.t - 8}" text-anchor="end">{unit}</text>')
    f.x_axis()
    by = {v: sorted(((ts(r["time"]), r) for r in rows if r["variant"] == v), key=lambda p: p[0]) for v in VARIANTS}
    for v in VARIANTS:
        d, prev = [], None
        for t, r in by[v]:
            val = r[field]
            if val is None:
                prev = None
                continue
            cmd = "L" if prev is not None and t - prev <= timedelta(minutes=15) else "M"
            d.append(f"{cmd}{f.x(t):.1f},{y(val):.1f}")
            prev = t
        f.add(f'<path class="s-{v}" d="{"".join(d)}"/>')
    # マウスを乗せると値が出る縦の帯（<title> を使うので JavaScript は要らない）
    look = {v: {t: r for t, r in by[v]} for v in VARIANTS}
    colw = f.x(f.T0 + timedelta(minutes=5)) - f.x(f.T0)
    fmt = lambda r: "—" if r is None or r[field] is None else f"{num(r[field])} {unit}"
    for t in sorted(set(look["direct"]) | set(look["tailscale"])):
        rd, rt = look["direct"].get(t), look["tailscale"].get(t)
        env = ENV_JA.get((rd or rt)["env"], "")
        tip = f"{hm(t)}〜（{env}）\nDirect {fmt(rd)}\nTailscale {fmt(rt)}"
        f.add(f'<rect class="hov" x="{f.x(t):.1f}" y="{f.t}" width="{colw:.2f}" height="{f.y0 - f.t}"><title>{esc(tip)}</title></rect>')
    return f.svg(f"{field} の 5 分ごとの推移")


def outage_chart(data):
    f = Frame(data, 150, l=104, t=14)
    f.bands()
    kinds = ["both", "direct", "tailscale"]
    inner = f.y0 - f.t
    row = inner / len(kinds)
    bh = row * 0.62
    ypos = {k: f.t + row * i + (row - bh) / 2 for i, k in enumerate(kinds)}
    for k in kinds:
        f.add(f'<text x="{f.l - 8}" y="{ypos[k] + bh / 2 + 4:.1f}" text-anchor="end">{KIND_JA[k]}</text>')
    f.x_axis()
    for g in data["outage_groups"]:
        a, b = ts(g["start"]), ts(g["end"])
        x0, x1 = f.x(a), f.x(b)
        lines = [f"{KIND_JA[g['kind']]}　{hm(a)}〜{hm(b)}（{round(g['seconds'])} 秒）"]
        for v in VARIANTS:
            lines.append(f"{VARS_LABEL[v]} {round(g[v + '_s'])} 秒" if g[v + "_s"] else f"{VARS_LABEL[v]} 切れていない")
        cls = "f-both" if g["kind"] == "both" else f"f-{g['kind']}"
        f.add(f'<rect class="{cls} pt" x="{x0:.1f}" y="{ypos[g["kind"]]:.1f}" width="{max(2, x1 - x0):.1f}" height="{bh:.1f}"><title>{esc(chr(10).join(lines))}</title></rect>')
    return f.svg("通信が切れていた区間（両方か片方だけか）")


def outage_table(data) -> str:
    trs = []
    for k in ["both", "direct", "tailscale"]:
        gs = [g for g in data["outage_groups"] if g["kind"] == k]
        tot = sum(g["seconds"] for g in gs)
        lg = max(gs, key=lambda g: g["seconds"], default=None)
        longest = f"{round(lg['seconds'])} 秒（{hm(ts(lg['start']))}〜）" if lg else "—"
        sw = '<i class="sw both"></i>' if k == "both" else f'<i class="sw {k}"></i>'
        trs.append(f'<tr><td>{sw} {KIND_JA[k]}</td><td>{len(gs)} 回</td><td>{tot / 60:.1f} 分</td><td>{longest}</td></tr>')
    return "".join(trs)


def speed_chart(data, direction):
    f = Frame(data, 220, b=46)
    rows = [r for r in data["speed"] if r["direction"] == direction]
    ok = [r["mbps"] for r in rows if r["success"] and r["mbps"]]
    lo, hi = max(0.1, (min(ok) if ok else 1) * 0.8), (max(ok) if ok else 10) * 1.2
    y = log_scale(lo, hi, f.t, f.y0)
    f.bands()
    f.y_grid([t for t in (0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500) if lo <= t <= hi], y, lambda v: f"{v:g}")
    f.add(f'<text x="{f.l - 6}" y="{f.t - 8}" text-anchor="end">Mbps</text>')
    f.x_axis()
    fail_y = f.y0 + 32
    f.add(f'<text x="{f.l - 6}" y="{fail_y + 4}" text-anchor="end">失敗</text>')
    for r in rows:
        t = ts(r["time"])
        x = f.x(t)
        head = f"{VARS_LABEL[r['variant']]}　{hm(t)}（{ENV_JA.get(r['env'], r['env'])}）"
        if r["success"] and r["mbps"]:
            tip = f"{head}\n{num(r['mbps'])} Mbps"
            f.add(f'<circle class="f-{r["variant"]} pt" cx="{x:.1f}" cy="{y(r["mbps"]):.1f}" r="3.4" opacity="0.85"><title>{esc(tip)}</title></circle>')
        else:
            tip = f"{head}\n失敗（{r['error'] or '不明'}）"
            f.add(f'<text class="f-{r["variant"]}" x="{x:.1f}" y="{fail_y + 4}" text-anchor="middle"><title>{esc(tip)}</title>✕</text>')
    return f.svg(f"{direction} の通信速度")


def render(data: dict, template: str) -> str:
    find = lambda e, v: next((r for r in data["summary"] if r["env"] == e and r["variant"] == v), None)
    cd, ct = find("cellular", "direct"), find("cellular", "tailscale")
    hd, ht = find("wifi_home", "direct"), find("wifi_home", "tailscale")

    lead = []
    if cd and ct:
        ratio = ct["loss_pct"] / cd["loss_pct"] if cd["loss_pct"] else None
        lead.append(f"モバイル回線では、Tailscale の ping のロス率が <b>{num(ct['loss_pct'])}%</b>、Direct が <b>{num(cd['loss_pct'])}%</b>"
                    + (f"（約 {num(ratio)} 倍）" if ratio else "")
                    + f"。応答時間の中央値は {num(ct['rtt_median'], 0)}ms と {num(cd['rtt_median'], 0)}ms でした。")
    if hd and ht:
        lead.append(f"自宅 Wi-Fi では、ロス率 {num(hd['loss_pct'])}%（Direct）と {num(ht['loss_pct'])}%（Tailscale）、"
                    f"応答時間 {num(hd['rtt_median'], 0)}ms と {num(ht['rtt_median'], 0)}ms でした。")

    kpi_env = "cellular" if cd and ct else "wifi_home"
    kpi_title = (f"モバイル回線での比較（{hm(ts(ct['start']))}〜{hm(ts(ct['end']))} の中で）"
                 if kpi_env == "cellular" else "自宅 Wi-Fi での比較")
    kpis = []
    for title, sub, field, unit in [
        ("ping のロス率", "送った ping のうち返ってこなかった割合", "loss_pct", "%"),
        ("ping の応答時間", "各回の中央値の、さらに中央値", "rtt_median", "ms"),
        ("ジッター", "続けて返った応答時間の差の平均（中央値）", "jitter_median", "ms"),
        ("ダウンロード", "成功した回の中央値", "dl_median", "Mbps"),
        ("アップロード", "成功した回の中央値", "ul_median", "Mbps"),
    ]:
        rows = "".join(
            f'<div class="kpi"><span class="name"><i class="sw {v}"></i>{VARS_LABEL[v]}</span>'
            f'<span><span class="val">{num((find(kpi_env, v) or {}).get(field))}</span><span class="unit">{unit}</span></span></div>'
            for v in VARIANTS)
        kpis.append(f'<div class="card"><h3>{title}</h3><p class="sub">{sub}</p>{rows}</div>')

    order = {"cellular": 0, "wifi_home": 1, "wifi_other": 2}
    trs = []
    for r in sorted(data["summary"], key=lambda r: (order[r["env"]], r["variant"])):
        cells = [r["env_ja"], VARS_LABEL[r["variant"]], f"{hm(ts(r['start']))}〜{hm(ts(r['end']))}",
                 num(r["loss_pct"]), num(r["any_loss_pct"]), num(r["rtt_median"]), num(r["rtt_min_median"]),
                 num(r["jitter_median"]), num(r["dl_median"]), num(r["ul_median"]),
                 f"{r['dl_fail']}/{r['dl_tests']}", f"{r['ul_fail']}/{r['ul_tests']}"]
        trs.append("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in cells) + "</tr>")

    r0, r1 = ts(data["range"][0]), ts(data["range"][1])
    out = {
        "__RANGE__": f"{data['date']} {hm(r0)}〜{hm(r1)}",
        "__LEAD__": "".join(lead),
        "__KPI_TITLE__": kpi_title,
        "__KPIS__": "".join(kpis),
        "__CHART_RTT__": line_chart(data, "rtt_median", "ms", True),
        "__CHART_LOSS__": line_chart(data, "loss_pct", "%", False),
        "__CHART_JITTER__": line_chart(data, "jitter_median", "ms", True),
        "__CHART_OUTAGE__": outage_chart(data),
        "__OUTAGE_ROWS__": outage_table(data),
        "__JOIN_GAP__": str(JOIN_GAP_S),
        "__CHART_DL__": speed_chart(data, "download"),
        "__CHART_UL__": speed_chart(data, "upload"),
        "__SUMMARY_ROWS__": "".join(trs),
        "__DATE__": data["date"],
    }
    for k, v in out.items():
        template = template.replace(k, v)
    return template


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: uv run analysis/build_report.py YYYY-MM-DD")
    date = sys.argv[1]
    data = build(date)
    template = (OUT_DIR / "report_template.html").read_text(encoding="utf-8")
    out = OUT_DIR / date / "report.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(data, template), encoding="utf-8")
    print(out)


if __name__ == "__main__":
    main()
