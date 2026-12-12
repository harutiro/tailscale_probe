# TailscaleProbe

Android で Tailscale（Exit Node）を通したときの通信が安定しているかを確かめるアプリ。
同じソースから 2 つのアプリを作り、普通の回線と Tailscale の経路で同じ測定を同時に続けて CSV に残す。

| アプリ | パッケージ名 | Tailscale の設定 |
|---|---|---|
| TS Probe (Direct) | `net.harutiro.tsprobe.direct` | スプリットトンネルで**除外する** |
| TS Probe (Tailscale) | `net.harutiro.tsprobe.tailscale` | 除外しない（Exit Node を通る） |

## 測定内容
- **ping**（既定 30 秒ごと、2 つのアプリで同じ時刻）：1.1.1.1 へ 10 発・0.5 秒おき。ロス率、応答時間（最小・平均・中央値・最大）、ジッター（続けて返った応答時間の差の絶対値の平均）、標準偏差、1.1.1.1:443 への TCP 接続時間
- **通信速度**（既定 15 分ごと）：speed.cloudflare.com でダウンロード 5MB・アップロード 1MB。2 つのアプリで半周期（7 分 30 秒）ずらす
- **経路の確認**（毎回）：VPN を通っているか、`https://1.1.1.1/cdn-cgi/trace` で外から見た IP と Cloudflare の拠点。期待と違えば `route_ok=false` を書き、通知する

## データ量の目安（既定の設定）
- 1 アプリ 1 日 約 0.6GB、2 アプリで約 1.2GB、1 週間で約 8.4GB
- 通信速度の間隔を 5 分にすると、2 アプリで 1 日約 3.5GB

## ビルド
```bash
./gradlew assembleDirectDebug assembleTailscaleDebug
# app/build/outputs/apk/{direct,tailscale}/debug/*.apk
./gradlew testDirectDebugUnitTest
```

## 使い方
1. 2 つの APK をインストールする
2. Tailscale アプリで Exit Node（自宅）を選ぶ
3. Tailscale の設定 → スプリットトンネル（アプリごとの設定）で **TS Probe (Direct) を除外**する
4. 各アプリを開いて「準備」をすべて済ませる（**電池の最適化から外すのは必須**。外さないと画面が消えている間に測定が止まる）
5. 任意：設定に Exit Node の外から見た IP を入れる（2 つのアプリで同じ値）
6. 両方のアプリで「測定を開始」
7. 最初の数回の結果で、Direct は `vpn_active=false`、Tailscale は `vpn_active=true` かつ外から見た IP が自宅の IP になっていることを確かめる

## CSV
保存先：`内部ストレージ/Download/TailscaleProbe/`（日ごと・アプリごと）

- `ping_<variant>_<日付>.csv`
- `speed_<variant>_<日付>.csv`（1 回の測定でダウンロード・アップロードの 2 行）
- `events_<variant>_<日付>.csv`（開始・停止・再起動・経路の変化・回線の切り替わり・エラー）

共通の列：`timestamp, epoch_ms, variant, network_type, radio_type, vpn_active, egress_ip, colo, route_ok, route_reason`

## 注意
- 経路の確認（HTTPS）を ping の直前に行うので、ping はモバイル回線が起きている状態での値になる（待機状態からの立ち上がりの遅れは含まない）
- 自分の通信速度の測定中は、自分の ping は終わるまで待つ（実際の時刻で記録される）
- `radio_type` は 5G NSA でも `LTE` と出ることがある
- アプリを入れ直すと、前に作った CSV に追記できず、別名のファイルができることがある
