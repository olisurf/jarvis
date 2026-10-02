package com.jarvis.link

import android.Manifest
import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.BatteryManager
import android.provider.CalendarContract.Instances
import android.content.ContentUris
import org.json.JSONArray
import org.json.JSONObject
import java.util.Calendar

/**
 * Jarvis speaking up on its own - as quiet notifications, never interrupting what you're
 * watching: reminders you asked for, an event coming up, a flat battery, a short night,
 * and a "good morning" with your brief.
 */
object Nudges {

    private const val CHANNEL = "nudges"
    private const val MINUTE = 60_000L

    /** Called every few minutes by JarvisListener (which is always running). */
    fun check(ctx: Context) {
        val prefs = PcLink.prefs(ctx)
        if (System.currentTimeMillis() - prefs.getLong("nudges_checked", 0) < 5 * MINUTE) return
        prefs.edit().putLong("nudges_checked", System.currentTimeMillis()).apply()
        runCatching { upcomingEvent(ctx) }
        runCatching { battery(ctx) }
    }

    /** An event starting in the next 25-35 minutes (once per event). */
    private fun upcomingEvent(ctx: Context) {
        if (!Sms.allowed(ctx, Manifest.permission.READ_CALENDAR)) return
        val now = System.currentTimeMillis()
        val uri = Instances.CONTENT_URI.buildUpon().also {
            ContentUris.appendId(it, now + 25 * MINUTE)
            ContentUris.appendId(it, now + 35 * MINUTE)
        }.build()
        ctx.contentResolver.query(uri, arrayOf(Instances.EVENT_ID, Instances.TITLE, Instances.BEGIN, Instances.ALL_DAY),
            "${Instances.VISIBLE} = 1", null, null)?.use { rows ->
            while (rows.moveToNext()) {
                if (rows.getInt(3) == 1) continue // all-day events don't need a heads-up
                val begin = rows.getLong(2)
                if (begin < now + 25 * MINUTE) continue
                val tag = "event-${rows.getLong(0)}-$begin"
                if (once(ctx, tag)) {
                    post(ctx, tag.hashCode(), "Coming up in 30 minutes",
                        "${rows.getString(1) ?: "An event"} at ${SleepTracker.clock(begin)}")
                }
            }
        }
    }

    /** 15% or less and not charging (once per discharge). */
    private fun battery(ctx: Context) {
        val battery = ctx.getSystemService(BatteryManager::class.java)
        val level = battery.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        val prefs = PcLink.prefs(ctx)
        if (battery.isCharging || level > 20) {
            prefs.edit().putBoolean("battery_warned", false).apply()
            return
        }
        if (level <= 15 && !prefs.getBoolean("battery_warned", false)) {
            prefs.edit().putBoolean("battery_warned", true).apply()
            post(ctx, 15, "Battery at $level%", "And it isn't charging - worth plugging in soon.")
        }
    }

    /** First unlock of the morning: offer the brief, and mention a short night. */
    fun goodMorning(ctx: Context) {
        val hour = Calendar.getInstance().get(Calendar.HOUR_OF_DAY)
        if (hour !in 4..11) return
        val today = Calendar.getInstance().get(Calendar.DAY_OF_YEAR)
        if (!once(ctx, "morning-$today")) return
        val lastNight = runCatching { SleepTracker.nights(ctx, 1).lastOrNull() }.getOrNull()
        val sleep = lastNight?.let {
            val hours = "%.1f".format(it.hours)
            if (it.hours < 5) "Only $hours hours of sleep - go easy on yourself today." else "You slept $hours hours."
        } ?: ""
        val brief = PendingIntent.getActivity(ctx, 7, Intent(ctx, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra(MainActivity.EXTRA_BRIEF, true),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        post(ctx, 7, "Good morning", "$sleep Tap for your morning brief.".trim(), brief)
    }

    // ------------------------------------------------------------ reminders

    /** A reminder the user asked for (from the PC's set_reminder). Survives restarts. */
    fun addReminder(ctx: Context, text: String, at: Long): String {
        val prefs = PcLink.prefs(ctx)
        val all = JSONArray(prefs.getString("reminders", "[]"))
        val id = (System.currentTimeMillis() % 1_000_000).toInt()
        all.put(JSONObject().put("id", id).put("text", text).put("at", at))
        prefs.edit().putString("reminders", all.toString()).apply()
        schedule(ctx, id, text, at)
        return "I'll remind you at ${SleepTracker.clock(at)}: $text"
    }

    /** After a restart, Android forgets scheduled alarms - set them again. */
    fun rescheduleReminders(ctx: Context) {
        val all = JSONArray(PcLink.prefs(ctx).getString("reminders", "[]"))
        for (i in 0 until all.length()) {
            val r = all.getJSONObject(i)
            schedule(ctx, r.getInt("id"), r.getString("text"), r.getLong("at"))
        }
    }

    private fun schedule(ctx: Context, id: Int, text: String, at: Long) {
        val intent = PendingIntent.getBroadcast(ctx, id, Intent(ctx, ReminderReceiver::class.java)
            .putExtra("id", id).putExtra("text", text), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val alarms = ctx.getSystemService(AlarmManager::class.java)
        val time = maxOf(at, System.currentTimeMillis() + 1000) // missed while off: remind now
        if (alarms.canScheduleExactAlarms()) {
            alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, time, intent)
        } else {
            alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, time, intent) // within a few minutes
        }
    }

    class ReminderReceiver : BroadcastReceiver() {
        override fun onReceive(ctx: Context, intent: Intent) {
            val id = intent.getIntExtra("id", 0)
            post(ctx, id, "Reminder", intent.getStringExtra("text") ?: "")
            val prefs = PcLink.prefs(ctx)
            val all = JSONArray(prefs.getString("reminders", "[]"))
            val left = JSONArray()
            for (i in 0 until all.length()) if (all.getJSONObject(i).getInt("id") != id) left.put(all.getJSONObject(i))
            prefs.edit().putString("reminders", left.toString()).apply()
        }
    }

    // ------------------------------------------------------------ helpers

    /** True the first time a tag is seen (remembers the last 50). */
    private fun once(ctx: Context, tag: String): Boolean {
        val prefs = PcLink.prefs(ctx)
        val seen = JSONArray(prefs.getString("nudged", "[]"))
        for (i in 0 until seen.length()) if (seen.getString(i) == tag) return false
        seen.put(tag)
        val trimmed = JSONArray()
        for (i in maxOf(0, seen.length() - 50) until seen.length()) trimmed.put(seen.getString(i))
        prefs.edit().putString("nudged", trimmed.toString()).apply()
        return true
    }

    fun post(ctx: Context, id: Int, title: String, text: String, tap: PendingIntent? = null) {
        val manager = ctx.getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(NotificationChannel(CHANNEL, "Jarvis nudges", NotificationManager.IMPORTANCE_DEFAULT))
        val open = tap ?: PendingIntent.getActivity(ctx, 0, Intent(ctx, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        manager.notify(id, Notification.Builder(ctx, CHANNEL)
            .setSmallIcon(R.drawable.ic_mic)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(open)
            .setAutoCancel(true)
            .build())
    }
}
