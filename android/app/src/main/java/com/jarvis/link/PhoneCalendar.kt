package com.jarvis.link

import android.Manifest
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.provider.CalendarContract.Calendars
import android.provider.CalendarContract.Events
import android.provider.CalendarContract.Instances
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale
import java.util.TimeZone

/** Reads and adds events in the phone's calendar (Samsung/Google Calendar share it). */
object PhoneCalendar {

    private const val DAY = 24 * 60 * 60_000L

    fun list(ctx: Context, days: Int): String {
        check(ctx, Manifest.permission.READ_CALENDAR)
        val today = Calendar.getInstance().apply {
            set(Calendar.HOUR_OF_DAY, 0); set(Calendar.MINUTE, 0); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
        }.timeInMillis
        val uri = Instances.CONTENT_URI.buildUpon().also {
            ContentUris.appendId(it, today)
            ContentUris.appendId(it, today + days * DAY)
        }.build()
        val day = SimpleDateFormat("EEE d MMM", Locale.UK)
        val lines = mutableListOf<String>()
        ctx.contentResolver.query(
            uri, arrayOf(Instances.TITLE, Instances.BEGIN, Instances.END, Instances.ALL_DAY, Instances.EVENT_LOCATION),
            "${Instances.VISIBLE} = 1", null, "${Instances.BEGIN} ASC",
        )?.use { rows ->
            while (rows.moveToNext()) {
                val title = rows.getString(0) ?: "(no title)"
                val begin = rows.getLong(1)
                val time = if (rows.getInt(3) == 1) "all day"
                    else "${SleepTracker.clock(begin)}-${SleepTracker.clock(rows.getLong(2))}"
                val place = rows.getString(4)?.takeIf { it.isNotBlank() }?.let { " @ $it" } ?: ""
                lines += "${day.format(begin)} $time: $title$place"
            }
        }
        return lines.joinToString("\n").ifEmpty {
            "Nothing on the calendar for the next $days day${if (days == 1) "" else "s"}."
        }
    }

    fun add(ctx: Context, title: String, start: Long, end: Long, notes: String): String {
        check(ctx, Manifest.permission.WRITE_CALENDAR)
        // The main calendar the phone can write to (usually your Google account's)
        val (calendarId, calendarName) = ctx.contentResolver.query(
            Calendars.CONTENT_URI, arrayOf(Calendars._ID, Calendars.CALENDAR_DISPLAY_NAME),
            "${Calendars.VISIBLE} = 1 AND ${Calendars.CALENDAR_ACCESS_LEVEL} >= ${Calendars.CAL_ACCESS_CONTRIBUTOR}",
            null, "${Calendars.IS_PRIMARY} DESC",
        )?.use { rows -> if (rows.moveToFirst()) rows.getLong(0) to rows.getString(1) else null }
            ?: throw IllegalStateException("There's no calendar on the phone that events can be added to.")
        ctx.contentResolver.insert(Events.CONTENT_URI, ContentValues().apply {
            put(Events.CALENDAR_ID, calendarId)
            put(Events.TITLE, title)
            put(Events.DESCRIPTION, notes)
            put(Events.DTSTART, start)
            put(Events.DTEND, end)
            put(Events.EVENT_TIMEZONE, TimeZone.getDefault().id)
        }) ?: throw IllegalStateException("The calendar didn't accept the event.")
        val day = SimpleDateFormat("EEE d MMM", Locale.UK)
        return "Added \"$title\" on ${day.format(start)} ${SleepTracker.clock(start)}-${SleepTracker.clock(end)} " +
            "to the $calendarName calendar."
    }

    private fun check(ctx: Context, permission: String) {
        if (!Sms.allowed(ctx, permission)) {
            throw IllegalStateException("Jarvis Link can't use the calendar: tap the gear, then \"Allow microphone & calendar\".")
        }
    }
}
