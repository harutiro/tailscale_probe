package net.harutiro.tsprobe.probe

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.telephony.TelephonyManager
import androidx.core.content.ContextCompat
import java.net.HttpURLConnection
import java.net.URL

data class RouteInfo(
    /** このアプリの通信が VPN（Tailscale）を通っているか */
    val vpnActive: Boolean?,
    /** VPN を除いた下の回線の種類（cellular / wifi / ethernet など） */
    val networkType: String,
    /** モバイル回線の種類（LTE / NR など）。READ_PHONE_STATE が無いときは null */
    val radioType: String?,
    /** 外から見た IP（1.1.1.1/cdn-cgi/trace の ip=） */
    val egressIp: String?,
    /** 通った Cloudflare の拠点（colo=） */
    val colo: String?,
    val routeOk: Boolean,
    val reason: String?,
)

/**
 * 測定が期待した経路を通っているかを確かめる。
 * Tailscale が切れると、tailscale 側のアプリも何も言わずに普通の回線へ流れるため、毎回確認する。
 */
class RouteChecker(
    private val context: Context,
    private val expectVpn: Boolean,
) {
    /**
     * @param expectedExitIp Exit Node（自宅）の外から見た IP。空なら IP の照合はしない
     */
    fun check(expectedExitIp: String): RouteInfo {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        // activeNetwork はこのアプリ（UID）にとっての既定の回線を返す。
        // スプリットトンネルで除外されたアプリには VPN ではない回線が返る。
        val caps = cm.activeNetwork?.let { cm.getNetworkCapabilities(it) }
        val vpn = caps?.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
        val type = caps?.let { describeTransports(it) } ?: "none"
        val radio = radioType()

        val trace = runCatching { fetchTrace() }
        val ip = trace.getOrNull()?.get("ip")
        val colo = trace.getOrNull()?.get("colo")

        val problems = buildList {
            if (vpn == null) add("no active network")
            else if (vpn != expectVpn) add(if (expectVpn) "VPN is not active" else "VPN is active")
            trace.exceptionOrNull()?.let { add("trace failed: ${it.javaClass.simpleName}") }
            val expected = expectedExitIp.trim()
            if (expected.isNotEmpty() && ip != null) {
                if (expectVpn && ip != expected) add("egress $ip != exit node $expected")
                if (!expectVpn && ip == expected) add("egress is exit node IP")
            }
        }
        return RouteInfo(
            vpnActive = vpn,
            networkType = type,
            radioType = radio,
            egressIp = ip,
            colo = colo,
            routeOk = problems.isEmpty(),
            reason = problems.joinToString("; ").ifEmpty { null },
        )
    }

    private fun describeTransports(caps: NetworkCapabilities): String {
        val names = buildList {
            if (caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) add("cellular")
            if (caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) add("wifi")
            if (caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) add("ethernet")
        }
        return names.joinToString("+").ifEmpty { if (caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) "vpn-only" else "other" }
    }

    @Suppress("MissingPermission")
    private fun radioType(): String? {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_PHONE_STATE) != PackageManager.PERMISSION_GRANTED) {
            return null
        }
        val tm = context.getSystemService(TelephonyManager::class.java) ?: return null
        return runCatching { networkTypeName(tm.dataNetworkType) }.getOrNull()
    }

    private fun fetchTrace(): Map<String, String> {
        val conn = (URL("https://1.1.1.1/cdn-cgi/trace").openConnection() as HttpURLConnection).apply {
            connectTimeout = 5000
            readTimeout = 5000
            useCaches = false
        }
        try {
            return parseTrace(conn.inputStream.bufferedReader().use { it.readText() })
        } finally {
            conn.disconnect()
        }
    }

    companion object {
        fun parseTrace(body: String): Map<String, String> = body.lineSequence()
            .mapNotNull { line ->
                val i = line.indexOf('=')
                if (i <= 0) null else line.substring(0, i).trim() to line.substring(i + 1).trim()
            }
            .toMap()

        fun networkTypeName(type: Int): String = when (type) {
            TelephonyManager.NETWORK_TYPE_NR -> "NR"
            TelephonyManager.NETWORK_TYPE_LTE -> "LTE"
            TelephonyManager.NETWORK_TYPE_HSPAP, TelephonyManager.NETWORK_TYPE_HSPA,
            TelephonyManager.NETWORK_TYPE_HSDPA, TelephonyManager.NETWORK_TYPE_HSUPA,
            TelephonyManager.NETWORK_TYPE_UMTS -> "3G"
            TelephonyManager.NETWORK_TYPE_IWLAN -> "IWLAN"
            TelephonyManager.NETWORK_TYPE_UNKNOWN -> "UNKNOWN"
            else -> "TYPE_$type"
        }
    }
}
