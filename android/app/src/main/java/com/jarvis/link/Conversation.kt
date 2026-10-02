package com.jarvis.link

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.media.MediaPlayer
import android.media.ToneGenerator
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import org.json.JSONObject
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Locale
import kotlin.concurrent.thread

/**
 * Talking to Jarvis by voice: listen -> ask the PC -> speak the answer -> listen for a
 * follow-up. Shared by the full screen (MainActivity) and the floating card (Bubble).
 * While it runs, other audio (a film, music) is turned down rather than stopped.
 */
class Conversation(private val ctx: Context, private val ui: Ui) {

    /** What a screen showing the conversation must do. */
    interface Ui {
        fun mood(mood: OrbView.Mood)
        fun voiceLevel(level: Float)
        fun show(text: String)
        /** Show Allow / Deny; call [answer] when tapped. Returns a function that hides them. */
        fun askApproval(question: String, answer: (Boolean) -> Unit): () -> Unit
        /** The conversation is over (the floating card uses this to tidy itself away). */
        fun finished() {}
        /** The phone is locked and this needs it unlocked: ask, then call [retry]. */
        fun needUnlock(retry: () -> Unit) {}
    }

    @Volatile var asking = false
        private set
    /** Is the phone locked right now? Then only non-private things are answered. */
    var isLocked: () -> Boolean = { false }
    var listening = false
        private set

    private val main = Handler(Looper.getMainLooper())
    private val audio = ctx.getSystemService(AudioManager::class.java)
    private val duckOthers = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
        .setAudioAttributes(ASSISTANT).build()
    private val beep = ToneGenerator(AudioManager.STREAM_MUSIC, 70)
    @Volatile private var stopRequested = false // the mic button, tapped while listening
    private lateinit var tts: TextToSpeech
    private var player: MediaPlayer? = null // plays what tts wrote to a file (see say())
    private var sayId: String? = null // what's being spoken, sentence by sentence
    private var sayTotal = 0
    private var sayPlayed = 0
    private val sayReady = ArrayDeque<File>()
    private var voice = false // started by voice: listen again after each answer
    private var followUp = false // listening again right after an answer
    private var approval: ((Boolean) -> Unit)? = null // waiting for a spoken "OK" or "no"
    private var approvalTries = 0
    private var lastAnswer = ""
    private var session = 0 // bumped by cancel(), so a late answer from the PC is ignored

    init {
        tts = TextToSpeech(ctx) { status -> // called later, once the voice engine is ready
            if (status == TextToSpeech.SUCCESS) {
                tts.language = Locale.UK
            }
        }
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String?) {}
            override fun onDone(id: String?) { main.post { play(id) } } // the file is written
            @Deprecated("Deprecated in Java")
            override fun onError(id: String?) { onDone(id) }
        })
    }

    /** "Hey Jarvis": listen now, and keep listening for follow-ups after each answer. */
    fun startVoice() {
        voice = true
        listen()
    }

    /** The mic button: start listening, or stop if already listening. */
    fun listen() {
        if (asking) return
        if (listening) {
            stopRequested = true
            return
        }
        stopSpeaking()
        val micWasWithWakeWord = !active
        holdMic()
        // The "Hey Jarvis" listener needs a moment to let go of the mic
        if (micWasWithWakeWord) main.postDelayed({ startRecogniser() }, 150) else startRecogniser()
    }

    /** Send a request to Jarvis on the PC, then show and speak the answer. */
    fun ask(request: String, shown: String) {
        val link = PcLink.load(ctx) ?: run {
            ui.show("Not linked to your PC yet - tap the gear.")
            return end()
        }
        if (asking) return
        asking = true
        followUp = false
        holdMic() // so the "Hey Jarvis" listener doesn't hear the spoken answer
        ui.mood(OrbView.Mood.THINKING)
        ui.show("$shown\n\nThinking…")
        val mine = session
        val locked = isLocked()
        thread {
            // 1. Simple things (time, torch, alarms...) are done right here, instantly
            val quick = QuickCommands.handle(ctx, request, locked)
            var needsUnlock = false
            val started = System.currentTimeMillis()
            // 2. Everything else goes to Jarvis on the PC...
            if (quick == null) thread { watchForApprovals(link, mine) }
            val answer = quick ?: try {
                val reply = link.post("/api/ask", JSONObject().put("text", request).put("locked", locked),
                    timeoutMs = 300_000)
                needsUnlock = reply.optBoolean("needs_unlock")
                reply.optString("reply")
            } catch (e: Exception) {
                // 3. ...or, if the PC is off or out of reach, to the backup brain on the phone
                if (pcUnreachable(e)) {
                    try { GeminiDirect.ask(ctx, request, includeMemory = !locked) } catch (backup: Exception) { backup.message ?: "I can't answer right now." }
                } else {
                    "I can't reach your PC: ${e.message ?: "no connection"}."
                }
            }
            asking = false
            Log.d(TIMING, "${if (quick != null) "quick command" else "answer"} in ${System.currentTimeMillis() - started} ms")
            main.post {
                if (mine != session) return@post // cancelled meanwhile
                if (needsUnlock) {
                    // Private: unlock first (face or fingerprint), then the same request runs again
                    val notice = "That needs your phone unlocked."
                    ui.show(notice)
                    ui.mood(OrbView.Mood.IDLE)
                    voice = false
                    say(notice, "unlock")
                    ui.needUnlock { ask(request, shown) }
                    return@post
                }
                lastAnswer = answer
                ui.show(answer)
                ui.mood(OrbView.Mood.SPEAKING)
                say(answer, "reply")
            }
        }
    }

    /** Stop listening and speaking straight away. */
    fun cancel() {
        session++
        stopRequested = true
        listening = false
        stopSpeaking()
        ui.mood(OrbView.Mood.IDLE)
        end()
    }

    fun release() {
        cancel()
        tts.shutdown()
        beep.release()
    }

    // ------------------------------------------------------------ internals

    /** True when the PC couldn't be reached at all (rather than answering with a problem). */
    private fun pcUnreachable(e: Exception) = e is java.net.ConnectException ||
        e is java.net.NoRouteToHostException || e is java.net.UnknownHostException ||
        (e is java.net.SocketTimeoutException && e.message.orEmpty().contains("connect", ignoreCase = true))

    /**
     * Speak by writing the speech to a file and playing it ourselves. Google's voice engine,
     * left to play it, grabs the audio exclusively and that pauses YouTube; this way the
     * film is only turned down (by holdMic's request) and keeps playing.
     */
    private fun say(text: String, id: String) {
        stopSpeaking()
        // One sentence at a time, so Jarvis starts talking as soon as the first one is ready
        val parts = sentences(text)
        sayId = id
        sayTotal = parts.size
        sayPlayed = 0
        parts.forEachIndexed { i, part -> tts.synthesizeToFile(part, null, File(ctx.cacheDir, "say$i.wav"), "$id#$i") }
    }

    /** A sentence has been written to its file: play it now, or after the one playing. */
    private fun play(utterance: String?) {
        val (id, index) = utterance?.split("#")?.takeIf { it.size == 2 } ?: return
        if (id != sayId) return // from something that was stopped
        sayReady.addLast(File(ctx.cacheDir, "say$index.wav"))
        if (player == null) playNext()
    }

    private fun playNext() {
        val file = sayReady.removeFirstOrNull() ?: run {
            if (sayPlayed >= sayTotal) sayId?.let { sayId = null; spoken(it) }
            return
        }
        val next = MediaPlayer()
        player = next
        next.setAudioAttributes(ASSISTANT)
        next.setOnCompletionListener { finished() }
        next.setOnErrorListener { _, _, _ -> finished(); true }
        try {
            next.setDataSource(file.path)
            next.prepare()
            next.start()
        } catch (e: Exception) {
            finished()
        }
    }

    private fun finished() {
        player?.release()
        player = null
        sayPlayed++
        playNext()
    }

    private fun stopSpeaking() {
        tts.stop()
        player?.release()
        player = null
        sayId = null
        sayReady.clear()
    }

    /** Split into sentences, joining very short ones so the voice doesn't sound choppy. */
    private fun sentences(text: String): List<String> {
        val out = mutableListOf<String>()
        for (piece in text.split(Regex("(?<=[.!?])\\s+"))) {
            if (out.isNotEmpty() && out.size > 1 && out.last().length < 40) out[out.size - 1] = out.last() + " " + piece
            else out += piece
        }
        return out.filter { it.isNotBlank() }.ifEmpty { listOf(text) }
    }

    private fun holdMic() {
        active = true
        activeSince = System.currentTimeMillis()
        audio.requestAudioFocus(duckOthers) // turn the film down, don't stop it
    }

    /** Give the mic back to the "Hey Jarvis" listener and the volume back to other apps. */
    private fun end() {
        voice = false
        followUp = false
        approval = null
        active = false
        audio.abandonAudioFocusRequest(duckOthers)
        ui.finished()
    }

    private fun spoken(id: String?) {
        when (id) {
            "approval" -> if (approval != null) startRecogniser()
            "reply" -> if (!asking) {
                ui.mood(OrbView.Mood.IDLE)
                if (voice) {
                    followUp = true // listen for a follow-up, like the PC does
                    listen()
                } else {
                    end()
                }
            }
        }
    }

    /** Record until the user stops talking, then have the PC (Whisper) write down what they said. */
    private fun startRecogniser() {
        activeSince = System.currentTimeMillis()
        val link = PcLink.load(ctx) ?: return heard(null)
        val mine = session
        listening = true
        stopRequested = false
        beep.startTone(ToneGenerator.TONE_PROP_BEEP, 120) // "go ahead"
        ui.mood(OrbView.Mood.LISTENING)
        ui.show(if (approval != null) "Say OK or no…" else "Listening…")
        val onDevice = OnDeviceSpeech(ctx)
        val live = onDevice.start() // recognise on the phone as you speak, if it can
        thread {
            val text = try {
                val speech = Recorder.record(
                    stopped = { stopRequested || mine != session },
                    level = { main.post { ui.voiceLevel(it) } },
                    onFrame = { if (live) onDevice.feed(it) },
                )
                val stopped = System.currentTimeMillis()
                if (speech == null) {
                    onDevice.cancel()
                    null
                } else {
                    main.post { if (mine == session) ui.mood(OrbView.Mood.THINKING) }
                    // Instant, on the phone - or Whisper on the PC if the phone couldn't tell
                    val quick = if (live) onDevice.finish(1500) else null
                    Log.d(TIMING, "on-device: ${quick?.let { "\"$it\"" } ?: "no result"} in ${System.currentTimeMillis() - stopped} ms")
                    quick ?: run {
                        val bytes = ByteBuffer.allocate(speech.size * 2).order(ByteOrder.LITTLE_ENDIAN)
                        speech.forEach { bytes.putShort(it) }
                        link.postBytes("/api/phone/transcribe", bytes.array(), 60_000).optString("text").also {
                            Log.d(TIMING, "PC Whisper: \"$it\" in ${System.currentTimeMillis() - stopped} ms")
                        }
                    }
                }
            } catch (e: Exception) {
                main.post {
                    if (mine != session) return@post
                    listening = false
                    ui.mood(OrbView.Mood.IDLE)
                    ui.show(e.message ?: "Something went wrong with the microphone.")
                    end()
                }
                return@thread
            }
            main.post {
                if (mine != session) return@post
                listening = false
                heard(text)
            }
        }
    }

    private fun heard(text: String?) {
        when {
            approval != null -> answerApproval(text)
            text.isNullOrBlank() -> {
                ui.mood(OrbView.Mood.IDLE)
                ui.show(if (followUp) lastAnswer else "I didn't catch that.") // quiet after an answer just ends it
                end()
            }
            else -> ask(text, "“$text”")
        }
    }

    /** While Jarvis works, show any "Jarvis needs your OK" questions. */
    private fun watchForApprovals(link: PcLink, mine: Int) {
        val shownIds = mutableSetOf<String>()
        while (asking && mine == session) {
            try {
                val pending = link.get("/api/state", 10_000).optJSONArray("pending")
                for (i in 0 until (pending?.length() ?: 0)) {
                    val item = pending!!.getJSONObject(i)
                    val id = item.getString("id")
                    if (shownIds.add(id)) main.post { askApproval(link, id, item.getString("question")) }
                }
            } catch (e: Exception) { /* try again next round */ }
            Thread.sleep(1500)
        }
    }

    private fun askApproval(link: PcLink, id: String, question: String) {
        fun answer(allow: Boolean) = thread {
            runCatching { link.post("/api/approve", JSONObject().put("id", id).put("allow", allow)) }
        }
        val wants = question.replace("Jarvis wants to", "Wants to")
        val hideButtons = ui.askApproval(wants) { allow -> // tapped
            approval = null
            stopRequested = true
            listening = false
            answer(allow)
            ui.mood(OrbView.Mood.THINKING)
        }
        // Or answer out loud: read it out, then listen for OK / no
        approvalTries = 0
        approval = { allow ->
            approval = null
            hideButtons()
            answer(allow)
            ui.show(if (allow) "Allowed." else "Denied.")
            ui.mood(OrbView.Mood.THINKING) // Jarvis carries on with the request
        }
        say("${wants.replace("Wants to", "I'd like to")}. Say OK, or no.", "approval")
    }

    /** Turn a spoken answer into allow / deny. "No" words win, so "no, don't send it" is a no. */
    private fun answerApproval(heard: String?) {
        val decide = approval ?: return
        val words = heard.orEmpty().lowercase().replace(Regex("[^a-z' ]"), " ").split(" ").filter { it.isNotBlank() }
        when {
            words.any { it in NO_WORDS } -> decide(false)
            words.any { it in YES_WORDS } -> decide(true)
            approvalTries++ < 1 -> say("Sorry, was that OK, or no?", "approval")
            else -> { // give up listening; the Allow / Deny buttons are still there
                approval = null
                ui.mood(OrbView.Mood.THINKING)
                ui.show("Tap Allow or Deny.")
            }
        }
    }

    companion object {
        private const val TIMING = "JarvisTiming" // adb logcat -s JarvisTiming

        // Shared with WakeWordService: while true, the mic belongs to a conversation
        @Volatile var active = false
        @Volatile var activeSince = 0L

        private val ASSISTANT = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ASSISTANT)
            .build()
        private val YES_WORDS = setOf("ok", "okay", "yes", "yeah", "yep", "yup", "sure", "allow", "approve",
            "go", "send", "do", "fine", "alright", "affirmative", "proceed", "confirm")
        private val NO_WORDS = setOf("no", "nope", "nah", "don't", "dont", "deny", "cancel", "stop", "not",
            "negative", "never", "wait")
    }
}
