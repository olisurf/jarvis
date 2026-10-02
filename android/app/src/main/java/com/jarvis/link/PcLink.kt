package com.jarvis.link

import android.content.Context
import android.content.SharedPreferences
import android.net.Uri
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** Talks to Jarvis on the PC (remote.py) over the private Tailscale network. */
class PcLink(private val url: String, private val key: String) {

    fun get(path: String, timeoutMs: Int): JSONObject = request("GET", path, null, timeoutMs)

    fun post(path: String, body: JSONObject, timeoutMs: Int = 15_000): JSONObject =
        request("POST", path, body, timeoutMs)

    /** Send raw bytes (e.g. a voice recording) and read Jarvis's JSON answer. */
    fun postBytes(path: String, bytes: ByteArray, timeoutMs: Int): JSONObject {
        val conn = open(path)
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.readTimeout = timeoutMs
        conn.setFixedLengthStreamingMode(bytes.size)
        conn.setRequestProperty("Content-Type", "application/octet-stream")
        conn.outputStream.use { it.write(bytes) }
        if (conn.responseCode != 200) throw IOException("Jarvis answered with error ${conn.responseCode}")
        return JSONObject(conn.inputStream.bufferedReader().use { it.readText() })
    }

    /** A raw connection with the key already attached (for sending files). */
    fun open(path: String): HttpURLConnection =
        (URL(url.trimEnd('/') + path).openConnection() as HttpURLConnection).apply {
            connectTimeout = 10_000
            setRequestProperty("X-Jarvis-Key", key)
        }

    // Connections are never disconnect()ed: once the answer is read, the next request can
    // reuse the same connection, saving a round trip (a third of a second over a relay)
    private fun request(method: String, path: String, body: JSONObject?, timeoutMs: Int): JSONObject {
        val conn = open(path)
        conn.requestMethod = method
        conn.readTimeout = timeoutMs
        if (body != null) {
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write(body.toString().toByteArray()) }
        }
        when (conn.responseCode) {
            200 -> return JSONObject(conn.inputStream.bufferedReader().use { it.readText() })
            401 -> throw IOException("Jarvis rejected the key - tap \"Connect it\" on the Jarvis page again")
            else -> { // Jarvis explains most problems, e.g. "still working on your last message"
                val reason = runCatching {
                    JSONObject(conn.errorStream.bufferedReader().use { it.readText() }).getString("error")
                }.getOrNull()
                throw IOException(reason ?: "Jarvis answered with error ${conn.responseCode}")
            }
        }
    }

    companion object {
        fun prefs(ctx: Context): SharedPreferences =
            ctx.getSharedPreferences("jarvis", Context.MODE_PRIVATE)

        /** The saved PC, or null if the app hasn't been connected yet. */
        fun load(ctx: Context): PcLink? {
            val url = prefs(ctx).getString("url", null) ?: return null
            val key = prefs(ctx).getString("key", null) ?: return null
            return PcLink(url, key)
        }

        /**
         * Only PCs on Tailscale (100.64.x.x - 100.127.x.x, or a *.ts.net name) are accepted,
         * so a random web page can't trick the app into sending your messages elsewhere.
         */
        fun isTailscale(url: String): Boolean {
            val uri = Uri.parse(url)
            val host = uri.host ?: return false
            if (uri.scheme != "http" && uri.scheme != "https") return false
            if (host.endsWith(".ts.net")) return true
            val parts = host.split(".").map { it.toIntOrNull() ?: -1 }
            return parts.size == 4 && parts[0] == 100 && parts[1] in 64..127 &&
                parts.all { it in 0..255 }
        }
    }
}
