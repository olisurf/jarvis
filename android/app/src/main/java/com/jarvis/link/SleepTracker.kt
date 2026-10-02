package com.jarvis.link

import android.app.AppOpsManager
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.Context
import android.os.Process
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale
import kotlin.math.roundToInt

/**
 * Estimates sleep from when the phone's screen was off at night. Android keeps about a
 * week of screen on/off history, so this works from day one, with no watch.
 */
object SleepTracker {

    class Night(val start: Long, val end: Long) {
        val hours get() = (end - start) / 3_600_000.0
    }

    private const val MINUTE = 60_000L
    private const val HOUR = 60 * MINUTE

    /** "Usage access" must be switched on for this app in Settings. */
    fun allowed(ctx: Context): Boolean {
        val ops = ctx.getSystemService(AppOpsManager::class.java)
        return ops.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS,
            Process.myUid(), ctx.packageName) == AppOpsManager.MODE_ALLOWED
    }

    fun nights(ctx: Context, days: Int): List<Night> {
        val now = System.currentTimeMillis()
        val events = ctx.getSystemService(UsageStatsManager::class.java)
            .queryEvents(now - (days + 1) * 24 * HOUR, now)
        val event = UsageEvents.Event()

        // 1. Every stretch of 20+ minutes with the screen off
        val dark = mutableListOf<LongArray>()
        var offSince: Long? = null
        while (events.hasNextEvent()) {
            events.getNextEvent(event)
            when (event.eventType) {
                UsageEvents.Event.SCREEN_NON_INTERACTIVE -> if (offSince == null) offSince = event.timeStamp
                UsageEvents.Event.SCREEN_INTERACTIVE -> offSince?.let { start ->
                    if (event.timeStamp - start >= 20 * MINUTE) dark += longArrayOf(start, event.timeStamp)
                    offSince = null
                }
            }
        }

        // 2. Checking the time at 3am doesn't end the night: join stretches with short gaps
        val blocks = mutableListOf<LongArray>()
        for (stretch in dark) {
            val last = blocks.lastOrNull()
            if (last != null && stretch[0] - last[1] < 10 * MINUTE) last[1] = stretch[1] else blocks += stretch
        }

        // 3. A night = the longest 3h+ block centred overnight (11pm-11am), one per wake-up day
        val byWakeDay = linkedMapOf<Int, Night>()
        for ((start, end) in blocks.map { it[0] to it[1] }) {
            if (end - start < 3 * HOUR) continue
            val middle = Calendar.getInstance().apply { timeInMillis = (start + end) / 2 }
            val hour = middle.get(Calendar.HOUR_OF_DAY)
            if (hour !in 0..10 && hour != 23) continue
            val wakeDay = Calendar.getInstance().apply { timeInMillis = end }.get(Calendar.DAY_OF_YEAR)
            val best = byWakeDay[wakeDay]
            if (best == null || end - start > best.end - best.start) byWakeDay[wakeDay] = Night(start, end)
        }
        return byWakeDay.values.sortedBy { it.start }.takeLast(days)
    }

    /** A plain-text summary for Jarvis (and the Insights screen). */
    fun report(ctx: Context, days: Int): String {
        if (!allowed(ctx)) {
            return "Sleep tracking is off: in Jarvis Link, tap the gear, then \"Allow sleep tracking\"."
        }
        val nights = nights(ctx, days)
        if (nights.isEmpty()) return "No nights recorded yet (the phone keeps about a week of history)."
        val day = SimpleDateFormat("EEE d MMM", Locale.UK)
        val lines = nights.map {
            "${day.format(it.end)}: slept ${clock(it.start)} → ${clock(it.end)} (${"%.1f".format(it.hours)} h)"
        }
        val average = nights.sumOf { it.hours } / nights.size
        return (lines + "" +
            "Average ${"%.1f".format(average)} h a night; usual bedtime ${usual(nights.map { it.start })}, " +
            "usual wake-up ${usual(nights.map { it.end })}." +
            "\n(Estimated from when the phone screen was off.)").joinToString("\n")
    }

    fun clock(time: Long): String = SimpleDateFormat("HH:mm", Locale.UK).format(time)

    /** Average time of day, counted from 6pm so 11pm and 1am average to midnight, not noon. */
    private fun usual(times: List<Long>): String {
        val minutes = times.map {
            val c = Calendar.getInstance().apply { timeInMillis = it }
            (c.get(Calendar.HOUR_OF_DAY) * 60 + c.get(Calendar.MINUTE) - 18 * 60 + 24 * 60) % (24 * 60)
        }
        val average = (minutes.average().roundToInt() + 18 * 60) % (24 * 60)
        return "%02d:%02d".format(average / 60, average % 60)
    }
}
