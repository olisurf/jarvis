package com.jarvis.link

import android.app.Notification
import android.app.PendingIntent
import android.app.Person
import android.app.RemoteInput
import android.content.Intent
import android.os.Bundle
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import kotlin.concurrent.thread

/**
 * Once allowed in Settings, Android shows this service every notification. It forwards
 * the ones from messaging apps to Jarvis, and sends the replies Jarvis asks for by
 * pressing that notification's own "Reply" button - the same as replying from the
 * notification shade, so it works in any app that offers it.
 */
class JarvisListener : NotificationListenerService() {

    private val replyButtons = ConcurrentHashMap<String, Notification.Action>() // conversation -> its Reply button
    private val uploads = Executors.newSingleThreadExecutor() // one at a time, in order
    @Volatile private var generation = 0 // bumped on every (re)connect, so old loops stop

    /** The first unlock of the morning brings a "good morning" with the brief. */
    private val unlocked = object : android.content.BroadcastReceiver() {
        override fun onReceive(ctx: android.content.Context, intent: Intent) {
            runCatching { Nudges.goodMorning(ctx) }
        }
    }

    override fun onListenerConnected() {
        runCatching {
            registerReceiver(unlocked, android.content.IntentFilter(Intent.ACTION_USER_PRESENT), RECEIVER_EXPORTED)
        }
        val mine = ++generation
        thread(name = "jarvis-poll") { waitForCommands(mine) }
    }

    override fun onListenerDisconnected() {
        runCatching { unregisterReceiver(unlocked) }
        generation++
        status = "Stopped - Android turned notification access off"
    }

    override fun onNotificationPosted(sbn: StatusBarNotification) {
        readCall(sbn)?.let { call ->
            uploads.execute { runCatching { PcLink.load(this)?.post("/api/phone/call", call) } }
            return
        }
        val message = readMessage(sbn) ?: return
        uploads.execute {
            try {
                PcLink.load(this)?.post("/api/phone/messages", message)
            } catch (e: Exception) {
                // Jarvis is offline: it gets everything still showing when it's back (see resendShowing)
            }
        }
    }

    // ------------------------------------------------------------ calls

    private val callsSent = ConcurrentHashMap<String, Long>() // so a ringing call is reported once

    /** An incoming or missed call, as {caller, state} for the PC - or null. */
    private fun readCall(sbn: StatusBarNotification): JSONObject? {
        if (sbn.packageName.contains("telegram")) return null // Telegram is off-limits to Jarvis
        val n = sbn.notification
        val extras = n.extras
        val state = when {
            n.category == Notification.CATEGORY_MISSED_CALL -> "missed"
            n.category == Notification.CATEGORY_CALL &&
                (extras.getInt(Notification.EXTRA_CALL_TYPE) == Notification.CallStyle.CALL_TYPE_INCOMING ||
                    (n.fullScreenIntent != null && extras.getInt(Notification.EXTRA_CALL_TYPE) == 0)) -> "ringing"
            else -> return null
        }
        @Suppress("DEPRECATION")
        val person = extras.getParcelable<Person>(Notification.EXTRA_CALL_PERSON)?.name
        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString()
        val text = extras.getCharSequence(Notification.EXTRA_TEXT)?.toString()
        // Missed-call notifications are often titled "Missed call", with the caller as the text
        val caller = (person ?: if (title.isNullOrBlank() || title.contains("missed", true)) text else title)
            ?.toString()?.ifBlank { null } ?: "Unknown number"
        val tag = "${sbn.key}|$state|$caller"
        val now = System.currentTimeMillis()
        if ((callsSent[tag] ?: 0) > now - 60_000) return null
        callsSent[tag] = now
        return JSONObject().put("caller", caller).put("state", state)
    }

    // ------------------------------------------------------------ reading messages

    private fun readMessage(sbn: StatusBarNotification): JSONObject? {
        val app = MESSAGING_APPS[sbn.packageName] ?: return null
        val n = sbn.notification
        // Skip "5 messages from 3 chats" roll-ups and "checking for messages" status icons
        if (n.flags and (Notification.FLAG_GROUP_SUMMARY or Notification.FLAG_ONGOING_EVENT) != 0) return null
        val extras = n.extras
        val title = (extras.getCharSequence(Notification.EXTRA_CONVERSATION_TITLE)
            ?: extras.getCharSequence(Notification.EXTRA_TITLE))?.toString() ?: return null

        val messages = JSONArray()
        // Chat apps attach the recent conversation ("messaging style"); use it when it's there
        @Suppress("DEPRECATION")
        extras.getParcelableArray(Notification.EXTRA_MESSAGES)?.forEach { item ->
            val m = item as? Bundle ?: return@forEach
            @Suppress("DEPRECATION")
            val sender = (m.getParcelable<Person>("sender_person")?.name ?: m.getCharSequence("sender"))
                ?.toString() ?: "me" // no sender = a message the user sent
            messages.put(JSONObject()
                .put("sender", sender)
                .put("text", m.getCharSequence("text")?.toString() ?: "")
                .put("time", m.getLong("time")))
        }
        if (messages.length() == 0) { // simpler notifications, e.g. email: sender + subject/preview
            val text = extras.getCharSequence(Notification.EXTRA_BIG_TEXT)
                ?: extras.getCharSequence(Notification.EXTRA_TEXT) ?: return null
            messages.put(JSONObject()
                .put("sender", extras.getCharSequence(Notification.EXTRA_TITLE)?.toString() ?: title)
                .put("text", text.toString())
                .put("time", n.`when`.takeIf { it > 0 } ?: sbn.postTime))
        }

        // The same chat must get the same id every time, so replies find the right button
        val chatKey = n.shortcutId ?: sbn.tag ?: title
        val conv = "%s-%06x".format(app.lowercase().filter { it.isLetter() }.take(5),
            (sbn.packageName + chatKey).hashCode() and 0xffffff)
        val reply = n.actions?.firstOrNull { action ->
            action.remoteInputs?.any { it.allowFreeFormInput } == true
        }
        if (reply != null) replyButtons[conv] = reply

        return JSONObject()
            .put("conv", conv)
            .put("app", app)
            .put("title", title)
            .put("group", extras.getBoolean(Notification.EXTRA_IS_GROUP_CONVERSATION))
            .put("can_reply", reply != null || replyButtons.containsKey(conv))
            .put("messages", messages)
    }

    /** After being offline, send Jarvis every message notification still showing. */
    private fun resendShowing() {
        val showing = try { activeNotifications } catch (e: Exception) { null } ?: return
        showing.forEach { onNotificationPosted(it) }
    }

    // ------------------------------------------------------------ doing what Jarvis asks

    /** Keep asking Jarvis for replies to send. Each request waits on the PC until there is one. */
    private fun waitForCommands(mine: Int) {
        var online = false
        while (mine == generation) {
            val link = PcLink.load(this)
            if (link == null) {
                status = "Not linked to a PC yet"
                if (!pause(5)) return
                continue
            }
            try {
                val answer = link.get("/api/phone/poll", 40_000)
                if (!online) {
                    online = true
                    status = "Connected to Jarvis"
                    resendShowing()
                    // Keep the backup brain's settings and memory up to date
                    runCatching { GeminiDirect.remember(this, link.get("/api/phone/config", 10_000)) }
                }
                Nudges.check(this)
                val commands = answer.optJSONArray("commands") ?: JSONArray()
                for (i in 0 until commands.length()) carryOut(link, commands.getJSONObject(i))
            } catch (e: Exception) {
                online = false
                status = "Can't reach Jarvis (${e.message ?: "no connection"}). Is Tailscale on and Jarvis running?"
                if (!pause(15)) return
            }
        }
    }

    private fun carryOut(link: PcLink, command: JSONObject) {
        val (ok, note) = try {
            when (command.optString("type")) {
                "reply" -> reply(command.getString("conv"), command.getString("text"))
                "sms" -> true to Sms.send(this, command.getString("to"), command.getString("text"))
                "sleep" -> true to SleepTracker.report(this, command.optInt("days", 7))
                "calendar" -> true to PhoneCalendar.list(this, command.optInt("days", 1))
                "calendar_add" -> true to PhoneCalendar.add(this, command.getString("title"),
                    command.getLong("start"), command.getLong("end"), command.optString("notes"))
                "status" -> true to PhoneInfo.status(this)
                "control" -> true to PhoneControl.run(this, command.getString("action"), command.optString("value"))
                "reminder" -> true to Nudges.addReminder(this, command.getString("text"), command.getLong("at"))
                "open_app" -> true to PhoneInfo.openApp(this, command.getString("name"))
                "open_url" -> true to PhoneInfo.openUrl(this, command.getString("url"))
                "location" -> true to PhoneInfo.location(this)
                "app_usage" -> true to PhoneInfo.appUsage(this, command.optInt("days", 1))
                "photos" -> true to PhoneInfo.photos(this, command.optInt("count", 10))
                "find_files" -> true to PhoneInfo.findFiles(command.getString("query"))
                "fetch_file" -> PhoneInfo.upload(link, command.optString("id"), command.getString("path"))
                else -> false to "This version of Jarvis Link can't do that yet - update the app."
            }
        } catch (e: Exception) {
            false to (e.message ?: e.toString())
        }
        if (ok && command.optString("type") == "fetch_file") return // the PC already knows where it saved it
        val result = JSONObject().put("id", command.optString("id")).put("ok", ok).put("message", note)
        uploads.execute { runCatching { link.post("/api/phone/result", result) } }
    }

    private fun reply(conv: String, text: String): Pair<Boolean, String> {
        val button = replyButtons[conv]
            ?: return false to "There's no Reply button for that chat any more (the app was restarted). " +
                "It comes back with their next message."
        val answers = Bundle()
        button.remoteInputs.forEach { answers.putCharSequence(it.resultKey, text) }
        val intent = Intent()
        RemoteInput.addResultsToIntent(button.remoteInputs, intent, answers)
        return try {
            button.actionIntent.send(this, 0, intent)
            true to "Sent."
        } catch (e: PendingIntent.CanceledException) {
            replyButtons.remove(conv)
            false to "That notification's Reply button has expired. It comes back with their next message."
        }
    }

    private fun pause(seconds: Int): Boolean = try {
        Thread.sleep(seconds * 1000L)
        true
    } catch (e: InterruptedException) {
        false
    }

    companion object {
        @Volatile var status = "Starting..."

        /**
         * Ask Android to (re)connect this listener. Samsung sometimes leaves it bound but
         * never connected after an app update - then nothing reaches the PC until it's restarted.
         */
        fun reconnect(ctx: android.content.Context) {
            runCatching { requestRebind(android.content.ComponentName(ctx, JarvisListener::class.java)) }
        }

        /** Apps whose notifications are passed on to Jarvis (package name -> name Jarvis uses). */
        val MESSAGING_APPS = mapOf(
            "com.whatsapp" to "WhatsApp",
            "com.whatsapp.w4b" to "WhatsApp Business",
            "com.snapchat.android" to "Snapchat",
            "com.instagram.android" to "Instagram",
            "com.facebook.orca" to "Messenger",
            "org.thoughtcrime.securesms" to "Signal",
            "com.discord" to "Discord",
            "com.google.android.apps.messaging" to "Messages",
            "com.samsung.android.messaging" to "Samsung Messages",
            "com.google.android.gm" to "Gmail",
            "com.microsoft.office.outlook" to "Outlook",
            "com.samsung.android.email.provider" to "Samsung Email",
        )
    }
}
