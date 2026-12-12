package net.harutiro.tsprobe.service

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import net.harutiro.tsprobe.data.CsvLogger
import net.harutiro.tsprobe.data.ProbeSettings
import net.harutiro.tsprobe.BuildConfig

/** 端末の再起動・アプリの更新のあと、測定中だったなら自動で再開する */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action ?: return
        if (action != Intent.ACTION_BOOT_COMPLETED && action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        if (!ProbeSettings(context).running) return
        val reason = if (action == Intent.ACTION_BOOT_COMPLETED) "boot" else "package_replaced"
        try {
            ProbeService.start(context, reason)
        } catch (e: Exception) {
            runCatching { CsvLogger(context, BuildConfig.FLAVOR).logEvent("autostart_failed", "$reason: ${e.message}") }
        }
    }
}
