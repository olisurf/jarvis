package com.jarvis.link

import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import java.io.IOException
import kotlin.math.sqrt

/**
 * Records one spoken request with the phone's own mic, until the speaker goes quiet.
 * Unlike Google's speech recogniser this doesn't take over the phone's audio, so a film
 * playing underneath keeps going. The PC (Whisper) turns the recording into text.
 */
object Recorder {

    private const val RATE = 16_000
    private const val FRAME = 1280 // 80 ms
    private const val CALIBRATE = 3 // frames of background noise measured right after the beep
    private const val WAIT_FOR_SPEECH = 75 // 6 s
    private const val END_SILENCE = 7 // 0.56 s of quiet after speaking = done
    private const val MAX_FRAMES = 190 // 15 s

    /** Returns the speech (16 kHz, 16-bit), or null if nobody spoke. */
    fun record(stopped: () -> Boolean, level: (Float) -> Unit, onFrame: (ShortArray) -> Unit = {}): ShortArray? {
        Thread.sleep(120) // let the "go ahead" beep finish, so it isn't recorded
        val mic = openMic() ?: throw IOException("The microphone is busy.")
        val frames = mutableListOf<ShortArray>()
        var noise = 0.0
        var heard = false
        var quiet = 0
        try {
            mic.startRecording()
            for (i in 0 until MAX_FRAMES) {
                if (stopped()) break
                val frame = ShortArray(FRAME)
                var filled = 0
                while (filled < FRAME) {
                    val read = mic.read(frame, filled, FRAME - filled)
                    if (read <= 0) throw IOException("The microphone stopped working.")
                    filled += read
                }
                frames += frame
                onFrame(frame)
                val loudness = rms(frame)
                if (i < CALIBRATE) { // the room (and any film playing) before you start talking
                    noise += loudness / CALIBRATE
                    continue
                }
                val speech = maxOf(noise * 2.5, 400.0)
                level((loudness / speech / 3).toFloat().coerceIn(0f, 1f))
                if (loudness > speech) {
                    heard = true
                    quiet = 0
                } else {
                    quiet++
                }
                if (!heard && i > WAIT_FOR_SPEECH) return null
                if (heard && quiet > END_SILENCE) break
            }
        } finally {
            mic.stop()
            mic.release()
        }
        if (!heard) return null
        val all = ShortArray(frames.size * FRAME)
        frames.forEachIndexed { i, f -> f.copyInto(all, i * FRAME) }
        return all
    }

    /** Record a fixed length of audio (used to train "Hey Jarvis" to your voice). */
    fun recordFor(millis: Int): ShortArray {
        val mic = openMic() ?: throw IOException("The microphone is busy.")
        val out = ShortArray(RATE * millis / 1000)
        try {
            mic.startRecording()
            var filled = 0
            while (filled < out.size) {
                val read = mic.read(out, filled, out.size - filled)
                if (read <= 0) throw IOException("The microphone stopped working.")
                filled += read
            }
        } finally {
            mic.stop()
            mic.release()
        }
        return out
    }

    /** The "Hey Jarvis" listener may take a moment to let go of the mic. */
    private fun openMic(): AudioRecord? {
        val buffer = maxOf(AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT), FRAME * 2 * 4)
        repeat(5) {
            try {
                val mic = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, RATE,
                    AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, buffer)
                if (mic.state == AudioRecord.STATE_INITIALIZED) return mic
                mic.release()
            } catch (e: SecurityException) {
                throw IOException("Jarvis Link isn't allowed to use the microphone.")
            }
            Thread.sleep(250)
        }
        return null
    }

    private fun rms(frame: ShortArray): Double {
        var sum = 0.0
        for (s in frame) sum += s.toDouble() * s
        return sqrt(sum / frame.size)
    }
}
