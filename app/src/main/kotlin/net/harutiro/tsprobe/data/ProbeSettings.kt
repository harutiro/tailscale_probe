package net.harutiro.tsprobe.data

import android.content.Context
import androidx.core.content.edit

data class ProbeConfig(
    val pingIntervalSec: Long = 30,
    /** モバイル回線でのデータ量を考えて 15 分。5 分にすると 1 日・2 アプリで約 3.5GB になる */
    val speedIntervalSec: Long = 15 * 60,
    val downloadBytes: Long = 5_000_000,
    val uploadBytes: Long = 1_000_000,
    /** Exit Node（自宅）の外から見た IP。空なら IP の照合はしない */
    val expectedExitIp: String = "",
)

class ProbeSettings(context: Context) {
    private val prefs = context.getSharedPreferences("probe", Context.MODE_PRIVATE)

    fun load(): ProbeConfig {
        val d = ProbeConfig()
        return ProbeConfig(
            pingIntervalSec = prefs.getLong(KEY_PING, d.pingIntervalSec),
            speedIntervalSec = prefs.getLong(KEY_SPEED, d.speedIntervalSec),
            downloadBytes = prefs.getLong(KEY_DOWN, d.downloadBytes),
            uploadBytes = prefs.getLong(KEY_UP, d.uploadBytes),
            expectedExitIp = prefs.getString(KEY_EXIT_IP, d.expectedExitIp) ?: "",
        )
    }

    fun save(c: ProbeConfig) {
        prefs.edit {
            putLong(KEY_PING, c.pingIntervalSec)
            putLong(KEY_SPEED, c.speedIntervalSec)
            putLong(KEY_DOWN, c.downloadBytes)
            putLong(KEY_UP, c.uploadBytes)
            putString(KEY_EXIT_IP, c.expectedExitIp)
        }
    }

    /** 測定を続けるべきか（端末の再起動後に自動で再開するかの判断に使う） */
    var running: Boolean
        get() = prefs.getBoolean(KEY_RUNNING, false)
        set(value) {
            prefs.edit { putBoolean(KEY_RUNNING, value) }
        }

    private companion object {
        const val KEY_PING = "ping_interval_sec"
        const val KEY_SPEED = "speed_interval_sec"
        const val KEY_DOWN = "download_bytes"
        const val KEY_UP = "upload_bytes"
        const val KEY_EXIT_IP = "expected_exit_ip"
        const val KEY_RUNNING = "running"
    }
}
