package net.harutiro.tsprobe

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import net.harutiro.tsprobe.probe.PingResult
import net.harutiro.tsprobe.probe.RouteInfo
import net.harutiro.tsprobe.probe.SpeedResult

/** サービスと画面で直近の結果を共有する（同じプロセスの中だけ） */
object ProbeState {
    data class Snapshot(
        val running: Boolean = false,
        val lastPingAt: String? = null,
        val lastPing: PingResult? = null,
        val lastRoute: RouteInfo? = null,
        val lastSpeedAt: String? = null,
        val lastDownload: SpeedResult? = null,
        val lastUpload: SpeedResult? = null,
        val nextSpeedAt: String? = null,
        val lastError: String? = null,
    )

    private val _state = MutableStateFlow(Snapshot())
    val state: StateFlow<Snapshot> = _state.asStateFlow()

    fun update(block: (Snapshot) -> Snapshot) = _state.update(block)
}
