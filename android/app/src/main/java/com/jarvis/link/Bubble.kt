package com.jarvis.link

import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.ImageButton
import android.widget.LinearLayout
import android.widget.TextView

/**
 * The small floating card that "Hey Jarvis" shows over whatever you're doing (a film,
 * a game...), so it can listen and answer without taking you out of it. Only the card
 * itself takes touches - the rest of the screen keeps working. Tap it to open the full app.
 */
class Bubble(private val ctx: Context, private val onShowing: (Boolean) -> Unit) : Conversation.Ui {

    private val windows = ctx.getSystemService(WindowManager::class.java)
    private val main = Handler(Looper.getMainLooper())
    private val conversation = Conversation(ctx, this)
    private val closeLater = Runnable { close() }
    private var card: View? = null
    private lateinit var orb: OrbView
    private lateinit var words: TextView
    private lateinit var buttons: LinearLayout

    /** Show the card and start listening (call on the main thread). */
    fun open() {
        main.removeCallbacks(closeLater)
        if (card == null) {
            card = build()
            windows.addView(card, layout())
            onShowing(true)
        }
        words.text = "Listening…"
        // Give the "Hey Jarvis" listener a moment to hand over the mic
        main.postDelayed({ conversation.startVoice() }, 150)
    }

    fun close() {
        main.removeCallbacks(closeLater)
        val showing = card ?: return
        card = null // first, so cancel() -> finished() below doesn't schedule another close
        runCatching { windows.removeView(showing) }
        onShowing(false)
        conversation.cancel()
    }

    fun release() {
        close()
        conversation.release() // after close(), so the card is already gone
    }

    // ------------------------------------------------------------ Conversation.Ui

    override fun mood(mood: OrbView.Mood) { if (card != null) orb.mood = mood }
    override fun voiceLevel(level: Float) { if (card != null) orb.voiceLevel = level }
    override fun show(text: String) { if (card != null) words.text = text }

    override fun askApproval(question: String, answer: (Boolean) -> Unit): () -> Unit {
        words.text = question
        buttons.visibility = View.VISIBLE
        val hide = { buttons.visibility = View.GONE }
        buttons.getChildAt(0).setOnClickListener { hide(); answer(true) }
        buttons.getChildAt(1).setOnClickListener { hide(); answer(false) }
        return hide
    }

    /** Leave the answer up for a few seconds, then tidy away. */
    override fun finished() {
        if (card == null) return
        main.removeCallbacks(closeLater)
        main.postDelayed(closeLater, 6000)
    }

    // ------------------------------------------------------------ the card itself

    private fun build(): View {
        orb = OrbView(ctx, dots = 320)
        words = TextView(ctx).apply {
            textSize = 15f
            setTextColor(Color.WHITE)
            maxLines = 5
            setPadding(dp(12), 0, dp(8), 0)
        }
        val close = ImageButton(ctx).apply {
            setImageResource(android.R.drawable.ic_menu_close_clear_cancel)
            setColorFilter(Color.parseColor("#8FA3B3"))
            background = null
            contentDescription = "Close"
            setOnClickListener { close() }
        }
        val top = LinearLayout(ctx).apply {
            gravity = Gravity.CENTER_VERTICAL
            addView(orb, LinearLayout.LayoutParams(dp(64), dp(64)))
            addView(words, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(close, LinearLayout.LayoutParams(dp(40), dp(40)))
        }
        buttons = LinearLayout(ctx).apply {
            visibility = View.GONE
            setPadding(0, dp(8), 0, 0)
            addView(choice("Allow", "#2D5BFF"), LinearLayout.LayoutParams(0, dp(44), 1f).apply { marginEnd = dp(8) })
            addView(choice("Deny", "#2A3142"), LinearLayout.LayoutParams(0, dp(44), 1f))
        }
        return LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(10), dp(10), dp(10))
            background = GradientDrawable().apply {
                cornerRadius = dp(22).toFloat()
                setColor(Color.parseColor("#F00A1022"))
                setStroke(dp(1), Color.parseColor("#332F6BFF"))
            }
            elevation = dp(12).toFloat()
            addView(top)
            addView(buttons)
            setOnClickListener { openFullApp() } // tap the card for the full screen
        }
    }

    private fun choice(label: String, color: String) = Button(ctx).apply {
        text = label
        isAllCaps = false
        setTextColor(Color.WHITE)
        typeface = Typeface.DEFAULT_BOLD
        background = GradientDrawable().apply {
            cornerRadius = dp(14).toFloat()
            setColor(Color.parseColor(color))
        }
    }

    private fun openFullApp() {
        close()
        ctx.startActivity(Intent(ctx, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    /** Near the top of the screen, full width with a margin; touches outside it pass through. */
    private fun layout() = WindowManager.LayoutParams(
        ctx.resources.displayMetrics.widthPixels - dp(24),
        WindowManager.LayoutParams.WRAP_CONTENT,
        WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
        WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL,
        PixelFormat.TRANSLUCENT,
    ).apply {
        gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
        y = dp(48)
    }

    private fun dp(value: Int) = (value * ctx.resources.displayMetrics.density).toInt()
}
