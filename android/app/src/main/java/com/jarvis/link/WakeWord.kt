package com.jarvis.link

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import java.nio.FloatBuffer

/**
 * Hears "Hey Jarvis" - the same openWakeWord model the PC uses (voice.py), run on the phone.
 * Sound goes through three small models: a spectrogram, a general speech "fingerprint",
 * and finally the Hey Jarvis model, which scores the last 1.3 seconds from 0 to 1.
 */
class WakeWord(ctx: Context) : AutoCloseable {

    private val env = OrtEnvironment.getEnvironment()
    private val spectrogram = load(ctx, "melspectrogram.onnx")
    private val speech = load(ctx, "embedding_model.onnx")
    private val heyJarvis = load(ctx, "hey_jarvis_v0.1.onnx")

    private val audio = FloatArray(CHUNK + OVERLAP) // this chunk plus the end of the last one
    private val melFrames = ArrayDeque<FloatArray>() // 32 numbers per 10 ms, newest last
    private val fingerprints = ArrayDeque<FloatArray>() // 96 numbers per 80 ms, newest last
    private var scored = 0

    init { reset() }

    fun reset() {
        audio.fill(0f)
        melFrames.clear()
        repeat(MEL_WINDOW) { melFrames.addLast(FloatArray(32) { 1f }) }
        fingerprints.clear()
        scored = 0
    }

    /** Feed the next 80 ms of 16 kHz audio (1280 samples). Returns how sure it is it heard "Hey Jarvis". */
    fun score(chunk: ShortArray): Float {
        System.arraycopy(audio, CHUNK, audio, 0, OVERLAP)
        for (i in 0 until CHUNK) audio[OVERLAP + i] = chunk[i].toFloat()

        val mel = run(spectrogram, audio, longArrayOf(1, audio.size.toLong()))
        for (frame in 0 until mel.size / 32) {
            melFrames.addLast(FloatArray(32) { mel[frame * 32 + it] / 10f + 2f }) // same tweak as openWakeWord
        }
        while (melFrames.size > MEL_WINDOW) melFrames.removeFirst()

        val window = FloatArray(MEL_WINDOW * 32)
        melFrames.forEachIndexed { i, frame -> frame.copyInto(window, i * 32) }
        fingerprints.addLast(run(speech, window, longArrayOf(1, MEL_WINDOW.toLong(), 32, 1)))
        if (fingerprints.size > FINGERPRINTS) fingerprints.removeFirst()
        if (fingerprints.size < FINGERPRINTS) return 0f

        val recent = FloatArray(FINGERPRINTS * 96)
        fingerprints.forEachIndexed { i, f -> f.copyInto(recent, i * 96) }
        val score = run(heyJarvis, recent, longArrayOf(1, FINGERPRINTS.toLong(), 96))[0]
        return if (++scored < 5) 0f else score // the first few scores are unreliable
    }

    private fun run(session: OrtSession, data: FloatArray, shape: LongArray): FloatArray =
        OnnxTensor.createTensor(env, FloatBuffer.wrap(data), shape).use { input ->
            session.run(mapOf(session.inputNames.first() to input)).use { result ->
                val output = (result[0] as OnnxTensor).floatBuffer
                FloatArray(output.remaining()).also { output.get(it) }
            }
        }

    private fun load(ctx: Context, name: String): OrtSession =
        env.createSession(ctx.assets.open(name).use { it.readBytes() }, OrtSession.SessionOptions())

    override fun close() {
        spectrogram.close()
        speech.close()
        heyJarvis.close()
    }

    companion object {
        const val CHUNK = 1280 // 80 ms at 16 kHz
        private const val OVERLAP = 480 // 30 ms, so the spectrogram has no gaps between chunks
        private const val MEL_WINDOW = 76
        private const val FINGERPRINTS = 16
    }
}
