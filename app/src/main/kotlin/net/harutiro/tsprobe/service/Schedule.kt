package net.harutiro.tsprobe.service

/**
 * 測定の時刻を時計の区切りに合わせて決める。
 *
 * - ping は 2 つのアプリで同じ時刻（:00, :30）に送り、そのまま比べられるようにする
 * - 通信速度は、2 つのアプリで帯域を取り合わないように offset でずらす。
 *   さらに自分の ping（約 5〜8 秒）と重ならないよう、区切りから [SPEED_DELAY_MS] 後に始める
 */
object Schedule {
    const val SPEED_DELAY_MS = 10_000L

    /** now より後で、interval の倍数になっている最初の時刻 */
    fun nextPingAt(nowMs: Long, intervalMs: Long): Long = (nowMs / intervalMs + 1) * intervalMs

    /**
     * @param offsetFraction 速度の間隔に対する割合（direct = 0.0、tailscale = 0.5）
     * @param pingIntervalMs offset を ping の区切りにそろえるために使う
     */
    fun nextSpeedAt(nowMs: Long, speedIntervalMs: Long, offsetFraction: Double, pingIntervalMs: Long): Long {
        val rawOffset = (speedIntervalMs * offsetFraction).toLong()
        val offset = (rawOffset / pingIntervalMs) * pingIntervalMs + SPEED_DELAY_MS
        val base = nowMs - offset
        val k = Math.floorDiv(base, speedIntervalMs) + 1
        return k * speedIntervalMs + offset
    }
}
