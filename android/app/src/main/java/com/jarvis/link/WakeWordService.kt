package com.jarvis.link

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.KeyguardManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.util.Log
import kotlin.concurrent.thread

/**
 * Listens for "Hey Jarvis" in the background, then pops Jarvis up on screen.
 * Android requires a visible notification while an app uses the mic like this.
 * While you're talking to Jarvis the mic is handed over to the speech recogniser.
 */
class WakeWordService : Service() {

    @Volatile private var running = false
    private val main = Handler(Looper.getMainLooper())
    private var bubble: Bubble? = null // the floating card, made on first use

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            PcLink.prefs(this).edit().putBoolean(PREF, false).apply()
            stopSelf()
            return START_NOT_STICKY
        }
        try {
            startForeground(1, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
        } catch (e: Exception) { // Android only allows this while the app is on screen
            Log.w(TAG, "Couldn't start listening: ${e.message}")
            stopSelf()
            return START_NOT_STICKY
        }
        if (!running) {
            running = true
            thread(name = "hey-jarvis") { listen() }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        main.post { bubble?.release(); bubble = null }
        super.onDestroy()
    }

    private fun listen() {
        val detector = try { WakeWord(this) } catch (e: Exception) {
            Log.e(TAG, "Wake-word models failed to load", e)
            stopSelf()
            return
        }
        detector.use {
            while (running) {
                if (Conversation.active) {
                    // Safety net: if Jarvis never opened, or something got stuck, don't stay deaf forever
                    val idle = System.currentTimeMillis() - Conversation.activeSince
                    val showing = MainActivity.visible || bubbleShowing
                    if ((!showing && idle > 60_000) || idle > 6 * 60_000) Conversation.active = false
                    Thread.sleep(300)
                    continue
                }
                listenUntilWoken(detector)
            }
        }
    }

    private fun listenUntilWoken(detector: WakeWord) {
        val minimum = AudioRecord.getMinBufferSize(16_000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val mic = try {
            AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, 16_000, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, maxOf(minimum, WakeWord.CHUNK * 2 * 4))
        } catch (e: SecurityException) {
            Log.w(TAG, "No microphone permission")
            running = false
            return
        }
        if (mic.state != AudioRecord.STATE_INITIALIZED) {
            mic.release()
            Thread.sleep(5000)
            return
        }
        detector.reset()
        val threshold = PcLink.prefs(this).getFloat(PREF_THRESHOLD, THRESHOLD) // tuned to your voice, if trained
        val chunk = ShortArray(WakeWord.CHUNK)
        try {
            mic.startRecording()
            while (running && !Conversation.active) {
                var filled = 0
                while (filled < chunk.size) {
                    val read = mic.read(chunk, filled, chunk.size - filled)
                    if (read <= 0) return
                    filled += read
                }
                val score = detector.score(chunk)
                if (score > 0.1f) Log.d(TAG, "Hey Jarvis score %.2f".format(score)) // near-misses, for tuning
                if (score > threshold) {
                    wakeUp()
                    return
                }
            }
        } finally {
            mic.stop()
            mic.release()
        }
    }

    @Volatile private var bubbleShowing = false

    /**
     * Over a film or another app: just the floating card, so you stay where you are.
     * The full app only opens when it has to: the phone is locked (unlock first), the
     * screen is off, Jarvis Link is already open, or pop-ups aren't allowed.
     */
    private fun wakeUp() {
        Conversation.active = true // hand the mic to the speech recogniser
        Conversation.activeSince = System.currentTimeMillis()
        val locked = getSystemService(KeyguardManager::class.java).isKeyguardLocked
        val screenOn = getSystemService(PowerManager::class.java).isInteractive
        if (!MainActivity.visible && !locked && screenOn && Settings.canDrawOverlays(this)) {
            main.post {
                val card = bubble ?: Bubble(this) { showing -> bubbleShowing = showing }.also { bubble = it }
                card.open()
            }
            return
        }
        startActivity(Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            .putExtra(MainActivity.EXTRA_WAKE, true))
    }

    private fun notification(): Notification {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL, "Hey Jarvis", NotificationManager.IMPORTANCE_LOW))
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE)
        val stop = PendingIntent.getService(this, 1, Intent(this, WakeWordService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_mic)
            .setContentTitle("Listening for \"Hey Jarvis\"")
            .setContentText("Say it any time to open Jarvis.")
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Turn off", stop).build())
            .setOngoing(true)
            .build()
    }

    companion object {
        private const val TAG = "HeyJarvis"
        private const val CHANNEL = "wake"
        private const val ACTION_STOP = "stop"
        const val PREF = "hey_jarvis"
        const val PREF_THRESHOLD = "wake_threshold"
        // Lower than the PC's 0.5: tested with African and Indian English voices, which the model
        // scores lower; ordinary speech (even video audio) still scores about 0
        private const val THRESHOLD = 0.3f

        fun enabled(ctx: Context) = PcLink.prefs(ctx).getBoolean(PREF, true)

        /** Start listening (only works while the app is on screen - Android's rule for the mic). */
        fun start(ctx: Context) {
            if (!enabled(ctx) || !Sms.allowed(ctx, android.Manifest.permission.RECORD_AUDIO)) return
            runCatching { ctx.startForegroundService(Intent(ctx, WakeWordService::class.java)) }
        }

        fun stop(ctx: Context) {
            ctx.stopService(Intent(ctx, WakeWordService::class.java))
        }
    }
}
