package net.harutiro.tsprobe

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.core.net.toUri
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import net.harutiro.tsprobe.data.CsvLogger
import net.harutiro.tsprobe.data.ProbeConfig
import net.harutiro.tsprobe.data.ProbeSettings
import net.harutiro.tsprobe.service.ProbeService
import net.harutiro.tsprobe.ui.theme.TailscaleProbeTheme
import java.util.Locale

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            TailscaleProbeTheme {
                Scaffold(modifier = Modifier.fillMaxSize()) { padding ->
                    MainScreen(Modifier.padding(padding))
                }
            }
        }
    }
}

@Composable
private fun MainScreen(modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val settings = remember { ProbeSettings(context) }
    val state by ProbeState.state.collectAsStateWithLifecycle()

    // 画面に戻るたびに権限の状態を読み直す
    var refresh by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(Unit) {
        refresh++
        onPauseOrDispose { }
    }
    val notifGranted = remember(refresh) { isGranted(context, Manifest.permission.POST_NOTIFICATIONS) }
    val phoneGranted = remember(refresh) { isGranted(context, Manifest.permission.READ_PHONE_STATE) }
    val batteryExempt = remember(refresh) {
        context.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(context.packageName)
    }
    val permissionLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { refresh++ }

    Column(
        modifier = modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(R.string.app_name), style = MaterialTheme.typography.headlineSmall)
        Text(
            if (BuildConfig.EXPECT_VPN) {
                "このアプリは Tailscale（Exit Node）を通る想定です。Tailscale のスプリットトンネルで除外しないでください。"
            } else {
                "このアプリは普通の回線を通る想定です。Tailscale のスプリットトンネルで、このアプリを除外してください。"
            },
            style = MaterialTheme.typography.bodyMedium,
        )

        Section("準備") {
            if (Build.VERSION.SDK_INT >= 33) {
                CheckRow("通知の許可", notifGranted) { permissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS) }
            }
            CheckRow("電池の最適化から外す（必須）", batteryExempt) { requestBatteryExemption(context) }
            CheckRow("回線の種類を記録（任意・電話の権限）", phoneGranted) {
                permissionLauncher.launch(Manifest.permission.READ_PHONE_STATE)
            }
        }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { ProbeService.start(context, "user") }, enabled = !state.running) { Text("測定を開始") }
            OutlinedButton(onClick = { ProbeService.stop(context) }, enabled = state.running) { Text("停止") }
        }
        Text(if (state.running) "測定中" else "停止中", fontWeight = FontWeight.Bold)

        Section("直近の結果") {
            val route = state.lastRoute
            if (route != null) {
                Text(
                    if (route.routeOk) "経路：OK" else "経路：NG（${route.reason}）",
                    color = if (route.routeOk) MaterialTheme.colorScheme.primary else Color(0xFFC62828),
                    fontWeight = FontWeight.Bold,
                )
                Text("VPN：${route.vpnActive}　回線：${route.networkType}${route.radioType?.let { " / $it" } ?: ""}")
                Text("外から見た IP：${route.egressIp ?: "-"}（${route.colo ?: "-"}）")
            }
            val p = state.lastPing
            if (p != null) {
                val s = p.stats
                Text("ping（${state.lastPingAt}、${p.method}）")
                Text(
                    "平均 ${fmt(s.rttAvg)} ms　中央値 ${fmt(s.rttMedian)} ms　最大 ${fmt(s.rttMax)} ms\n" +
                        "ジッター ${fmt(s.jitter)} ms　ロス ${fmt(s.lossPct, 0)}%（${s.received}/${s.sent}）　TCP ${fmt(p.tcpConnectMs)} ms",
                )
                p.error?.let { Text("エラー：$it", color = Color(0xFFC62828)) }
            } else {
                Text("まだ結果がありません")
            }
            Text("通信速度（${state.lastSpeedAt ?: "まだ測っていません"}）")
            state.lastDownload?.let { Text("ダウンロード ${fmt(it.mbps)} Mbps${it.error?.let { e -> "（$e）" } ?: ""}") }
            state.lastUpload?.let { Text("アップロード ${fmt(it.mbps)} Mbps${it.error?.let { e -> "（$e）" } ?: ""}") }
            state.nextSpeedAt?.let { Text("次の通信速度の測定：$it") }
            state.lastError?.let { Text("エラー：$it", color = Color(0xFFC62828)) }
        }

        SettingsSection(settings, running = state.running)

        Section("CSV の保存先") {
            Text("内部ストレージ/${CsvLogger.RELATIVE_DIR}")
            Text(
                "ping_${BuildConfig.FLAVOR}_日付.csv、speed_${BuildConfig.FLAVOR}_日付.csv、events_${BuildConfig.FLAVOR}_日付.csv",
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }
}

@Composable
private fun SettingsSection(settings: ProbeSettings, running: Boolean) {
    val current = remember { settings.load() }
    var ping by remember { mutableStateOf(current.pingIntervalSec.toString()) }
    var speed by remember { mutableStateOf((current.speedIntervalSec / 60).toString()) }
    var down by remember { mutableStateOf((current.downloadBytes / 1000).toString()) }
    var up by remember { mutableStateOf((current.uploadBytes / 1000).toString()) }
    var exitIp by remember { mutableStateOf(current.expectedExitIp) }
    var message by remember { mutableStateOf<String?>(null) }

    Section("設定") {
        NumberField("ping の間隔（秒）", ping) { ping = it }
        NumberField("通信速度の間隔（分）", speed) { speed = it }
        NumberField("ダウンロードの大きさ（KB）", down) { down = it }
        NumberField("アップロードの大きさ（KB、0 で測らない）", up) { up = it }
        OutlinedTextField(
            value = exitIp,
            onValueChange = { exitIp = it.trim() },
            label = { Text("Exit Node の外から見た IP（任意）") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        Text(
            "2 つのアプリで同じ値にしてください。Exit Node の IP を入れると、外から見た IP でも経路を確かめます。",
            style = MaterialTheme.typography.bodySmall,
        )
        Button(onClick = {
            val d = ProbeConfig()
            settings.save(
                ProbeConfig(
                    pingIntervalSec = ping.toLongOrNull()?.coerceAtLeast(10) ?: d.pingIntervalSec,
                    speedIntervalSec = (speed.toLongOrNull()?.coerceAtLeast(1) ?: (d.speedIntervalSec / 60)) * 60,
                    downloadBytes = (down.toLongOrNull()?.coerceAtLeast(1) ?: (d.downloadBytes / 1000)) * 1000,
                    uploadBytes = (up.toLongOrNull()?.coerceAtLeast(0) ?: (d.uploadBytes / 1000)) * 1000,
                    expectedExitIp = exitIp,
                ),
            )
            message = if (running) "保存しました。測定を止めて開始し直すと反映されます。" else "保存しました。"
        }) { Text("保存") }
        message?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
    }
}

@Composable
private fun Section(title: String, content: @Composable () -> Unit) {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            content()
        }
    }
}

@Composable
private fun CheckRow(label: String, done: Boolean, onRequest: () -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
        Text((if (done) "✅ " else "⬜ ") + label, modifier = Modifier.weight(1f))
        if (!done) OutlinedButton(onClick = onRequest) { Text("設定") }
    }
}

@Composable
private fun NumberField(label: String, value: String, onChange: (String) -> Unit) {
    OutlinedTextField(
        value = value,
        onValueChange = { v -> onChange(v.filter { it.isDigit() }) },
        label = { Text(label) },
        singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
        modifier = Modifier.fillMaxWidth(),
    )
}

private fun isGranted(context: Context, permission: String): Boolean =
    ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED

@SuppressLint("BatteryLife")
private fun requestBatteryExemption(context: Context) {
    val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, "package:${context.packageName}".toUri())
    runCatching { context.startActivity(intent) }.onFailure {
        context.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
    }
}

private fun fmt(v: Double?, digits: Int = 1): String =
    v?.let { String.format(Locale.ROOT, "%.${digits}f", it) } ?: "-"
