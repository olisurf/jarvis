package com.jarvis.link

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/**
 * A backup brain for when the PC is off or out of reach: asks Google's Gemini directly
 * from the phone (with Google Search), so Jarvis still answers questions. It can't use
 * the PC's tools - no files, messages or PC control - just knowledge, the web and memory.
 * The key, model and memory are copied from the PC whenever it's connected.
 */
object GeminiDirect {

    private const val SYSTEM = "You are JARVIS, the user's personal assistant, answering on their " +
        "phone while their PC is off - so you can't reach their files, messages or PC. Answer in one to " +
        "three short, spoken-style sentences with no markdown. Search the web when the answer depends on " +
        "current information."

    /** Save what the PC sent (GET /api/phone/config). */
    fun remember(ctx: Context, config: JSONObject) {
        PcLink.prefs(ctx).edit()
            .putString("gemini_key", config.optString("gemini_key"))
            .putString("gemini_model", config.optString("gemini_model", "gemini-3.5-flash"))
            .putString("memory", (config.optJSONArray("memory") ?: JSONArray()).toString())
            .apply()
    }

    fun ask(ctx: Context, question: String, includeMemory: Boolean = true): String {
        val prefs = PcLink.prefs(ctx)
        val key = prefs.getString("gemini_key", "").orEmpty()
        if (key.isEmpty()) throw IOException("Your PC is off, and the backup brain isn't set up yet.")
        val memory = if (includeMemory) JSONArray(prefs.getString("memory", "[]")) else JSONArray()
        val known = (0 until memory.length()).joinToString("\n") { "- " + memory.getString(it) }
        val system = if (known.isEmpty()) SYSTEM else "$SYSTEM\n\nThings the user asked you to remember:\n$known"
        val body = JSONObject()
            .put("systemInstruction", JSONObject().put("parts", JSONArray().put(JSONObject().put("text", system))))
            .put("contents", JSONArray().put(JSONObject().put("role", "user")
                .put("parts", JSONArray().put(JSONObject().put("text", question)))))
            .put("tools", JSONArray().put(JSONObject().put("google_search", JSONObject())))

        // Free models get busy or run out of quota; fall back to a lighter one
        val models = listOf(prefs.getString("gemini_model", "gemini-3.5-flash")!!, "gemini-3.5-flash-lite")
        var problem = "Gemini didn't answer."
        for (model in models.distinct()) {
            val conn = URL("https://generativelanguage.googleapis.com/v1beta/models/$model:generateContent")
                .openConnection() as HttpURLConnection
            try {
                conn.requestMethod = "POST"
                conn.connectTimeout = 10_000
                conn.readTimeout = 40_000
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.setRequestProperty("x-goog-api-key", key)
                conn.outputStream.use { it.write(body.toString().toByteArray()) }
                if (conn.responseCode == 429 || conn.responseCode >= 500) {
                    problem = "Gemini is busy right now."
                    continue
                }
                if (conn.responseCode != 200) throw IOException("Gemini answered with error ${conn.responseCode}.")
                val parts = JSONObject(conn.inputStream.bufferedReader().readText())
                    .getJSONArray("candidates").getJSONObject(0).getJSONObject("content").getJSONArray("parts")
                return (0 until parts.length()).mapNotNull { parts.getJSONObject(it).optString("text").ifBlank { null } }
                    .joinToString(" ").ifBlank { "Sorry, I couldn't come up with an answer." }
            } finally {
                conn.disconnect()
            }
        }
        throw IOException(problem)
    }
}
