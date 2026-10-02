package com.jarvis.link

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * After the phone restarts (or Jarvis Link is updated): put reminders back, and - because
 * Android won't let an app switch the mic on by itself at start-up - show a notification
 * that turns "Hey Jarvis" back on with one tap.
 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        JarvisListener.reconnect(ctx) // after an update the listener may not restart by itself
        Nudges.rescheduleReminders(ctx)
        if (!WakeWordService.enabled(ctx)) return
        val open = PendingIntent.getActivity(ctx, 3, Intent(ctx, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra(MainActivity.EXTRA_QUIET_START, true),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        Nudges.post(ctx, 3, "Tap to switch on \"Hey Jarvis\"", "Android needs one tap after a restart or update.", open)
    }
}
