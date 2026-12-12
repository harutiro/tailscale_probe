package net.harutiro.tsprobe.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.IBinder
import android.os.PowerManager
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import net.harutiro.tsprobe.BuildConfig
import net.harutiro.tsprobe.MainActivity
import net.harutiro.tsprobe.ProbeState
import net.harutiro.tsprobe.R
import net.harutiro.tsprobe.data.CsvLogger
import net.harutiro.tsprobe.data.ProbeConfig
import net.harutiro.tsprobe.data.ProbeSettings
import net.harutiro.tsprobe.probe.PingProber
import net.harutiro.tsprobe.probe.PingResult
import net.harutiro.tsprobe.probe.RouteChecker
import net.harutiro.tsprobe.probe.RouteInfo
import net.harutiro.tsprobe.probe.SpeedResult
import net.harutiro.tsprobe.probe.SpeedTester
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * バックグラウンドで測定を続けるフォアグラウンドサービス。
 *
 * - ping：ping の間隔ごと（既定 30 秒）。2 つのアプリで同じ時刻に送る
 * - 通信速度：速度の間隔ごと（既定 15 分）。2 つのアプリで半周期ずらす
 * - 自分の ping と通信速度は Mutex で重ならないようにする
 * - Doze 中も止まらないよう、動いている間は partial wakelock を持ち続ける
 *   （電池の最適化から外しておかないと、Doze 中は wakelock が無視される）
 */
class ProbeService : Service() {

    private var scope: CoroutineScope? = null
    private val mutex = Mutex()
    private lateinit var settings: ProbeSettings
    private lateinit var csv: CsvLogger
    private lateinit var routeChecker: RouteChecker
    private var wakeLock: PowerManager.WakeLock? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private var lastRouteOk: Boolean? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        settings = ProbeSettings(this)
        csv = CsvLogger(this, BuildConfig.FLAVOR)
        routeChecker = RouteChecker(this, BuildConfig.EXPECT_VPN)
        createChannels(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            settings.running = false
            ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }

        ServiceCompat.startForeground(
            this, NOTIFICATION_ID, buildNotification("測定を準備しています"),
            ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE,
        )
        if (scope == null) {
            settings.running = true
            val reason = intent?.getStringExtra(EXTRA_REASON) ?: "restarted_by_system"
            startMeasuring(settings.load(), reason)
        }
        return START_STICKY
    }

    private fun startMeasuring(config: ProbeConfig, reason: String) {
        acquireWakeLock()
        registerNetworkLogger()
        val s = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        scope = s
        ProbeState.update { it.copy(running = true) }
        safely { csv.logEvent("service_start", "$reason; config=$config") }

        val pingMs = config.pingIntervalSec.coerceAtLeast(10) * 1000
        val speedMs = config.speedIntervalSec.coerceAtLeast(60) * 1000

        s.launch {
            while (isActive) {
                val now = System.currentTimeMillis()
                delay(Schedule.nextPingAt(now, pingMs) - now)
                acquireWakeLock()
                mutex.withLock { runPing(config) }
            }
        }
        s.launch {
            while (isActive) {
                val now = System.currentTimeMillis()
                val at = Schedule.nextSpeedAt(now, speedMs, BuildConfig.SPEED_OFFSET_FRACTION, pingMs)
                ProbeState.update { it.copy(nextSpeedAt = clock(at)) }
                delay(at - now)
                mutex.withLock { runSpeed(config) }
            }
        }
    }

    private fun runPing(config: ProbeConfig) {
        try {
            val at = CsvLogger.now()
            // 経路の確認（HTTPS）を先に行う。モバイル回線の待機状態からの立ち上がりの遅れが
            // 1 発目の ping に乗らないようにするため
            val route = routeChecker.check(config.expectedExitIp)
            val ping = PingProber().run()
            csv.logPing(at, route, ping)
            ProbeState.update {
                it.copy(lastPingAt = clock(at.toInstant().toEpochMilli()), lastPing = ping, lastRoute = route, lastError = null)
            }
            onRouteChecked(route)
            refreshNotification()
        } catch (e: Exception) {
            reportError("ping", e)
        }
    }

    private fun runSpeed(config: ProbeConfig) {
        try {
            val at = CsvLogger.now()
            val route = routeChecker.check(config.expectedExitIp)
            val tester = SpeedTester()
            val down = tester.download(config.downloadBytes)
            csv.logSpeed(at, route, down)
            val up = if (config.uploadBytes > 0) tester.upload(config.uploadBytes) else null
            up?.let { csv.logSpeed(CsvLogger.now(), route, it) }
            ProbeState.update {
                it.copy(lastSpeedAt = clock(at.toInstant().toEpochMilli()), lastDownload = down, lastUpload = up)
            }
            refreshNotification()
        } catch (e: Exception) {
            reportError("speed", e)
        }
    }

    /** 経路が期待と違ったら通知する（毎回ではなく、変わったときだけ） */
    private fun onRouteChecked(route: RouteInfo) {
        val prev = lastRouteOk
        lastRouteOk = route.routeOk
        if (prev == route.routeOk) return
        safely { csv.logEvent(if (route.routeOk) "route_ok" else "route_ng", route.reason) }
        val nm = getSystemService(NotificationManager::class.java)
        if (!route.routeOk) {
            val text = route.reason ?: "経路が期待と違います"
            nm.notify(
                ALERT_ID,
                NotificationCompat.Builder(this, CHANNEL_ALERT)
                    .setSmallIcon(R.drawable.ic_stat_probe)
                    .setContentTitle("${BuildConfig.FLAVOR}: 経路が期待と違います")
                    .setContentText(text)
                    .setStyle(NotificationCompat.BigTextStyle().bigText(text))
                    .setContentIntent(openAppIntent())
                    .setAutoCancel(true)
                    .build(),
            )
        } else if (prev == false) {
            nm.cancel(ALERT_ID)
        }
    }

    private fun reportError(kind: String, e: Exception) {
        val msg = "$kind: ${e.javaClass.simpleName}: ${e.message}"
        ProbeState.update { it.copy(lastError = msg) }
        safely { csv.logEvent("error", msg) }
    }

    private fun refreshNotification() {
        getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, buildNotification(summary()))
    }

    private fun summary(): String {
        val s = ProbeState.state.value
        val p = s.lastPing?.stats
        val parts = mutableListOf<String>()
        if (p != null) {
            parts += if (p.rttAvg != null) {
                String.format(Locale.ROOT, "ping %.1fms / jitter %.1fms / loss %.0f%%", p.rttAvg, p.jitter ?: 0.0, p.lossPct)
            } else {
                "ping 応答なし"
            }
        }
        val dl = s.lastDownload?.mbps
        val ul = s.lastUpload?.mbps
        if (dl != null || ul != null) {
            parts += String.format(Locale.ROOT, "DL %s / UL %s Mbps", dl?.let { "%.1f".format(Locale.ROOT, it) } ?: "-", ul?.let { "%.1f".format(Locale.ROOT, it) } ?: "-")
        }
        s.lastRoute?.let { if (!it.routeOk) parts += "経路NG" }
        return parts.joinToString("  ").ifEmpty { "測定中" }
    }

    private fun buildNotification(text: String): Notification {
        val stop = PendingIntent.getService(
            this, 1, Intent(this, ProbeService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        return NotificationCompat.Builder(this, CHANNEL_RUNNING)
            .setSmallIcon(R.drawable.ic_stat_probe)
            .setContentTitle("${getString(R.string.app_name)} 測定中")
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(openAppIntent())
            .addAction(0, "停止", stop)
            .build()
    }

    private fun openAppIntent(): PendingIntent = PendingIntent.getActivity(
        this, 0, Intent(this, MainActivity::class.java),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

    private fun acquireWakeLock() {
        val wl = wakeLock ?: getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "tsprobe:measure")
            .apply { setReferenceCounted(false) }
            .also { wakeLock = it }
        // 測定のたびに期限を延ばす。サービスが落ちても 10 分で自動的に外れる
        wl.acquire(10 * 60 * 1000L)
    }

    /** このアプリにとっての既定の回線が変わったら記録する（Tailscale の接続・切断がわかる） */
    private fun registerNetworkLogger() {
        if (networkCallback != null) return
        val cm = getSystemService(ConnectivityManager::class.java)
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                val caps = cm.getNetworkCapabilities(network)
                val vpn = caps?.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
                safely { csv.logEvent("network_available", "vpn=$vpn") }
            }

            override fun onLost(network: Network) {
                safely { csv.logEvent("network_lost") }
            }
        }
        runCatching { cm.registerDefaultNetworkCallback(cb) }.onSuccess { networkCallback = cb }
    }

    override fun onDestroy() {
        scope?.cancel()
        scope = null
        networkCallback?.let { cb -> runCatching { getSystemService(ConnectivityManager::class.java).unregisterNetworkCallback(cb) } }
        networkCallback = null
        safely { csv.logEvent("service_stop", if (settings.running) "unexpected" else "user") }
        wakeLock?.let { if (it.isHeld) it.release() }
        ProbeState.update { it.copy(running = false) }
        super.onDestroy()
    }

    private inline fun safely(block: () -> Unit) {
        try {
            block()
        } catch (_: Exception) {
        }
    }

    companion object {
        const val ACTION_STOP = "net.harutiro.tsprobe.STOP"
        const val EXTRA_REASON = "reason"
        private const val NOTIFICATION_ID = 1
        private const val ALERT_ID = 2
        private const val CHANNEL_RUNNING = "running"
        private const val CHANNEL_ALERT = "route_alert"

        private val CLOCK: DateTimeFormatter = DateTimeFormatter.ofPattern("MM/dd HH:mm:ss")

        fun clock(epochMs: Long): String = Instant.ofEpochMilli(epochMs).atZone(ZoneId.systemDefault()).format(CLOCK)

        fun start(context: Context, reason: String) {
            ContextCompat.startForegroundService(
                context, Intent(context, ProbeService::class.java).putExtra(EXTRA_REASON, reason),
            )
        }

        fun stop(context: Context) {
            context.startService(Intent(context, ProbeService::class.java).setAction(ACTION_STOP))
        }

        fun createChannels(context: Context) {
            val nm = context.getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_RUNNING, "測定中", NotificationManager.IMPORTANCE_LOW),
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_ALERT, "経路の警告", NotificationManager.IMPORTANCE_HIGH),
            )
        }
    }
}
