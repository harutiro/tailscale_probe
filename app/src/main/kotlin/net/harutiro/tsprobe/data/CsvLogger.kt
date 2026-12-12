package net.harutiro.tsprobe.data

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.provider.MediaStore
import net.harutiro.tsprobe.probe.PingResult
import net.harutiro.tsprobe.probe.RouteInfo
import net.harutiro.tsprobe.probe.SpeedResult
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * Download/TailscaleProbe/ に、日ごと・種類ごとの CSV を追記していく。
 * 2 つのアプリで同じ列を書くので、PC でそのまま結合して比べられる。
 */
class CsvLogger(private val context: Context, private val variant: String) {

    private val uriCache = mutableMapOf<String, Uri>()

    @Synchronized
    fun logPing(at: OffsetDateTime, route: RouteInfo, ping: PingResult) {
        val s = ping.stats
        append(
            kind = "ping", at = at, header = PING_HEADER,
            values = common(at, route) + listOf(
                ping.method, s.sent, s.received, s.lossPct, s.rttMin, s.rttAvg, s.rttMedian, s.rttMax,
                s.jitter, s.rttStddev, ping.tcpConnectMs, ping.error,
            ),
        )
    }

    @Synchronized
    fun logSpeed(at: OffsetDateTime, route: RouteInfo, r: SpeedResult) {
        append(
            kind = "speed", at = at, header = SPEED_HEADER,
            values = common(at, route) + listOf(
                r.direction, r.bytes, r.connectMs, r.ttfbMs, r.transferMs, r.totalMs, r.mbps, r.success, r.error,
            ),
        )
    }

    /** サービスの開始・停止など。記録の空白（アプリが止まっていた時間）を見分けるのに使う */
    @Synchronized
    fun logEvent(event: String, detail: String? = null) {
        val at = now()
        append(
            kind = "events", at = at, header = EVENT_HEADER,
            values = listOf(format(at), at.toInstant().toEpochMilli(), variant, event, detail),
        )
    }

    private fun common(at: OffsetDateTime, route: RouteInfo): List<Any?> = listOf(
        format(at), at.toInstant().toEpochMilli(), variant, route.networkType, route.radioType,
        route.vpnActive, route.egressIp, route.colo, route.routeOk, route.reason,
    )

    private fun append(kind: String, at: OffsetDateTime, header: List<String>, values: List<Any?>) {
        val name = "${kind}_${variant}_${at.toLocalDate()}.csv"
        val line = toCsvLine(values)
        val ok = runCatching { write(name, header, line) }.getOrDefault(false)
        if (!ok) {
            // ファイルが PC などから消された場合は、探し直して（無ければ作り直して）もう一度書く
            uriCache.remove(name)
            if (!write(name, header, line)) error("cannot open $name")
        }
    }

    private fun write(name: String, header: List<String>, line: String): Boolean {
        val (uri, isNew) = findOrCreate(name)
        val text = if (isNew) toCsvLine(header) + line else line
        val out = context.contentResolver.openOutputStream(uri, "wa") ?: return false
        out.use { it.write(text.toByteArray(Charsets.UTF_8)) }
        return true
    }

    /** @return ファイルの URI と、新しく作ったか（ヘッダーを書く必要があるか） */
    private fun findOrCreate(name: String): Pair<Uri, Boolean> {
        uriCache[name]?.let { return it to false }
        val resolver = context.contentResolver
        val collection = MediaStore.Downloads.EXTERNAL_CONTENT_URI
        resolver.query(
            collection,
            arrayOf(MediaStore.MediaColumns._ID),
            "${MediaStore.MediaColumns.DISPLAY_NAME}=? AND ${MediaStore.MediaColumns.RELATIVE_PATH}=?",
            arrayOf(name, RELATIVE_DIR),
            null,
        )?.use { c ->
            if (c.moveToFirst()) {
                val uri = Uri.withAppendedPath(collection, c.getLong(0).toString())
                uriCache[name] = uri
                return uri to false
            }
        }
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            put(MediaStore.MediaColumns.MIME_TYPE, "text/csv")
            put(MediaStore.MediaColumns.RELATIVE_PATH, RELATIVE_DIR)
        }
        val uri = resolver.insert(collection, values) ?: error("cannot create $name")
        uriCache[name] = uri
        return uri to true
    }

    companion object {
        const val RELATIVE_DIR = "Download/TailscaleProbe/"

        private val COMMON_HEADER = listOf(
            "timestamp", "epoch_ms", "variant", "network_type", "radio_type",
            "vpn_active", "egress_ip", "colo", "route_ok", "route_reason",
        )
        val PING_HEADER = COMMON_HEADER + listOf(
            "method", "sent", "received", "loss_pct", "rtt_min_ms", "rtt_avg_ms", "rtt_median_ms", "rtt_max_ms",
            "jitter_ms", "rtt_stddev_ms", "tcp_connect_ms", "error",
        )
        val SPEED_HEADER = COMMON_HEADER + listOf(
            "direction", "bytes", "connect_ms", "ttfb_ms", "transfer_ms", "total_ms", "mbps", "success", "error",
        )
        val EVENT_HEADER = listOf("timestamp", "epoch_ms", "variant", "event", "detail")

        private val TS_FORMAT: DateTimeFormatter = DateTimeFormatter.ISO_OFFSET_DATE_TIME

        fun now(): OffsetDateTime = OffsetDateTime.now(ZoneId.systemDefault())

        fun format(at: OffsetDateTime): String = at.withNano(at.nano / 1_000_000 * 1_000_000).format(TS_FORMAT)

        fun toCsvLine(values: List<Any?>): String = values.joinToString(",", postfix = "\n") { cell(it) }

        private fun cell(v: Any?): String = when (v) {
            null -> ""
            is Double -> if (v.isNaN()) "" else String.format(Locale.ROOT, "%.3f", v)
            is Float -> String.format(Locale.ROOT, "%.3f", v)
            else -> {
                val s = v.toString()
                if (s.any { it == ',' || it == '"' || it == '\n' || it == '\r' }) {
                    "\"" + s.replace("\"", "\"\"") + "\""
                } else {
                    s
                }
            }
        }
    }
}
