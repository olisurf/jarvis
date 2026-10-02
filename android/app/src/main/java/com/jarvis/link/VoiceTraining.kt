package com.jarvis.link

import android.app.Activity
import android.app.AlertDialog
import android.media.AudioManager
import android.media.ToneGenerator
import kotlin.concurrent.thread

/**
 * Tunes "Hey Jarvis" to your voice: you say it six times, the detector scores each one,
 * and the trigger level is set comfortably below your own scores - so your accent is
 * caught reliably without lowering it so far that other speech sets it off.
 */
class VoiceTraining(private val activity: Activity, private val done: () -> Unit) {

    private val rounds = 6
    @Volatile private var cancelled = false

    fun start() {
        val dialog = AlertDialog.Builder(activity)
            .setTitle("Train \"Hey Jarvis\"")
            .setMessage("Get ready…")
            .setNegativeButton("Cancel") { _, _ -> cancelled = true }
            .setCancelable(false)
            .show()
        fun say(text: String) = activity.runOnUiThread { dialog.setMessage(text) }

        // Keep the "Hey Jarvis" listener off the mic while we record
        Conversation.active = true
        Conversation.activeSince = System.currentTimeMillis()
        thread {
            val beep = ToneGenerator(AudioManager.STREAM_MUSIC, 70)
            val scores = mutableListOf<Float>()
            try {
                Thread.sleep(800)
                WakeWord(activity).use { detector ->
                    for (round in 1..rounds) {
                        if (cancelled) return@thread
                        say("After the beep, say \"Hey Jarvis\" in your normal voice.\n\n($round of $rounds)")
                        Thread.sleep(900)
                        beep.startTone(ToneGenerator.TONE_PROP_BEEP, 120)
                        Thread.sleep(150)
                        val clip = Recorder.recordFor(2200)
                        val score = best(detector, clip)
                        scores += score
                        say(if (score > 0.1f) "Got it. ✓" else "Hmm, I barely heard that one - keep going.")
                        Thread.sleep(700)
                    }
                }
                val heard = scores.filter { it > 0.05f }
                if (heard.size < 3) {
                    say("I couldn't hear \"Hey Jarvis\" clearly enough. Try somewhere quieter, a bit closer to the phone.")
                    return@thread
                }
                // A bit below your quieter attempts, never above the standard 0.5 or below 0.1
                val level = (heard.sorted()[heard.size / 4] * 0.6f).coerceIn(0.1f, 0.5f)
                PcLink.prefs(activity).edit().putFloat(WakeWordService.PREF_THRESHOLD, level).apply()
                say("Done! Your scores: ${scores.joinToString { "%.2f".format(it) }}.\n\n" +
                    "\"Hey Jarvis\" will now trigger at %.2f for you.".format(level))
            } catch (e: Exception) {
                say("Training stopped: ${e.message}")
            } finally {
                beep.release()
                Conversation.active = false
                activity.runOnUiThread {
                    dialog.getButton(AlertDialog.BUTTON_NEGATIVE)?.text = "Close"
                    done()
                }
            }
        }
    }

    /** The highest "Hey Jarvis" score anywhere in the clip, with silence around it like real use. */
    private fun best(detector: WakeWord, clip: ShortArray): Float {
        detector.reset()
        val audio = ShortArray(16_000) + clip + ShortArray(8_000)
        var top = 0f
        var i = 0
        while (i + WakeWord.CHUNK <= audio.size) {
            top = maxOf(top, detector.score(audio.copyOfRange(i, i + WakeWord.CHUNK)))
            i += WakeWord.CHUNK
        }
        return top
    }
}
