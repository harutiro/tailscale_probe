package net.harutiro.tsprobe.probe

import kotlin.math.abs
import kotlin.math.sqrt

/**
 * 1 回分の ping（複数発）の集計結果。
 * rtt 系の値は 1 発も返ってこなかったときは null。
 */
data class PingStats(
    val sent: Int,
    val received: Int,
    val lossPct: Double,
    val rttMin: Double?,
    val rttAvg: Double?,
    val rttMedian: Double?,
    val rttMax: Double?,
    /** 続けて返ってきた応答時間の差の絶対値の平均（RFC 3550 の考え方）。2 発以上返ってこないと null */
    val jitter: Double?,
    /** 母標準偏差 */
    val rttStddev: Double?,
) {
    companion object {
        /**
         * @param sent 送った数
         * @param rttsBySeq 返ってきた分の応答時間（ミリ秒）。送った順（シーケンス番号順）に並べること
         */
        fun from(sent: Int, rttsBySeq: List<Double>): PingStats {
            val received = rttsBySeq.size
            val loss = if (sent == 0) 100.0 else (sent - received) * 100.0 / sent
            if (received == 0) {
                return PingStats(sent, 0, loss, null, null, null, null, null, null)
            }
            val sorted = rttsBySeq.sorted()
            val avg = rttsBySeq.average()
            val median = if (received % 2 == 1) {
                sorted[received / 2]
            } else {
                (sorted[received / 2 - 1] + sorted[received / 2]) / 2.0
            }
            val jitter = if (received >= 2) {
                rttsBySeq.zipWithNext { a, b -> abs(b - a) }.average()
            } else {
                null
            }
            val stddev = sqrt(rttsBySeq.sumOf { (it - avg) * (it - avg) } / received)
            return PingStats(
                sent = sent,
                received = received,
                lossPct = loss,
                rttMin = sorted.first(),
                rttAvg = avg,
                rttMedian = median,
                rttMax = sorted.last(),
                jitter = jitter,
                rttStddev = stddev,
            )
        }
    }
}
