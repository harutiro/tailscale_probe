package net.harutiro.tsprobe

import net.harutiro.tsprobe.data.CsvLogger
import net.harutiro.tsprobe.probe.PingProber
import net.harutiro.tsprobe.probe.PingStats
import net.harutiro.tsprobe.probe.RouteChecker
import net.harutiro.tsprobe.service.Schedule
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PingStatsTest {
    @Test
    fun allReceived() {
        val s = PingStats.from(4, listOf(10.0, 20.0, 15.0, 15.0))
        assertEquals(0.0, s.lossPct, 1e-9)
        assertEquals(10.0, s.rttMin!!, 1e-9)
        assertEquals(20.0, s.rttMax!!, 1e-9)
        assertEquals(15.0, s.rttAvg!!, 1e-9)
        assertEquals(15.0, s.rttMedian!!, 1e-9)
        // |20-10| + |15-20| + |15-15| = 15 → 15 / 3
        assertEquals(5.0, s.jitter!!, 1e-9)
        assertEquals(Math.sqrt(12.5), s.rttStddev!!, 1e-9)
    }

    @Test
    fun partialLoss() {
        val s = PingStats.from(10, listOf(30.0, 40.0, 35.0))
        assertEquals(3, s.received)
        assertEquals(70.0, s.lossPct, 1e-9)
        assertEquals(35.0, s.rttMedian!!, 1e-9)
    }

    @Test
    fun singleReplyHasNoJitter() {
        val s = PingStats.from(10, listOf(12.0))
        assertNull(s.jitter)
        assertEquals(90.0, s.lossPct, 1e-9)
    }

    @Test
    fun noReply() {
        val s = PingStats.from(10, emptyList())
        assertEquals(100.0, s.lossPct, 1e-9)
        assertNull(s.rttAvg)
        assertNull(s.jitter)
    }
}

class PingParseTest {
    @Test
    fun parsesAndroidPingOutput() {
        val out = """
            PING 1.1.1.1 (1.1.1.1) 56(84) bytes of data.
            64 bytes from 1.1.1.1: icmp_seq=1 ttl=57 time=21.4 ms
            64 bytes from 1.1.1.1: icmp_seq=3 ttl=57 time=19.0 ms
            64 bytes from 1.1.1.1: icmp_seq=2 ttl=57 time=30.2 ms

            --- 1.1.1.1 ping statistics ---
            4 packets transmitted, 3 received, 25% packet loss, time 1502ms
        """.trimIndent()
        val s = PingProber.parsePingOutput(out, 4)
        assertEquals(3, s.received)
        assertEquals(25.0, s.lossPct, 1e-9)
        // シーケンス番号順（21.4, 30.2, 19.0）で差を取る：(8.8 + 11.2) / 2
        assertEquals(10.0, s.jitter!!, 1e-9)
    }

    @Test
    fun checksumOfKnownPacket() {
        // type=8 code=0 checksum=0 id=0 seq=1 → 0xF7FE
        val packet = byteArrayOf(8, 0, 0, 0, 0, 0, 0, 1)
        assertEquals(0xF7FE, PingProber.icmpChecksum(packet))
        // チェックサムを入れたパケットをもう一度計算すると 0 になる
        packet[2] = 0xF7.toByte(); packet[3] = 0xFE.toByte()
        assertEquals(0, PingProber.icmpChecksum(packet))
    }
}

class TraceParseTest {
    @Test
    fun parsesCloudflareTrace() {
        val body = "fl=123\nh=1.1.1.1\nip=203.0.113.5\nts=1.2\ncolo=NRT\nwarp=off\n"
        val m = RouteChecker.parseTrace(body)
        assertEquals("203.0.113.5", m["ip"])
        assertEquals("NRT", m["colo"])
    }
}

class ScheduleTest {
    private val ping = 30_000L
    private val speed = 15 * 60_000L

    @Test
    fun pingAlignsToClock() {
        assertEquals(60_000L, Schedule.nextPingAt(45_123L, ping))
        // ちょうど区切りのときは次の区切り
        assertEquals(90_000L, Schedule.nextPingAt(60_000L, ping))
    }

    @Test
    fun speedOffsetsDoNotCollide() {
        val now = 1_000_000_000_000L
        val direct = Schedule.nextSpeedAt(now, speed, 0.0, ping)
        val tailscale = Schedule.nextSpeedAt(now, speed, 0.5, ping)
        // direct は区切り + 10 秒、tailscale は 7 分 30 秒 + 10 秒
        assertEquals(Schedule.SPEED_DELAY_MS, Math.floorMod(direct, speed))
        assertEquals(450_000L + Schedule.SPEED_DELAY_MS, Math.floorMod(tailscale, speed))
        assert(direct > now && direct - now <= speed)
        assert(tailscale > now && tailscale - now <= speed)
    }
}

class CsvLineTest {
    @Test
    fun formatsCells() {
        val line = CsvLogger.toCsvLine(listOf("a", null, 1.23456, true, "x,y", "say \"hi\""))
        assertEquals("a,,1.235,true,\"x,y\",\"say \"\"hi\"\"\"\n", line)
    }

    @Test
    fun headersHaveNoDuplicates() {
        for (h in listOf(CsvLogger.PING_HEADER, CsvLogger.SPEED_HEADER, CsvLogger.EVENT_HEADER)) {
            assertEquals(h.size, h.toSet().size)
        }
    }
}
