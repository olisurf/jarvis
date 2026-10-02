package com.jarvis.link

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.view.View
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.random.Random

/**
 * Jarvis's face: a ball of blue dots that keeps turning, its spin axis drifting in
 * random directions. It breathes when idle, swells with your voice, spins up while
 * thinking and pulses while speaking.
 */
class OrbView(context: Context, dots: Int = 1100) : View(context) {

    enum class Mood { IDLE, LISTENING, THINKING, SPEAKING }

    var mood = Mood.IDLE
    var voiceLevel = 0f // 0..1 from the microphone, while listening

    private val count = dots
    private val points = FloatArray(count * 3) // on a unit sphere
    private var spin = floatArrayOf(1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f) // current orientation (3x3)
    private var axis = randomAxis()
    private var nextAxis = randomAxis()
    private var speed = 0.35f
    private var size = 1f
    private var lastFrame = 0L
    private var clock = 0f
    private val dot = Paint(Paint.ANTI_ALIAS_FLAG)
    private val glow = Paint(Paint.ANTI_ALIAS_FLAG)
    private val density = resources.displayMetrics.density
    private val dotScale = if (dots < 600) 0.6f else 1f // a small orb needs finer dots

    init {
        // Spread the dots evenly (a "Fibonacci sphere"), with a little jitter so it looks organic
        val golden = PI * (3 - sqrt(5.0))
        for (i in 0 until count) {
            val y = 1 - 2 * (i + 0.5) / count
            val r = sqrt(1 - y * y)
            val angle = golden * i + Random.nextDouble(-0.15, 0.15)
            val depth = 1 - Random.nextDouble(0.0, 0.06) // a few dots sit slightly inside
            points[i * 3] = (cos(angle) * r * depth).toFloat()
            points[i * 3 + 1] = (y * depth).toFloat()
            points[i * 3 + 2] = (sin(angle) * r * depth).toFloat()
        }
    }

    override fun onDraw(canvas: Canvas) {
        val now = System.nanoTime()
        val dt = if (lastFrame == 0L) 0.016f else min(0.05f, (now - lastFrame) / 1e9f)
        lastFrame = now
        clock += dt

        // Wander: ease the spin axis towards a random target, and pick new targets now and then
        for (k in 0..2) axis[k] += (nextAxis[k] - axis[k]) * dt * 0.6f
        normalise(axis)
        if (Random.nextFloat() < dt * 0.25f) nextAxis = randomAxis()

        val targetSpeed: Float
        val targetSize: Float
        when (mood) {
            Mood.IDLE -> { targetSpeed = 0.35f; targetSize = 1f + 0.025f * sin(clock * 1.4f) }
            Mood.LISTENING -> { targetSpeed = 0.6f; targetSize = 1.04f + voiceLevel * 0.16f }
            Mood.THINKING -> { targetSpeed = 2.2f; targetSize = 0.94f + 0.03f * sin(clock * 6f) }
            Mood.SPEAKING -> { targetSpeed = 0.8f; targetSize = 1.02f + 0.07f * abs(sin(clock * 7f)) }
        }
        speed += (targetSpeed - speed) * min(1f, dt * 3f)
        size += (targetSize - size) * min(1f, dt * 8f)
        spin = multiply(rotation(axis, speed * dt), spin)
        orthonormalise(spin)

        val cx = width / 2f
        val cy = height / 2f
        val radius = min(width, height) * 0.4f * size

        // Soft blue halo behind the ball
        glow.shader = RadialGradient(cx, cy, radius * 1.45f,
            intArrayOf(0x552F6BFF, 0x182F6BFF, 0x002F6BFF), floatArrayOf(0f, 0.6f, 1f), Shader.TileMode.CLAMP)
        canvas.drawCircle(cx, cy, radius * 1.45f, glow)

        val m = spin
        for (i in 0 until count) {
            val x0 = points[i * 3]; val y0 = points[i * 3 + 1]; val z0 = points[i * 3 + 2]
            val x = m[0] * x0 + m[1] * y0 + m[2] * z0
            val y = m[3] * x0 + m[4] * y0 + m[5] * z0
            val z = m[6] * x0 + m[7] * y0 + m[8] * z0
            val near = (z + 1) / 2 // 0 = back of the ball, 1 = front
            val perspective = 1 + 0.12f * z
            dot.color = blend(near)
            canvas.drawCircle(cx + x * radius * perspective, cy + y * radius * perspective,
                (0.7f + 1.6f * near) * density * dotScale, dot)
        }
        postInvalidateOnAnimation()
    }

    /** Deep blue and faint at the back, bright sky-blue at the front. */
    private fun blend(near: Float): Int {
        val alpha = (55 + 200 * near).toInt()
        val r = (30 + (120 - 30) * near).toInt()
        val g = (70 + (200 - 70) * near).toInt()
        val b = 255
        return (alpha shl 24) or (r shl 16) or (g shl 8) or b
    }

    // ------------------------------------------------------------ 3D helpers

    private fun randomAxis() = floatArrayOf(
        Random.nextFloat() * 2 - 1, Random.nextFloat() * 2 - 1, Random.nextFloat() * 2 - 1,
    ).also { normalise(it) }

    private fun normalise(v: FloatArray) {
        val length = sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).takeIf { it > 1e-4f } ?: return
        for (k in 0..2) v[k] /= length
    }

    /** Rotation by `angle` radians around the unit vector `a` (Rodrigues' formula). */
    private fun rotation(a: FloatArray, angle: Float): FloatArray {
        val c = cos(angle); val s = sin(angle); val t = 1 - c
        val (x, y, z) = Triple(a[0], a[1], a[2])
        return floatArrayOf(
            t * x * x + c, t * x * y - s * z, t * x * z + s * y,
            t * x * y + s * z, t * y * y + c, t * y * z - s * x,
            t * x * z - s * y, t * y * z + s * x, t * z * z + c,
        )
    }

    private fun multiply(a: FloatArray, b: FloatArray) = FloatArray(9) { i ->
        val row = i / 3; val col = i % 3
        a[row * 3] * b[col] + a[row * 3 + 1] * b[3 + col] + a[row * 3 + 2] * b[6 + col]
    }

    /** Stops rounding errors from slowly squashing the ball over thousands of frames. */
    private fun orthonormalise(m: FloatArray) {
        val r0 = floatArrayOf(m[0], m[1], m[2]).also { normalise(it) }
        val r1 = floatArrayOf(m[3], m[4], m[5])
        val d = r0[0] * r1[0] + r0[1] * r1[1] + r0[2] * r1[2]
        for (k in 0..2) r1[k] -= d * r0[k]
        normalise(r1)
        val r2 = floatArrayOf(
            r0[1] * r1[2] - r0[2] * r1[1], r0[2] * r1[0] - r0[0] * r1[2], r0[0] * r1[1] - r0[1] * r1[0],
        )
        r0.copyInto(m, 0); r1.copyInto(m, 3); r2.copyInto(m, 6)
    }
}
