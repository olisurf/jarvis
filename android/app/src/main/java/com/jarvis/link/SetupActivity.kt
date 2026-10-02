package com.jarvis.link

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.NotificationManager
import android.content.ComponentName
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.view.WindowInsets
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** Settings (the gear): link to the PC, your name, and the permissions Jarvis needs. */
class SetupActivity : Activity() {

    private lateinit var status: TextView
    private lateinit var nameBox: EditText
    private lateinit var notificationsButton: Button
    private lateinit var smsButton: Button
    private lateinit var micButton: Button
    private lateinit var sleepButton: Button
    private lateinit var batteryButton: Button
    private lateinit var popUpButton: Button
    private lateinit var locationButton: Button
    private lateinit var filesButton: Button
    private lateinit var dndButton: Button
    private lateinit var trainButton: Button
    private lateinit var wakeButton: Button
    private val ticker = Handler(Looper.getMainLooper())

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val page = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(20), dp(20), dp(20))
        }
        page.addView(text("Settings", 26f, Color.WHITE).apply { typeface = Typeface.create(Typeface.SERIF, Typeface.BOLD) })
        status = text("", 15f, MUTED).apply { setPadding(0, dp(12), 0, dp(12)) }
        page.addView(status)

        page.addView(text("What should Jarvis call you?", 14f, MUTED))
        nameBox = EditText(this).apply {
            setText(PcLink.prefs(this@SetupActivity).getString("name", ""))
            hint = "Your name"
            setTextColor(Color.WHITE)
            setHintTextColor(MUTED)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_WORDS
        }
        page.addView(nameBox)

        notificationsButton = button { startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) }
        smsButton = button {
            requestPermissions(arrayOf(Manifest.permission.SEND_SMS, Manifest.permission.READ_CONTACTS), 1)
        }
        micButton = button {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO,
                Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR), 2)
        }
        sleepButton = button { startActivity(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS)) }
        batteryButton = button {
            startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
        }
        popUpButton = button {
            startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName")))
        }
        wakeButton = button {
            val on = !WakeWordService.enabled(this)
            PcLink.prefs(this).edit().putBoolean(WakeWordService.PREF, on).apply()
            if (on) WakeWordService.start(this) else WakeWordService.stop(this)
            refresh()
        }
        locationButton = button {
            // Android asks in two steps: first "while using the app", then "all the time" in Settings
            if (!Sms.allowed(this, Manifest.permission.ACCESS_FINE_LOCATION)) {
                requestPermissions(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION,
                    Manifest.permission.ACCESS_COARSE_LOCATION), 3)
            } else {
                startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
            }
        }
        filesButton = button {
            startActivity(Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION, Uri.parse("package:$packageName")))
        }
        dndButton = button { startActivity(Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS)) }
        trainButton = button { VoiceTraining(this) { refresh() }.start() }
        listOf(notificationsButton, smsButton, micButton, sleepButton, batteryButton, popUpButton,
            locationButton, filesButton, dndButton, wakeButton, trainButton)
            .forEach { page.addView(it) }

        page.addView(text(
            "If Android says \"Restricted setting\" when you allow something: tap the button below, " +
                "then the ⋮ menu → \"Allow restricted settings\", and try again.",
            13f, MUTED).apply { setPadding(0, dp(20), 0, dp(8)) })
        page.addView(button {
            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
        }.apply { text = "Open App info" })

        val scroll = ScrollView(this).apply {
            setBackgroundColor(BACKGROUND)
            addView(page)
            setOnApplyWindowInsetsListener { view, insets -> // keep clear of the status and gesture bars
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
        }
        setContentView(scroll)
        handleSetupLink(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleSetupLink(intent)
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    override fun onPause() {
        super.onPause()
        ticker.removeCallbacksAndMessages(null)
        PcLink.prefs(this).edit().putString("name", nameBox.text.toString().trim()).apply()
    }

    /** jarvislink://setup?url=http://100.x.x.x:8765&key=... from the "Connect it" link. */
    private fun handleSetupLink(intent: Intent?) {
        val link = intent?.data ?: return
        if (link.scheme != "jarvislink") return
        setIntent(Intent()) // don't ask again on rotation
        val url = link.getQueryParameter("url") ?: ""
        val key = link.getQueryParameter("key") ?: ""
        if (!PcLink.isTailscale(url) || key.isEmpty()) {
            AlertDialog.Builder(this).setTitle("Not connected")
                .setMessage("That link isn't from Jarvis on your Tailscale network, so it was ignored.")
                .setPositiveButton("OK", null).show()
            return
        }
        AlertDialog.Builder(this)
            .setTitle("Connect to Jarvis?")
            .setMessage("Your message notifications will be shared with Jarvis on $url, " +
                "and it will be able to send replies (each one needs your OK).")
            .setPositiveButton("Connect") { _, _ ->
                PcLink.prefs(this).edit().putString("url", url).putString("key", key).apply()
                refresh()
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun refresh() {
        val notifications = getSystemService(NotificationManager::class.java)
            .isNotificationListenerAccessGranted(ComponentName(this, JarvisListener::class.java))
        val sms = Sms.allowed(this, Manifest.permission.SEND_SMS) && Sms.allowed(this, Manifest.permission.READ_CONTACTS)
        val mic = Sms.allowed(this, Manifest.permission.RECORD_AUDIO) &&
            Sms.allowed(this, Manifest.permission.READ_CALENDAR) && Sms.allowed(this, Manifest.permission.WRITE_CALENDAR)
        val battery = getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)
        val url = PcLink.prefs(this).getString("url", null)

        status.text = when {
            url == null -> "Not linked to your PC yet. On this phone, open the Jarvis page and tap \"Connect it\"."
            !notifications -> "Linked to $url. Now allow notification access (step 1)."
            else -> "${JarvisListener.status}\nPC: $url"
        }
        notificationsButton.text = if (notifications) "✓ Notification access allowed" else "1. Allow notification access"
        smsButton.text = if (sms) "✓ Texts & contacts allowed" else "2. Allow texts & contacts"
        micButton.text = if (mic) "✓ Microphone & calendar allowed" else "3. Allow microphone & calendar"
        sleepButton.text = if (SleepTracker.allowed(this)) "✓ Sleep tracking on" else "4. Allow sleep tracking (Usage access)"
        batteryButton.text = if (battery) "✓ Runs in the background" else "5. Keep running in the background"
        popUpButton.text = if (Settings.canDrawOverlays(this)) "✓ Can pop up when you say \"Hey Jarvis\""
            else "6. Allow pop-up (Appear on top)"
        locationButton.text = when {
            Sms.allowed(this, Manifest.permission.ACCESS_BACKGROUND_LOCATION) -> "✓ Location allowed"
            Sms.allowed(this, Manifest.permission.ACCESS_FINE_LOCATION) ->
                "7. Location: tap, then Permissions → Location → \"Allow all the time\""
            else -> "7. Allow location"
        }
        filesButton.text = if (android.os.Environment.isExternalStorageManager()) "✓ Files & photos allowed"
            else "8. Allow files & photos"
        dndButton.text = if (getSystemService(NotificationManager::class.java).isNotificationPolicyAccessGranted)
            "✓ Can switch Do Not Disturb" else "9. Allow Do Not Disturb control"
        val trained = PcLink.prefs(this).contains(WakeWordService.PREF_THRESHOLD)
        trainButton.text = if (trained) "✓ \"Hey Jarvis\" trained to your voice (tap to redo)"
            else "Train \"Hey Jarvis\" to your voice"
        wakeButton.text = if (WakeWordService.enabled(this)) "\"Hey Jarvis\" on this phone: ON (tap to turn off)"
            else "\"Hey Jarvis\" on this phone: OFF (tap to turn on)"
        ticker.removeCallbacksAndMessages(null)
        ticker.postDelayed({ refresh() }, 2000)
    }

    // ------------------------------------------------------------ small view helpers

    private fun text(value: String, size: Float, color: Int) = TextView(this).apply {
        text = value
        textSize = size
        setTextColor(color)
    }

    private fun button(onClick: () -> Unit) = Button(this).apply {
        isAllCaps = false
        setOnClickListener { onClick() }
        layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(8) }
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    companion object {
        val MUTED = Color.parseColor("#8FA3B3")
        val BACKGROUND = Color.parseColor("#07090F")
    }
}
