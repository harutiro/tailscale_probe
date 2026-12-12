package net.harutiro.tsprobe.probe

import java.net.HttpURLConnection
import java.net.URL

data class SpeedResult(
    /** "download" または "upload" */
    val direction: String,
    val bytes: Long,
    /** TCP + TLS の接続にかかった時間 */
    val connectMs: Double?,
    /** download：接続後、最初の 1 バイトが届くまで。upload：送り終えてから応答が返るまで */
    val ttfbMs: Double?,
    /** データを流していた時間（mbps の計算に使う） */
    val transferMs: Double?,
    val totalMs: Double?,
    val mbps: Double?,
    val success: Boolean,
    val error: String?,
)

/**
 * speed.cloudflare.com でダウンロード・アップロードの速さを測る。
 * 接続の使い回しで結果が変わらないように、毎回 Connection: close で新しく接続する。
 */
class SpeedTester(
    private val baseUrl: String = "https://speed.cloudflare.com",
    private val timeoutMs: Int = 30_000,
) {
    fun download(bytes: Long): SpeedResult {
        val begin = System.nanoTime()
        var conn: HttpURLConnection? = null
        var connected: Long? = null
        var firstByte: Long? = null
        var total = 0L
        return try {
            conn = (URL("$baseUrl/__down?bytes=$bytes").openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                useCaches = false
                setRequestProperty("Connection", "close")
                setRequestProperty("Accept-Encoding", "identity")
            }
            conn.connect()
            connected = System.nanoTime()
            val code = conn.responseCode
            if (code !in 200..299) error("HTTP $code")
            val buf = ByteArray(64 * 1024)
            conn.inputStream.use { input ->
                val deadline = begin + timeoutMs * 1_000_000L
                while (true) {
                    val n = input.read(buf)
                    if (n < 0) break
                    if (firstByte == null) firstByte = System.nanoTime()
                    total += n
                    if (System.nanoTime() > deadline) error("timeout after ${timeoutMs}ms ($total bytes)")
                }
            }
            val end = System.nanoTime()
            val transferMs = firstByte?.let { (end - it) / 1e6 }
            SpeedResult(
                direction = "download",
                bytes = total,
                connectMs = (connected - begin) / 1e6,
                ttfbMs = firstByte?.let { (it - connected) / 1e6 },
                transferMs = transferMs,
                totalMs = (end - begin) / 1e6,
                mbps = transferMs?.takeIf { it > 0 }?.let { total * 8 / (it * 1000) },
                success = total >= bytes,
                error = if (total < bytes) "short read: $total/$bytes" else null,
            )
        } catch (e: Exception) {
            failure("download", total, begin, connected, e)
        } finally {
            conn?.disconnect()
        }
    }

    fun upload(bytes: Long): SpeedResult {
        val begin = System.nanoTime()
        var conn: HttpURLConnection? = null
        var connected: Long? = null
        var written = 0L
        return try {
            conn = (URL("$baseUrl/__up").openConnection() as HttpURLConnection).apply {
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                useCaches = false
                doOutput = true
                requestMethod = "POST"
                setFixedLengthStreamingMode(bytes)
                setRequestProperty("Connection", "close")
                setRequestProperty("Content-Type", "application/octet-stream")
            }
            conn.connect()
            connected = System.nanoTime()
            val chunk = ByteArray(64 * 1024) { (it * 31).toByte() }
            val deadline = begin + timeoutMs * 1_000_000L
            conn.outputStream.use { out ->
                while (written < bytes) {
                    val n = minOf(chunk.size.toLong(), bytes - written).toInt()
                    out.write(chunk, 0, n)
                    written += n
                    if (System.nanoTime() > deadline) error("timeout after ${timeoutMs}ms ($written bytes)")
                }
                out.flush()
            }
            val sentAll = System.nanoTime()
            val code = conn.responseCode
            val end = System.nanoTime()
            runCatching { conn.inputStream.use { it.readBytes() } }
            if (code !in 200..299) error("HTTP $code")
            // 送信の完了はサーバーの応答で確かめるので、応答が返るまでを転送時間に含める
            val transferMs = (end - connected) / 1e6
            SpeedResult(
                direction = "upload",
                bytes = written,
                connectMs = (connected - begin) / 1e6,
                ttfbMs = (end - sentAll) / 1e6,
                transferMs = transferMs,
                totalMs = (end - begin) / 1e6,
                mbps = transferMs.takeIf { it > 0 }?.let { written * 8 / (it * 1000) },
                success = true,
                error = null,
            )
        } catch (e: Exception) {
            failure("upload", written, begin, connected, e)
        } finally {
            conn?.disconnect()
        }
    }

    private fun failure(direction: String, bytes: Long, begin: Long, connected: Long?, e: Exception) = SpeedResult(
        direction = direction,
        bytes = bytes,
        connectMs = connected?.let { (it - begin) / 1e6 },
        ttfbMs = null,
        transferMs = null,
        totalMs = (System.nanoTime() - begin) / 1e6,
        mbps = null,
        success = false,
        error = "${e.javaClass.simpleName}: ${e.message}",
    )
}
