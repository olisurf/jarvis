package com.jarvis.link

import android.app.AlarmManager
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.media.AudioManager
import android.provider.AlarmClock
import android.view.KeyEvent
import java.text.SimpleDateFormat
import java.util.Locale

/** Torch, Do Not Disturb, volume, music, alarms and timers - used by quick commands and by the PC. */
object PhoneControl {

    fun run(ctx: Context, action: String, value: String): String {
        val v = value.trim().lowercase()
        return when (action.trim().lowercase()) {
            "torch", "flashlight" -> torch(ctx, v != "off")
            "dnd", "do not disturb" -> dnd(ctx, v != "off")
            "volume" -> volume(ctx, v)
            "music", "media" -> music(ctx, v)
            "alarm" -> alarm(ctx, v)
            "timer" -> timer(ctx, v.toDoubleOrNull() ?: throw IllegalArgumentException("How many minutes?"))
            "alarms", "check_alarms" -> alarms(ctx)
            "show_alarms" -> showAlarms(ctx)
            "cancel_alarm" -> cancelAlarm(ctx, v)
            else -> throw IllegalArgumentException("I can't control \"$action\" on the phone.")
        }
    }

    fun torch(ctx: Context, on: Boolean): String {
        val cameras = ctx.getSystemService(CameraManager::class.java)
        val withFlash = cameras.cameraIdList.firstOrNull {
            cameras.getCameraCharacteristics(it).get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
        } ?: throw IllegalStateException("This phone has no torch.")
        cameras.setTorchMode(withFlash, on)
        return if (on) "Torch on." else "Torch off."
    }

    fun dnd(ctx: Context, on: Boolean): String {
        val notifications = ctx.getSystemService(NotificationManager::class.java)
        if (!notifications.isNotificationPolicyAccessGranted) {
            throw IllegalStateException("Jarvis Link isn't allowed to change Do Not Disturb: tap the gear to allow it.")
        }
        notifications.setInterruptionFilter(
            if (on) NotificationManager.INTERRUPTION_FILTER_PRIORITY else NotificationManager.INTERRUPTION_FILTER_ALL)
        return if (on) "Do Not Disturb is on." else "Do Not Disturb is off."
    }

    fun volume(ctx: Context, value: String): String {
        val audio = ctx.getSystemService(AudioManager::class.java)
        val stream = AudioManager.STREAM_MUSIC
        val max = audio.getStreamMaxVolume(stream)
        when (value) {
            "up", "louder" -> audio.adjustStreamVolume(stream, AudioManager.ADJUST_RAISE, 0)
            "down", "quieter", "lower" -> audio.adjustStreamVolume(stream, AudioManager.ADJUST_LOWER, 0)
            "mute", "off" -> audio.setStreamVolume(stream, 0, 0)
            "max", "full" -> audio.setStreamVolume(stream, max, 0)
            else -> {
                val percent = value.removeSuffix("%").trim().toIntOrNull()?.coerceIn(0, 100)
                    ?: throw IllegalArgumentException("Volume needs up, down, mute or a number from 0 to 100.")
                audio.setStreamVolume(stream, Math.round(percent / 100f * max), 0)
            }
        }
        return "Volume is at ${audio.getStreamVolume(stream) * 100 / max}%."
    }

    /** Like pressing the buttons on headphones: works with Spotify, YouTube Music, etc. */
    fun music(ctx: Context, value: String): String {
        val (key, said) = when (value) {
            "play", "resume" -> KeyEvent.KEYCODE_MEDIA_PLAY to "Playing."
            "pause", "stop" -> KeyEvent.KEYCODE_MEDIA_PAUSE to "Paused."
            "next", "skip" -> KeyEvent.KEYCODE_MEDIA_NEXT to "Next track."
            "previous", "back" -> KeyEvent.KEYCODE_MEDIA_PREVIOUS to "Previous track."
            else -> throw IllegalArgumentException("Music can play, pause, next or previous.")
        }
        val audio = ctx.getSystemService(AudioManager::class.java)
        audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, key))
        audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, key))
        return said
    }

    /** value: "HH:MM" in 24-hour time. Set silently in the phone's Clock app. */
    fun alarm(ctx: Context, value: String): String {
        val (hour, minute) = value.split(":").map { it.trim().toInt() }.let { it[0] to it.getOrElse(1) { 0 } }
        require(hour in 0..23 && minute in 0..59) { "That isn't a valid time." }
        ctx.startActivity(Intent(AlarmClock.ACTION_SET_ALARM)
            .putExtra(AlarmClock.EXTRA_HOUR, hour)
            .putExtra(AlarmClock.EXTRA_MINUTES, minute)
            .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return "Alarm set for %02d:%02d.".format(hour, minute)
    }

    fun timer(ctx: Context, minutes: Double): String {
        val seconds = (minutes * 60).toInt().coerceIn(1, 24 * 3600)
        ctx.startActivity(Intent(AlarmClock.ACTION_SET_TIMER)
            .putExtra(AlarmClock.EXTRA_LENGTH, seconds)
            .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return if (seconds < 120) "Timer set for $seconds seconds." else "Timer set for ${seconds / 60} minutes."
    }

    /** Android only tells apps the NEXT alarm, not the whole list (that's private to the Clock app). */
    fun alarms(ctx: Context): String {
        val next = nextAlarm(ctx) ?: return "There are no alarms set on the phone."
        return "Your next alarm is at $next. (Android only shares the next one - " +
            "\"show my alarms\" opens the Clock app with the full list.)"
    }

    /** Opens the Clock app's alarm list. */
    fun showAlarms(ctx: Context): String {
        ctx.startActivity(Intent(AlarmClock.ACTION_SHOW_ALARMS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return "Opened your alarms in the Clock app."
    }

    /**
     * Turns off the alarm set for HH:MM, then checks it really went - some Clock apps
     * quietly ignore the request, and Jarvis must never claim it worked when it didn't.
     */
    fun cancelAlarm(ctx: Context, value: String): String {
        val (hour, minute) = value.split(":").map { it.trim().toInt() }.let { it[0] to it.getOrElse(1) { 0 } }
        val wanted = "%02d:%02d".format(hour, minute)
        val before = nextAlarm(ctx)
        ctx.startActivity(Intent(AlarmClock.ACTION_DISMISS_ALARM)
            .putExtra(AlarmClock.EXTRA_ALARM_SEARCH_MODE, AlarmClock.ALARM_SEARCH_MODE_TIME)
            .putExtra(AlarmClock.EXTRA_HOUR, hour)
            .putExtra(AlarmClock.EXTRA_MINUTES, minute)
            .putExtra(AlarmClock.EXTRA_IS_PM, hour >= 12)
            .putExtra(AlarmClock.EXTRA_SKIP_UI, true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        Thread.sleep(2500) // give the Clock app a moment
        val after = nextAlarm(ctx)
        return when {
            after == null || !after.startsWith(wanted) ->
                "Done - the $wanted alarm is off." + (after?.let { " Your next alarm is now at $it." } ?: "")
            before == after -> {
                showAlarms(ctx)
                "The Clock app didn't turn off the $wanted alarm, so I've opened your alarms - switch it off there."
            }
            else -> "I asked the Clock app to turn off the $wanted alarm, but couldn't confirm it - please check."
        }
    }

    /** The next alarm on the phone, e.g. "06:30 tomorrow", or null. */
    fun nextAlarm(ctx: Context): String? {
        val next = ctx.getSystemService(AlarmManager::class.java).nextAlarmClock ?: return null
        return SimpleDateFormat("HH:mm 'on' EEEE", Locale.UK).format(next.triggerTime)
    }
}
