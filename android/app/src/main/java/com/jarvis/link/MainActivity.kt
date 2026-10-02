package com.jarvis.link

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.KeyguardManager
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.method.ScrollingMovementMethod
import android.view.Gravity
import android.view.WindowInsets
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView
import java.util.Calendar
import kotlin.concurrent.thread

/** The home screen: the blue orb, a greeting, and a mic button to talk to Jarvis. */
class MainActivity : Activity(), Conversation.Ui {

    private lateinit var orb: OrbView
    private lateinit var greeting: TextView
    private lateinit var hint: TextView
    private lateinit var reply: TextView
    private lateinit var conversation: Conversation
    private var wakePending = false // "Hey Jarvis" heard; start listening once the screen is fully open
    private val main = Handler(Looper.getMainLooper())
    private val keyguard by lazy { getSystemService(KeyguardManager::class.java) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        orb = OrbView(this)
        greeting = text("", 32f, Color.WHITE).apply {
            typeface = Typeface.create(Typeface.SERIF, Typeface.BOLD)
            gravity = Gravity.CENTER
        }
        hint = text("Ask for your morning brief", 15f, SetupActivity.MUTED).apply {
            gravity = Gravity.CENTER
            setPadding(0, dp(6), 0, 0)
            setOnClickListener { whenUnlocked { conversation.ask(MORNING_BRIEF, "Morning brief") } }
        }
        reply = text("", 15f, Color.parseColor("#C9D6F2")).apply {
            gravity = Gravity.CENTER
            maxLines = 6
            movementMethod = ScrollingMovementMethod()
            setPadding(dp(28), dp(14), dp(28), 0)
        }

        val page = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                intArrayOf(Color.parseColor("#07090F"), Color.parseColor("#0A1022")))
            addView(topBar())
            addView(orb, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
            addView(greeting)
            addView(hint)
            addView(reply)
            addView(micButton(), LinearLayout.LayoutParams(dp(76), dp(76)).apply {
                gravity = Gravity.CENTER_HORIZONTAL
                topMargin = dp(24)
                bottomMargin = dp(28)
            })
            setOnApplyWindowInsetsListener { view, insets -> // keep clear of the status and gesture bars
                val bars = insets.getInsets(WindowInsets.Type.systemBars())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
        }
        setContentView(page)
        conversation = Conversation(this, this)
        conversation.isLocked = { keyguard.isKeyguardLocked }

        if (PcLink.load(this) == null) startActivity(Intent(this, SetupActivity::class.java))
        handleWake(intent)
        handleBrief(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleWake(intent)
        handleBrief(intent)
    }

    /** From the "Good morning" notification. */
    private fun handleBrief(intent: Intent?) {
        if (intent?.getBooleanExtra(EXTRA_BRIEF, false) != true) return
        intent.removeExtra(EXTRA_BRIEF)
        main.postDelayed({ conversation.ask(MORNING_BRIEF, "Morning brief") }, 500)
    }

    /**
     * Opened by "Hey Jarvis". On a locked phone it shows over the lock screen and listens
     * straight away in locked mode: non-private things are answered; private ones ask
     * for your face or fingerprint first (see needUnlock).
     */
    private fun handleWake(intent: Intent?) {
        if (intent?.getBooleanExtra(EXTRA_WAKE, false) != true) return
        intent.removeExtra(EXTRA_WAKE)
        setShowWhenLocked(true)
        setTurnScreenOn(true)
        Conversation.active = true // keep the mic away from the "Hey Jarvis" listener meanwhile
        Conversation.activeSince = System.currentTimeMillis()
        wakePending = true
        startWhenReady()
    }

    /** Run [action] once the phone is unlocked (asks for face / fingerprint if needed). */
    private fun whenUnlocked(onCancel: () -> Unit = {}, action: () -> Unit) {
        if (!keyguard.isKeyguardLocked) return action()
        keyguard.requestDismissKeyguard(this, object : KeyguardManager.KeyguardDismissCallback() {
            override fun onDismissSucceeded() {
                setShowWhenLocked(false)
                action()
            }
            override fun onDismissCancelled() = onCancel()
            override fun onDismissError() = onCancel()
        })
    }

    // Not unlocked after all: end the conversation, so "Hey Jarvis" gets the mic back
    override fun needUnlock(retry: () -> Unit) = whenUnlocked(onCancel = { conversation.cancel() }, action = retry)

    /** Done talking on the lock screen: step back so the lock screen shows again. */
    override fun finished() {
        if (!keyguard.isKeyguardLocked) return
        main.postDelayed({
            if (keyguard.isKeyguardLocked && !conversation.asking) {
                setShowWhenLocked(false)
                moveTaskToBack(true)
            }
        }, 5000)
    }

    /** Android may still be bringing the screen up; the mic only works once it has focus. */
    private fun startWhenReady() {
        if (!wakePending || !hasWindowFocus()) return // onWindowFocusChanged calls this again
        wakePending = false
        main.postDelayed({
            if (!keyguard.isKeyguardLocked) setShowWhenLocked(false) // a normal, unlocked app
            conversation.startVoice()
        }, 400)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) startWhenReady()
    }

    override fun onResume() {
        super.onResume()
        visible = true
        WakeWordService.start(this) // Android only lets it start while the app is on screen
        JarvisListener.reconnect(this) // harmless if it's already connected
        if (intent?.getBooleanExtra(EXTRA_QUIET_START, false) == true) { // from the after-restart notification
            intent.removeExtra(EXTRA_QUIET_START)
            main.postDelayed({ moveTaskToBack(true) }, 600)
        }
        val hour = Calendar.getInstance().get(Calendar.HOUR_OF_DAY)
        val part = when (hour) { in 4..11 -> "Morning"; in 12..16 -> "Afternoon"; else -> "Evening" }
        val name = PcLink.prefs(this).getString("name", "")?.trim().orEmpty()
        greeting.text = if (name.isEmpty()) "Good ${part.lowercase()}." else "$part, $name."
        hint.text = if (hour in 4..11) "Ask for your morning brief" else "Tap the mic to talk to Jarvis"
    }

    override fun onPause() {
        super.onPause()
        visible = false
        if (!conversation.asking && !wakePending) conversation.cancel()
    }

    override fun onDestroy() {
        conversation.release()
        super.onDestroy()
    }

    // ------------------------------------------------------------ Conversation.Ui

    override fun mood(mood: OrbView.Mood) { orb.mood = mood }
    override fun voiceLevel(level: Float) { orb.voiceLevel = level }
    override fun show(text: String) {
        reply.text = text
        reply.scrollTo(0, 0)
    }

    override fun askApproval(question: String, answer: (Boolean) -> Unit): () -> Unit {
        val dialog = AlertDialog.Builder(this)
            .setTitle("Jarvis needs your OK")
            .setMessage("$question\n\nSay \"OK\" or \"no\", or tap:")
            .setPositiveButton("Allow") { _, _ -> answer(true) }
            .setNegativeButton("Deny") { _, _ -> answer(false) }
            .setCancelable(false)
            .show()
        return { dialog.dismiss() }
    }

    // ------------------------------------------------------------ layout pieces

    private fun topBar() = FrameLayout(this).apply {
        setPadding(dp(12), dp(8), dp(12), dp(8))
        addView(icon(R.drawable.ic_history, "History") { whenUnlocked { showHistory() } },
            FrameLayout.LayoutParams(dp(48), dp(48), Gravity.START or Gravity.CENTER_VERTICAL))
        addView(text("Jarvis", 24f, Color.WHITE).apply { typeface = Typeface.create(Typeface.SERIF, Typeface.BOLD) },
            FrameLayout.LayoutParams(FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
                Gravity.CENTER))
        addView(LinearLayout(context).apply {
            addView(icon(R.drawable.ic_brain, "Insights") { whenUnlocked { showInsights() } },
                LinearLayout.LayoutParams(dp(48), dp(48)))
            addView(icon(R.drawable.ic_settings, "Settings") {
                whenUnlocked { startActivity(Intent(this@MainActivity, SetupActivity::class.java)) }
            }, LinearLayout.LayoutParams(dp(48), dp(48)))
        }, FrameLayout.LayoutParams(FrameLayout.LayoutParams.WRAP_CONTENT, FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.END or Gravity.CENTER_VERTICAL))
    }

    private fun micButton() = ImageButton(this).apply {
        setImageResource(R.drawable.ic_mic)
        scaleType = android.widget.ImageView.ScaleType.CENTER_INSIDE
        setPadding(dp(22), dp(22), dp(22), dp(22))
        background = GradientDrawable().apply {
            shape = GradientDrawable.OVAL
            colors = intArrayOf(Color.parseColor("#4F8BFF"), Color.parseColor("#2D5BFF"))
        }
        elevation = dp(10).toFloat()
        outlineAmbientShadowColor = Color.parseColor("#3D7BFF")
        outlineSpotShadowColor = Color.parseColor("#3D7BFF")
        contentDescription = "Talk to Jarvis"
        setOnClickListener { listen() }
    }

    private fun icon(drawable: Int, label: String, onClick: () -> Unit) = ImageButton(this).apply {
        setImageResource(drawable)
        setColorFilter(Color.parseColor("#B8C2D6"))
        background = null
        contentDescription = label
        setOnClickListener { onClick() }
    }

    private fun text(value: String, size: Float, color: Int) = TextView(this).apply {
        text = value
        textSize = size
        setTextColor(color)
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    private fun listen() {
        if (!Sms.allowed(this, Manifest.permission.RECORD_AUDIO)) {
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1)
            return
        }
        conversation.listen()
    }

    // ------------------------------------------------------------ the top-bar screens

    private fun showHistory() {
        val link = PcLink.load(this) ?: return
        thread {
            val chat = try {
                val items = link.get("/api/state", 10_000).getJSONArray("chat")
                (0 until items.length()).joinToString("\n\n") {
                    val m = items.getJSONObject(it)
                    (if (m.getString("who") == "you") "You: " else "Jarvis: ") + m.getString("text")
                }.ifEmpty { "Nothing yet - tap the mic and ask Jarvis something." }
            } catch (e: Exception) {
                "Can't reach your PC: ${e.message}"
            }
            runOnUiThread { scrollingDialog("History", chat, null) }
        }
    }

    private fun showInsights() {
        thread {
            val sleep = try { SleepTracker.report(this, 7) } catch (e: Exception) { "Sleep: ${e.message}" }
            runOnUiThread {
                scrollingDialog("Your sleep", sleep, "Plan my day" to { conversation.ask(PLAN_MY_DAY, "Plan my day") })
            }
        }
    }

    private fun scrollingDialog(title: String, body: String, action: Pair<String, () -> Unit>?) {
        val view = text(body, 15f, Color.WHITE).apply {
            setPadding(dp(24), dp(12), dp(24), dp(12))
            setTextIsSelectable(true)
        }
        AlertDialog.Builder(this)
            .setTitle(title)
            .setView(android.widget.ScrollView(this).apply { addView(view) })
            .setPositiveButton("Close", null)
            .apply { if (action != null) setNeutralButton(action.first) { _, _ -> action.second() } }
            .show()
    }

    companion object {
        const val EXTRA_WAKE = "wake"
        const val EXTRA_BRIEF = "brief"
        const val EXTRA_QUIET_START = "quiet_start"
        @Volatile var visible = false

        const val MORNING_BRIEF = "Give me my morning brief: how I slept last night, what's on my " +
            "calendar today, any unread messages, and a short suggested plan for my day."
        const val PLAN_MY_DAY = "Plan the rest of my day. Check the time, how I've been sleeping and " +
            "my calendar, then suggest a realistic schedule. Ask before adding anything to my calendar."
    }
}
