package net.harutiro.tsprobe.probe

import android.system.ErrnoException
import android.system.Os
import android.system.OsConstants
import android.system.StructPollfd
import java.io.FileDescriptor
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.TimeUnit

data class PingResult(
    val stats: PingStats,
    /** "socket"（ICMP ソケット）または "command"（/system/bin/ping） */
    val method: String,
    /** 1.1.1.1:443 への TCP 接続にかかった時間。ICMP が通らない経路でも比べられるように測る */
    val tcpConnectMs: Double?,
    val error: String?,
)

/**
 * 1.1.1.1 などへ ping を送る。
 *
 * どちらの方法もこのアプリ自身の UID の通信になるので、
 * Tailscale のアプリごとのスプリットトンネルの設定がそのまま効く。
 */
class PingProber(
    private val host: String = "1.1.1.1",
    private val count: Int = 10,
    private val intervalMs: Long = 500,
    private val timeoutMs: Long = 2000,
) {
    fun run(): PingResult {
        val target = InetAddress.getByName(host) as Inet4Address
        val tcpMs = measureTcpConnect(target)

        val socketResult = runCatching { pingWithSocket(target) }
        socketResult.getOrNull()?.let { stats ->
            return PingResult(stats, "socket", tcpMs, null)
        }

        // ICMP ソケットが使えない端末向け
        val socketError = socketResult.exceptionOrNull()?.let { "${it.javaClass.simpleName}: ${it.message}" }
        return runCatching { pingWithCommand() }.fold(
            onSuccess = { PingResult(it, "command", tcpMs, null) },
            onFailure = {
                PingResult(
                    stats = PingStats.from(count, emptyList()),
                    method = "none",
                    tcpConnectMs = tcpMs,
                    error = "socket=$socketError; command=${it.javaClass.simpleName}: ${it.message}",
                )
            },
        )
    }

    /**
     * 一般アプリでも使える ICMP ソケット（SOCK_DGRAM + IPPROTO_ICMP）で ping を送る。
     * 送信は intervalMs おき、返事は最後に送ってから timeoutMs まで待つ。
     */
    private fun pingWithSocket(target: Inet4Address): PingStats {
        val fd: FileDescriptor = Os.socket(OsConstants.AF_INET, OsConstants.SOCK_DGRAM, OsConstants.IPPROTO_ICMP)
        try {
            val sentAt = LongArray(count)
            val rtts = arrayOfNulls<Double>(count)
            val buf = ByteArray(1500)
            val start = System.nanoTime()
            var nextSeq = 0
            val lastDeadline = start + TimeUnit.MILLISECONDS.toNanos(intervalMs * (count - 1) + timeoutMs)

            while (true) {
                val now = System.nanoTime()
                if (nextSeq < count && now >= start + TimeUnit.MILLISECONDS.toNanos(intervalMs * nextSeq)) {
                    val packet = buildEchoRequest(nextSeq)
                    sentAt[nextSeq] = System.nanoTime()
                    Os.sendto(fd, packet, 0, packet.size, 0, target, 0)
                    nextSeq++
                    continue
                }
                if (nextSeq >= count && now >= lastDeadline) break

                val wakeAt = if (nextSeq < count) {
                    start + TimeUnit.MILLISECONDS.toNanos(intervalMs * nextSeq)
                } else {
                    lastDeadline
                }
                val waitMs = TimeUnit.NANOSECONDS.toMillis(wakeAt - now).coerceAtLeast(1).toInt()
                val pfd = StructPollfd().apply {
                    this.fd = fd
                    events = OsConstants.POLLIN.toShort()
                }
                val ready = try {
                    Os.poll(arrayOf(pfd), waitMs)
                } catch (e: ErrnoException) {
                    if (e.errno == OsConstants.EINTR) 0 else throw e
                }
                if (ready <= 0) continue

                val len = Os.recvfrom(fd, buf, 0, buf.size, 0, null)
                val receivedAt = System.nanoTime()
                // ping ソケットでは IP ヘッダーを除いた ICMP の部分だけが届く。type 0 = Echo Reply
                if (len >= 8 && (buf[0].toInt() and 0xff) == 0) {
                    val seq = ((buf[6].toInt() and 0xff) shl 8) or (buf[7].toInt() and 0xff)
                    if (seq in 0 until nextSeq && rtts[seq] == null) {
                        val elapsed = receivedAt - sentAt[seq]
                        // タイムアウトを過ぎてから届いたものはロスとして扱う
                        if (elapsed <= TimeUnit.MILLISECONDS.toNanos(timeoutMs)) {
                            rtts[seq] = elapsed / 1_000_000.0
                        }
                    }
                }
            }
            return PingStats.from(count, rtts.filterNotNull())
        } finally {
            runCatching { Os.close(fd) }
        }
    }

    private fun buildEchoRequest(seq: Int): ByteArray {
        val packet = ByteArray(8 + 56)
        packet[0] = 8 // Echo Request
        packet[1] = 0
        // id（4, 5 バイト目）はカーネルがソケットごとの値で上書きする
        packet[6] = (seq shr 8).toByte()
        packet[7] = seq.toByte()
        for (i in 8 until packet.size) packet[i] = i.toByte()
        val sum = icmpChecksum(packet)
        packet[2] = (sum shr 8).toByte()
        packet[3] = sum.toByte()
        return packet
    }

    private fun pingWithCommand(): PingStats {
        val intervalSec = intervalMs / 1000.0
        val timeoutSec = ((timeoutMs + 999) / 1000).coerceAtLeast(1)
        val process = ProcessBuilder(
            "/system/bin/ping", "-n", "-c", count.toString(), "-i", intervalSec.toString(),
            "-W", timeoutSec.toString(), host,
        ).redirectErrorStream(true).start()
        val finished = process.waitFor(intervalMs * count + timeoutMs + 5000, TimeUnit.MILLISECONDS)
        if (!finished) {
            process.destroyForcibly()
            error("ping command timed out")
        }
        val output = process.inputStream.bufferedReader().readText()
        return parsePingOutput(output, count)
    }

    private fun measureTcpConnect(target: InetAddress): Double? = runCatching {
        Socket().use { socket ->
            val begin = System.nanoTime()
            socket.connect(InetSocketAddress(target, 443), 3000)
            (System.nanoTime() - begin) / 1_000_000.0
        }
    }.getOrNull()

    companion object {
        private val SEQ_TIME = Regex("""icmp_seq=(\d+).*?time=([\d.]+)\s*ms""")

        /** /system/bin/ping の出力から応答時間を取り出す（シーケンス番号順に並べる） */
        fun parsePingOutput(output: String, sent: Int): PingStats {
            val bySeq = sortedMapOf<Int, Double>()
            output.lineSequence().forEach { line ->
                SEQ_TIME.find(line)?.let { m ->
                    bySeq.putIfAbsent(m.groupValues[1].toInt(), m.groupValues[2].toDouble())
                }
            }
            return PingStats.from(sent, bySeq.values.toList())
        }

        fun icmpChecksum(data: ByteArray): Int {
            var sum = 0L
            var i = 0
            while (i + 1 < data.size) {
                sum += ((data[i].toInt() and 0xff) shl 8) or (data[i + 1].toInt() and 0xff)
                i += 2
            }
            if (i < data.size) sum += (data[i].toInt() and 0xff) shl 8
            while (sum shr 16 != 0L) sum = (sum and 0xffff) + (sum shr 16)
            return sum.inv().toInt() and 0xffff
        }
    }
}
