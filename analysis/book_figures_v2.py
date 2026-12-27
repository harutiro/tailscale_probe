"""本（Tailscale の本）第 3 章のグラフ（2 週間版）。どこを見ればよいかを色の帯と注記で示す。

使い方:
    uv run --with pandas --with matplotlib python analysis/book_figures_v2.py 2026-12-13 2026-12-27
    → analysis/book_figures/v2_*.png

- 集計は week_report.py の collect / add_dur をそのまま使う
- 色はダイレクト=青、VPN 経由=オレンジ、両方とも切れた=灰色（第 1 版と同じ）
"""
import importlib.util
import sys
from datetime import date as Date, timedelta
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib import font_manager  # noqa: E402
import pandas as pd  # noqa: E402

HERE = Path(__file__).resolve().parent
for f in (HERE / "fonts").glob("*.ttf"):
    font_manager.fontManager.addfont(str(f))
plt.rcParams.update({
    "font.family": "Noto Sans JP", "font.size": 15, "axes.titlesize": 18, "axes.titleweight": "bold",
    "axes.spines.top": False, "axes.spines.right": False, "axes.edgecolor": "#888888",
    "axes.grid": True, "grid.color": "#e5e5e5", "grid.linewidth": 0.8, "axes.axisbelow": True,
    "xtick.color": "#444444", "ytick.color": "#444444", "savefig.dpi": 200, "savefig.bbox": "tight",
})
BLUE, ORANGE, GRAY, BAND, HL = "#2a6fdb", "#e8730c", "#555555", "#d9d9d9", "#fff1c9"
TEXT = "#222222"

spec = importlib.util.spec_from_file_location("week_report", HERE / "week_report.py")
wr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wr)


def loss(g):
    s = g.sent.sum()
    return 100 * (s - g.received.sum()) / s if s else float("nan")


WD = "月火水木金土日"


def label(d, wd=False):
    x = Date.fromisoformat(d)
    return f"{x.month}/{x.day}" + (f"（{WD[x.weekday()]}）" if wd else "")


def note(ax, x, y, text, key=False, fontsize_=15, **kw):
    ax.annotate(text, (x, y), fontsize=fontsize_, multialignment="left", fontweight="bold", color=TEXT, ha=kw.pop("ha", "left"),
                bbox=dict(boxstyle="round,pad=0.45", fc="#FFF4C2" if key else "white", ec="#333333", lw=1.2), **kw)


def fig_daily_loss(P, dates, out):
    """App Split Tunneling：モバイル回線の日ごとのロス率。2 本の線の差を塗る。測っていない日は線を切る"""
    D = P[(P.env == "cellular")]
    days = [d for d in dates if D[(D.day == d) & (D.variant == "direct")].dur.sum() >= 3600]
    idx = {d: i for i, d in enumerate(dates)}
    fig, ax = plt.subplots(figsize=(9, 4.4))
    runs, cur = [], []
    for d in days:
        if cur and idx[d] != idx[cur[-1]] + 1:
            runs.append(cur); cur = []
        cur.append(d)
    runs.append(cur)
    res = {}
    for r in runs:
        xs = [idx[d] for d in r]
        dl = [loss(D[(D.day == d) & (D.variant == "direct")]) for d in r]
        tl = [loss(D[(D.day == d) & (D.variant == "tailscale")]) for d in r]
        res.update({d: (x, y) for d, x, y in zip(r, dl, tl)})
        ax.fill_between(xs, dl, tl, color=ORANGE, alpha=0.15, lw=0)
        ax.plot(xs, tl, color=ORANGE, lw=2.5, marker="o", ms=7)
        ax.plot(xs, dl, color=BLUE, lw=2.5, marker="s", ms=6)
    last = days[-1]
    ax.text(idx[last] + 0.3, res[last][1], "VPN 経由", color=ORANGE, fontweight="bold", va="center")
    ax.text(idx[last] + 0.3, res[last][0] + 0.9, "ダイレクト", color=BLUE, fontweight="bold", va="center")
    ta, da = loss(D[D.variant == "tailscale"]), loss(D[D.variant == "direct"])
    note(ax, 0.0, 23.0, f"帯が VPN を通したぶん。\n通算：ダイレクト {da:.1f}%\n　　　VPN 経由 {ta:.1f}%", key=True, va="top")
    note(ax, idx["2026-12-26"] - 0.4, 23.0, "回線ごとの切断が\n0 回だった 2 日。\nダイレクトはほぼ 0%", va="top", ha="right")
    ax.set_xticks([idx[d] for d in days], [f"{Date.fromisoformat(d).day}\n{WD[Date.fromisoformat(d).weekday()]}" for d in days])
    ax.set_xlabel("2026 年 12 月の日付")
    ax.set_xlim(-0.5, len(dates) + 1.2)
    ax.set_ylim(0, 24)
    ax.set_ylabel("パケットロス率（%）")
    ax.set_title("モバイル回線のパケットロス率（日ごと）", loc="left")
    fig.savefig(out)
    plt.close(fig)
    return dict(direct_all=da, vpn_all=ta)


def fig_outages(P, groups, dates, out):
    """App Split Tunneling：モバイル回線で切れた時刻。VPN 経由だけ（オレンジ）とダイレクトだけ（青）を見比べる"""
    G = [g for g in groups if g["env"] == "cellular"]
    D = P[P.variant == "direct"].sort_values("t")
    days = [d for d in dates if any(g["day"] == d for g in G)]
    fig, ax = plt.subplots(figsize=(9, 0.42 * len(days) + 1.8))
    ax.axvspan(7.8, 9.2, color=HL, lw=0, zorder=0)
    hrs = lambda t: t.hour + t.minute / 60 + t.second / 3600
    for i, d in enumerate(days):
        dd = D[D.day == d]
        cell = (dd.env == "cellular").astype(int)
        run = (cell.diff() != 0).cumsum()
        for _, g in dd[cell == 1].groupby(run[cell == 1]):
            ax.barh(i, hrs(g.t.iloc[-1]) - hrs(g.t.iloc[0]), left=hrs(g.t.iloc[0]), height=0.8, color=BAND, lw=0)
        for g in [g for g in G if g["day"] == d]:
            a, b = pd.Timestamp(g["start"]), pd.Timestamp(g["end"])
            col = {"tailscale": ORANGE, "direct": BLUE, "both": GRAY}[g["kind"]]
            ax.barh(i, max(0.06, hrs(b) - hrs(a)), left=hrs(a), height=0.55, color=col, lw=0)
    ax.set_yticks(range(len(days)), [label(d, wd=True) for d in days])
    ax.invert_yaxis()
    ax.set_xlim(0, 24)
    ax.set_xticks(range(0, 25, 3), [f"{h}時" for h in range(0, 25, 3)])
    ax.grid(axis="y", visible=False)
    n = {k: sum(g["kind"] == k for g in G) for k in ("tailscale", "direct", "both")}
    ax.set_title("モバイル回線で通信が切れた時刻（2 週間）", loc="left")
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in (ORANGE, BLUE, GRAY, BAND)]
    ax.legend(handles, [f"VPN 経由だけ（{n['tailscale']} 回）", f"ダイレクトだけ（{n['direct']} 回）", f"回線ごと（{n['both']} 回）", "モバイル回線を使っていた時間"],
              loc="upper center", bbox_to_anchor=(0.5, -0.07), ncol=2, frameon=False, fontsize=14)
    fig.savefig(out)
    plt.close(fig)
    return n


def fig_hourly(P, groups, out):
    """通勤時間帯：モバイル回線が回線ごと切れた回数を時間帯ごとに数える。朝 8 時台を強調する"""
    G = pd.DataFrame([g for g in groups if g["env"] == "cellular" and g["kind"] == "both"])
    G["hour"] = pd.to_datetime(G.start).dt.hour
    hours = list(range(24))
    cnt = [int((G.hour == h).sum()) for h in hours]
    top = max(range(24), key=lambda h: cnt[h])
    second = sorted(cnt, reverse=True)[1]
    fig, ax = plt.subplots(figsize=(9, 4.2))
    ax.bar(hours, cnt, width=0.75, color=["#c0392b" if h == top else "#b9b9b9" for h in hours], lw=0)
    for h in hours:
        if cnt[h] >= second * 0.9:
            ax.text(h, cnt[h] + 1.2, str(cnt[h]), ha="center", fontsize=14, color=TEXT)
    note(ax, top + 1.3, cnt[top] * 0.95, "平日の朝の通勤（8 時台）に集中", key=True, va="top")
    ax.set_xticks(hours[::2], [str(h) for h in hours[::2]])
    ax.set_xlim(-0.6, 23.6)
    ax.set_ylim(0, cnt[top] * 1.15)
    ax.grid(axis="x", visible=False)
    ax.set_xlabel("時刻（時台）")
    ax.set_ylabel("回線ごと切れた回数")
    ax.set_title("モバイル回線が切れた回数（時間帯ごと・2 週間）", loc="left")
    fig.savefig(out)
    plt.close(fig)
    return dict(counts=cnt, top=top, second=second)


def main():
    a, b = Date.fromisoformat(sys.argv[1]), Date.fromisoformat(sys.argv[2])
    dates = [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]
    P, SP, groups = wr.collect(dates)
    P = wr.add_dur(P)
    out = HERE / "book_figures"
    out.mkdir(exist_ok=True)
    print(fig_daily_loss(P, dates, out / "v2_cellular_daily_loss.png"))
    print(fig_outages(P, groups, dates, out / "v2_outage_timeline.png"))
    print(fig_hourly(P, groups, out / "v2_hourly_outages.png"))


if __name__ == "__main__":
    main()
