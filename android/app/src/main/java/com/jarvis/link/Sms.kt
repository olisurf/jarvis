package com.jarvis.link

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.provider.ContactsContract.CommonDataKinds.Phone
import android.telephony.SmsManager

/** Sends ordinary SMS texts, to a number or to a contact found by name. */
object Sms {

    /** Returns a short "Sent to ..." note, or throws with a message Jarvis can read out. */
    fun send(ctx: Context, to: String, text: String): String {
        if (!allowed(ctx, Manifest.permission.SEND_SMS)) {
            throw IllegalStateException(
                "Jarvis Link isn't allowed to send texts. Open the app and tap \"Allow texts & contacts\".")
        }
        val (name, number) = findNumber(ctx, to.trim())
        val sms = ctx.getSystemService(SmsManager::class.java)
        sms.sendMultipartTextMessage(number, null, sms.divideMessage(text), null, null)
        return if (name == number) "Sent to $number." else "Sent to $name ($number)."
    }

    private fun findNumber(ctx: Context, to: String): Pair<String, String> {
        // Already a phone number?
        if (to.none { it.isLetter() } && to.count { it.isDigit() } >= 3) {
            val number = to.filter { it.isDigit() || it == '+' }
            return number to number
        }
        if (!allowed(ctx, Manifest.permission.READ_CONTACTS)) {
            throw IllegalStateException(
                "Jarvis Link can't look up contacts. Allow contacts in the app, or give a phone number.")
        }
        val found = linkedMapOf<String, String>() // contact name -> their first number
        ctx.contentResolver.query(
            Phone.CONTENT_URI, arrayOf(Phone.DISPLAY_NAME, Phone.NUMBER),
            "${Phone.DISPLAY_NAME} LIKE ?", arrayOf("%$to%"), Phone.DISPLAY_NAME,
        )?.use { rows ->
            while (rows.moveToNext()) {
                val name = rows.getString(0) ?: continue
                val number = rows.getString(1) ?: continue
                found.putIfAbsent(name, number)
            }
        }
        val exact = found.entries.firstOrNull { it.key.equals(to, ignoreCase = true) }
        return when {
            exact != null -> exact.key to exact.value
            found.size == 1 -> found.entries.first().toPair()
            found.isEmpty() -> throw IllegalArgumentException("There's no contact called \"$to\" on the phone.")
            else -> throw IllegalArgumentException(
                "Several contacts match \"$to\": ${found.keys.take(5).joinToString()}. Which one?")
        }
    }

    fun allowed(ctx: Context, permission: String) =
        ctx.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED
}
