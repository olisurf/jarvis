package com.jarvis.link

import android.content.Context
import android.os.BatteryManager
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale

/**
 * Simple requests answered instantly on the phone, without the PC or the AI: the time,
 * battery, torch, volume, music, alarms, timers, opening apps and "goodnight".
 * Patterns are strict on purpose - anything more complicated goes to Jarvis on the PC.
 */
object QuickCommands {

    /** The answer, or null if this isn't a quick command. */
    fun handle(ctx: Context, said: String, locked: Boolean = false): String? {
        val text = said.lowercase()
            .replace(Regex("[^a-z0-9:.%' ]"), " ")
            .replace(Regex("\\s+"), " ").trim()
            .removePrefix("hey ").removePrefix("jarvis ").removePrefix("please ")
            .removePrefix("can you ").removePrefix("could you ")
            .trimEnd('.', ' ')
        return try {
            match(ctx, text, locked)
        } catch (e: Exception) {
            e.message ?: "I couldn't do that on the phone."
        }
    }

    private fun match(ctx: Context, t: String, locked: Boolean): String? {
        Regex("^(what's|what is) (the )?time( is it)?( now)?$|^what time is it( now)?$|^time$").find(t)?.let {
            return "It's ${SimpleDateFormat("h:mm a", Locale.UK).format(System.currentTimeMillis())}."
        }
        Regex("^(what's|what is) (the )?(date|day)( today)?$|^what day is it( today)?$").find(t)?.let {
            return "It's ${SimpleDateFormat("EEEE d MMMM", Locale.UK).format(System.currentTimeMillis())}."
        }
        Regex("^(what's |what is |how's |how is )?(my |the )?(phone )?battery( level| like)?$|^how much battery( do i have)?( left)?$")
            .find(t)?.let {
                val battery = ctx.getSystemService(BatteryManager::class.java)
                val level = battery.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
                return "Battery is at $level%${if (battery.isCharging) " and charging" else ""}."
            }
        Regex("^(turn|switch) (on|off) (the )?(torch|flashlight)$|^(turn|switch) (the )?(torch|flashlight) (on|off)$|^(torch|flashlight) (on|off)$")
            .find(t)?.let { return PhoneControl.torch(ctx, !t.contains(" off")) }
        Regex("^(turn|switch) (on|off) (do not disturb|dnd)$|^(turn|switch) (do not disturb|dnd) (on|off)$|^(do not disturb|dnd) (on|off)$")
            .find(t)?.let { return PhoneControl.dnd(ctx, !t.contains(" off")) }
        Regex("^(turn (it|the volume) |volume )(up|down)$|^(louder|quieter)$|^mute( the phone)?$").find(t)?.let {
            return PhoneControl.volume(ctx, when {
                t.contains("up") || t == "louder" -> "up"
                t.startsWith("mute") -> "mute"
                else -> "down"
            })
        }
        Regex("^set (the )?volume to (\\d{1,3})( ?%| percent)?$").find(t)?.let {
            return PhoneControl.volume(ctx, it.groupValues[2])
        }
        Regex("^(play|pause|resume|stop) (the )?(music|song|track)$|^(pause|resume)$|^(next|skip)( the| this)?( song| track)?$|^previous( song| track)?$")
            .find(t)?.let {
                val word = t.split(" ").first()
                return PhoneControl.music(ctx, if (word == "skip") "next" else word)
            }
        Regex("^set (an |the |my )?alarm (for|at) (\\d{1,2})(?:[:. ](\\d{2}))? ?(am|pm|a\\.m|p\\.m)?$").find(t)?.let {
            var hour = it.groupValues[3].toInt()
            val minute = it.groupValues[4].ifEmpty { "0" }.toInt()
            val half = it.groupValues[5]
            if (half.startsWith("p") && hour < 12) hour += 12
            if (half.startsWith("a") && hour == 12) hour = 0
            return PhoneControl.alarm(ctx, "$hour:$minute")
        }
        Regex("^set (a |the )?timer (for )?(\\d+|a|an|one|two|three|four|five|ten|fifteen|twenty|thirty) (second|minute|hour)s?$")
            .find(t)?.let {
                val amount = NUMBERS[it.groupValues[3]] ?: it.groupValues[3].toDouble()
                val minutes = when (it.groupValues[4]) { "second" -> amount / 60; "hour" -> amount * 60; else -> amount }
                return PhoneControl.timer(ctx, minutes)
            }
        if (!locked) Regex("^(open|launch|start) (the )?([a-z0-9 ]{2,30}?)( app)?$").find(t)?.let {
            val app = it.groupValues[3]
            // Only real app names - "open my latest photo" is a job for the PC
            return runCatching { PhoneInfo.openApp(ctx, app) }.getOrNull()
        }
        if (Regex("^good ?night( jarvis)?$").matches(t)) return goodnight(ctx, locked)
        return null
    }

    /** "Goodnight": Do Not Disturb on, then the alarm and the first thing tomorrow. */
    private fun goodnight(ctx: Context, locked: Boolean): String {
        val parts = mutableListOf("Goodnight.")
        runCatching { PhoneControl.dnd(ctx, true) }.onSuccess { parts += it }
        parts += PhoneControl.nextAlarm(ctx)?.let { "Your alarm is set for $it." } ?: "You have no alarm set."
        val tomorrow = SimpleDateFormat("EEE d MMM", Locale.UK)
            .format(Calendar.getInstance().apply { add(Calendar.DAY_OF_YEAR, 1) }.time)
        if (locked) return parts.joinToString(" ") // the calendar is private
        val first = runCatching { PhoneCalendar.list(ctx, 2) }.getOrNull()
            ?.lines()?.firstOrNull { it.startsWith(tomorrow) }?.removePrefix(tomorrow)?.trim()
        parts += if (first != null) "First thing tomorrow: $first." else "Nothing on the calendar tomorrow."
        return parts.joinToString(" ")
    }

    private val NUMBERS = mapOf("a" to 1.0, "an" to 1.0, "one" to 1.0, "two" to 2.0, "three" to 3.0,
        "four" to 4.0, "five" to 5.0, "ten" to 10.0, "fifteen" to 15.0, "twenty" to 20.0, "thirty" to 30.0)
}
