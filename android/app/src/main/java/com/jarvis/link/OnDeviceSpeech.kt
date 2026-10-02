package com.jarvis.link

import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.ParcelFileDescriptor
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import org.json.JSONArray
import java.io.OutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Speech-to-text on the phone itself, as you speak - so the words are ready the moment you
 * stop, with no trip to the PC. The phone's recogniser is fed the audio Jarvis Link is
 * already recording, rather than opening the mic itself (which pauses videos).
 * If it can't make out the words, the recording goes to Whisper on the PC as before.
 */
class OnDeviceSpeech(private val ctx: Context) {

    private val main = Handler(Looper.getMainLooper())
    private val writer = Executors.newSingleThreadExecutor() // never let a slow recogniser hold up recording
    private var recognizer: SpeechRecognizer? = null
    private var pipe: OutputStream? = null
    @Volatile private var words: String? = null
    private val done = CountDownLatch(1)

    /** Call on the main thread. False if this phone can't recognise speech offline. */
    fun start(): Boolean {
        if (Build.VERSION.SDK_INT < 33 || !SpeechRecognizer.isOnDeviceRecognitionAvailable(ctx)) return false
        return try {
            val (readEnd, writeEnd) = ParcelFileDescriptor.createPipe()
            pipe = ParcelFileDescriptor.AutoCloseOutputStream(writeEnd)
            recognizer = SpeechRecognizer.createOnDeviceSpeechRecognizer(ctx).apply {
                setRecognitionListener(object : RecognitionListener {
                    override fun onResults(results: Bundle?) {
                        words = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                        done.countDown()
                    }
                    override fun onError(error: Int) = done.countDown()
                    override fun onReadyForSpeech(params: Bundle?) {}
                    override fun onBeginningOfSpeech() {}
                    override fun onRmsChanged(rmsdB: Float) {}
                    override fun onBufferReceived(buffer: ByteArray?) {}
                    override fun onEndOfSpeech() {}
                    override fun onPartialResults(partialResults: Bundle?) {}
                    override fun onEvent(eventType: Int, params: Bundle?) {}
                })
                startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                    putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                    putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE, readEnd)
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_CHANNEL_COUNT, 1)
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_ENCODING, AudioFormat.ENCODING_PCM_16BIT)
                    putExtra(RecognizerIntent.EXTRA_AUDIO_SOURCE_SAMPLING_RATE, 16_000)
                    // Names Jarvis knows, so it writes "Kofi" rather than "coffee"
                    putStringArrayListExtra(RecognizerIntent.EXTRA_BIASING_STRINGS, ArrayList(names()))
                })
            }
            readEnd.close() // the recogniser has its own copy now
            true
        } catch (e: Exception) {
            cancel()
            false
        }
    }

    /** Pass on the next 80 ms of audio (from the recording thread). */
    fun feed(frame: ShortArray) {
        val bytes = ByteArray(frame.size * 2)
        for (i in frame.indices) {
            bytes[i * 2] = frame[i].toInt().toByte()
            bytes[i * 2 + 1] = (frame[i].toInt() shr 8).toByte()
        }
        writer.execute { runCatching { pipe?.write(bytes) } }
    }

    /** Recording is over: wait briefly for the words. Null if it couldn't tell. */
    fun finish(waitMs: Long): String? {
        writer.execute { runCatching { pipe?.close() } } // end of audio = recognise now
        done.await(waitMs, TimeUnit.MILLISECONDS)
        cancel()
        return words?.takeIf { it.isNotBlank() }
    }

    fun cancel() {
        main.post {
            runCatching { recognizer?.destroy() } // also unblocks a stuck write
            recognizer = null
        }
        writer.execute { runCatching { pipe?.close() } }
        writer.shutdown()
    }

    /** People and places from Jarvis's memory (copied from the PC). */
    private fun names(): List<String> {
        val facts = runCatching { JSONArray(PcLink.prefs(ctx).getString("memory", "[]")) }.getOrNull() ?: return emptyList()
        val text = (0 until facts.length()).joinToString(" ") { facts.getString(it) }
        return Regex("\\b[A-Z][a-zA-Z]{1,}\\b").findAll(text).map { it.value }
            .filter { it !in NOT_NAMES }.distinct().take(30).toList()
    }

    companion object {
        private val NOT_NAMES = setOf("The", "My", "His", "Her", "Our", "Their", "She", "He", "They", "We",
            "You", "Jarvis", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    }
}
