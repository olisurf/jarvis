package com.jarvis.link

import android.Manifest
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.Geocoder
import android.location.Location
import android.location.LocationManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.CancellationSignal
import android.os.Environment
import android.os.StatFs
import android.provider.MediaStore
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** The phone's own information for Jarvis: battery, location, app usage, photos and files. */
object PhoneInfo {

    /** Apps Jarvis must never open (matches permissions.py on the PC). */
    private val BLOCKED = listOf("telegram")

    private const val HOUR = 3_600_000L
    private val STORAGE = Environment.getExternalStorageDirectory() // /storage/emulated/0

    // ------------------------------------------------------------ battery, storage, connection

    fun status(ctx: Context): String {
        val battery = ctx.getSystemService(BatteryManager::class.java)
        val level = battery.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        val charging = if (battery.isCharging) ", charging" else ""
        val stats = StatFs(Environment.getDataDirectory().path)
        val free = stats.availableBytes / 1e9
        val total = stats.totalBytes / 1e9
        val connectivity = ctx.getSystemService(ConnectivityManager::class.java)
        val network = connectivity.getNetworkCapabilities(connectivity.activeNetwork)
        val online = when {
            network == null -> "offline"
            network.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "on Wi-Fi"
            network.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "on mobile data"
            else -> "online"
        }
        val lines = mutableListOf(
            "Battery: $level%$charging",
            "Storage: ${"%.0f".format(free)} GB free of ${"%.0f".format(total)} GB",
            "Connection: $online",
        )
        if (SleepTracker.allowed(ctx)) {
            val minutes = usage(ctx, startOfDay(), System.currentTimeMillis()).values.sum() / 60_000
            lines += "Screen time today: ${minutes / 60} h ${minutes % 60} min"
        }
        return lines.joinToString("\n")
    }

    // ------------------------------------------------------------ location

    fun location(ctx: Context): String {
        if (!Sms.allowed(ctx, Manifest.permission.ACCESS_FINE_LOCATION)) {
            throw IllegalStateException("Jarvis Link isn't allowed to see the location: tap the gear, then \"Allow location\".")
        }
        val manager = ctx.getSystemService(LocationManager::class.java)
        if (!manager.isLocationEnabled) throw IllegalStateException("Location is switched off on the phone.")
        // Ask for a fresh fix (up to 20 s); fall back to the last one the phone knows
        var fix: Location? = null
        val done = CountDownLatch(1)
        val cancel = CancellationSignal()
        try {
            manager.getCurrentLocation(LocationManager.FUSED_PROVIDER, cancel, Executors.newSingleThreadExecutor()) {
                fix = it
                done.countDown()
            }
            if (!done.await(20, TimeUnit.SECONDS)) cancel.cancel()
        } catch (e: SecurityException) {
            throw IllegalStateException("Location needs \"Allow all the time\" so Jarvis can ask in the background.")
        }
        val place = fix ?: listOf(LocationManager.FUSED_PROVIDER, LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)
            .mapNotNull { runCatching { manager.getLastKnownLocation(it) }.getOrNull() }
            .maxByOrNull { it.time }
            ?: throw IllegalStateException("The phone couldn't get a location fix right now.")

        val address = runCatching {
            @Suppress("DEPRECATION")
            Geocoder(ctx, Locale.UK).getFromLocation(place.latitude, place.longitude, 1)
                ?.firstOrNull()?.getAddressLine(0)
        }.getOrNull()
        val age = (System.currentTimeMillis() - place.time) / 60_000
        return listOfNotNull(
            address?.let { "Near: $it" },
            "Coordinates: %.5f, %.5f (accurate to about %.0f m)".format(place.latitude, place.longitude, place.accuracy),
            if (age > 2) "This was $age minutes ago." else null,
            "Map: https://maps.google.com/?q=%.5f,%.5f".format(place.latitude, place.longitude),
        ).joinToString("\n")
    }

    // ------------------------------------------------------------ app usage

    fun appUsage(ctx: Context, days: Int): String {
        if (!SleepTracker.allowed(ctx)) {
            throw IllegalStateException("Usage access is off: tap the gear, then \"Allow sleep tracking\".")
        }
        val start = startOfDay() - (days - 1) * 24 * HOUR
        val apps = usage(ctx, start, System.currentTimeMillis())
            .filterKeys { pkg -> BLOCKED.none { pkg.contains(it) } }
            .filterValues { it >= 60_000 }
            .entries.sortedByDescending { it.value }
        if (apps.isEmpty()) return "No app use recorded for that period."
        val total = apps.sumOf { it.value } / 60_000
        val pm = ctx.packageManager
        val lines = apps.take(12).map { (pkg, time) ->
            val name = runCatching { pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)).toString() }.getOrDefault(pkg)
            val minutes = time / 60_000
            "$name: ${if (minutes >= 60) "${minutes / 60} h ${minutes % 60} min" else "$minutes min"}"
        }
        val period = if (days == 1) "today" else "in the last $days days"
        return "Screen time $period: ${total / 60} h ${total % 60} min\n" + lines.joinToString("\n")
    }

    /** Foreground time per app (package -> ms), not counting the home screen. */
    private fun usage(ctx: Context, from: Long, to: Long): Map<String, Long> {
        val launcher = ctx.packageManager.resolveActivity(
            Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME), PackageManager.MATCH_DEFAULT_ONLY,
        )?.activityInfo?.packageName
        // Add up exact open -> close times (Android's daily totals can spill over from yesterday)
        val totals = mutableMapOf<String, Long>()
        val openSince = mutableMapOf<String, Long>()
        val events = ctx.getSystemService(UsageStatsManager::class.java).queryEvents(from, to)
        val event = UsageEvents.Event()
        while (events.hasNextEvent()) {
            events.getNextEvent(event)
            when (event.eventType) {
                UsageEvents.Event.ACTIVITY_RESUMED -> openSince.putIfAbsent(event.packageName, event.timeStamp)
                UsageEvents.Event.ACTIVITY_PAUSED, UsageEvents.Event.ACTIVITY_STOPPED ->
                    openSince.remove(event.packageName)?.let { start ->
                        totals.merge(event.packageName, event.timeStamp - start, Long::plus)
                    }
                UsageEvents.Event.SCREEN_NON_INTERACTIVE -> { // screen off closes whatever was open
                    openSince.forEach { (pkg, start) -> totals.merge(pkg, event.timeStamp - start, Long::plus) }
                    openSince.clear()
                }
            }
        }
        openSince.forEach { (pkg, start) -> totals.merge(pkg, to - start, Long::plus) } // still open now
        return totals.filterKeys { it != launcher && it != "com.android.systemui" }
    }

    private fun startOfDay() = Calendar.getInstance().apply {
        set(Calendar.HOUR_OF_DAY, 0); set(Calendar.MINUTE, 0); set(Calendar.SECOND, 0); set(Calendar.MILLISECOND, 0)
    }.timeInMillis

    // ------------------------------------------------------------ opening apps

    /** Opens an app by the name shown on the phone ("Snapchat", "Camera"...). */
    fun openApp(ctx: Context, name: String): String {
        val wanted = name.trim().lowercase()
        val pm = ctx.packageManager
        val apps = pm.queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0)
            .map { it.loadLabel(pm).toString() to it.activityInfo.packageName }
            .filterNot { (label, pkg) -> BLOCKED.any { label.lowercase().contains(it) || pkg.contains(it) } }
        val match = apps.firstOrNull { it.first.lowercase() == wanted }
            ?: apps.filter { it.first.lowercase().contains(wanted) }.minByOrNull { it.first.length }
            ?: throw IllegalArgumentException("There's no app called \"$name\" on the phone.")
        val launch = pm.getLaunchIntentForPackage(match.second)
            ?: throw IllegalStateException("${match.first} can't be opened directly.")
        ctx.startActivity(launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return "Opened ${match.first} on the phone."
    }

    /** Opens a web link - YouTube links open (and play) in the YouTube app. */
    fun openUrl(ctx: Context, url: String): String {
        require(url.startsWith("https://")) { "Only https links can be opened." }
        ctx.startActivity(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return "Opened on the phone."
    }

    // ------------------------------------------------------------ photos and files

    fun photos(ctx: Context, count: Int): String {
        checkFiles()
        val lines = mutableListOf<String>()
        val day = SimpleDateFormat("EEE d MMM HH:mm", Locale.UK)
        ctx.contentResolver.query(
            MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
            arrayOf(MediaStore.Images.Media.RELATIVE_PATH, MediaStore.Images.Media.DISPLAY_NAME,
                MediaStore.Images.Media.DATE_ADDED, MediaStore.Images.Media.SIZE),
            null, null, "${MediaStore.Images.Media.DATE_ADDED} DESC",
        )?.use { rows ->
            while (rows.moveToNext() && lines.size < count) {
                val path = "${STORAGE.path}/${rows.getString(0)}${rows.getString(1)}"
                if (blocked(path)) continue
                lines += "${day.format(rows.getLong(2) * 1000)}  ${size(rows.getLong(3))}  $path"
            }
        }
        return lines.joinToString("\n").ifEmpty { "No photos found on the phone." }
    }

    fun findFiles(query: String): String {
        checkFiles()
        val wanted = query.trim().lowercase()
        if (wanted.length < 2) throw IllegalArgumentException("Give at least 2 letters of the file name.")
        // Everything except app-private folders (Android/) and hidden ones
        val found = STORAGE.walkTopDown()
            .onEnter { it == STORAGE || !(it.name.startsWith(".") || (it.parentFile == STORAGE && it.name == "Android")) }
            .take(300_000) // stop somewhere sensible on a very full phone
            .filter { it.isFile && it.name.lowercase().contains(wanted) && !blocked(it.path) }
            .take(30)
            .toList()
        if (found.isEmpty()) return "No files on the phone with \"$query\" in the name."
        val day = SimpleDateFormat("d MMM yyyy", Locale.UK)
        return found.sortedByDescending { it.lastModified() }
            .joinToString("\n") { "${day.format(it.lastModified())}  ${size(it.length())}  ${it.path}" }
    }

    /** Send a file to Jarvis on the PC. Returns false (with a reason) if it can't. */
    fun upload(link: PcLink, commandId: String, path: String): Pair<Boolean, String> {
        checkFiles()
        val file = File(path).canonicalFile
        if (!file.path.startsWith(STORAGE.path + "/")) return false to "Jarvis can only copy files from the phone's storage."
        if (!file.isFile || blocked(file.path)) return false to "There's no file at $path."
        if (file.length() > 200L * 1024 * 1024) return false to "That file is too big to copy (over 200 MB)."
        val conn = link.open("/api/phone/file?id=${enc(commandId)}&name=${enc(file.name)}")
        try {
            conn.requestMethod = "POST"
            conn.doOutput = true
            conn.readTimeout = 120_000
            conn.setFixedLengthStreamingMode(file.length())
            conn.setRequestProperty("Content-Type", "application/octet-stream")
            file.inputStream().use { input -> conn.outputStream.use { input.copyTo(it) } }
            if (conn.responseCode != 200) throw IOException("the PC wouldn't accept it (error ${conn.responseCode})")
        } finally {
            conn.disconnect()
        }
        return true to "" // the PC reports where it saved it
    }

    private fun blocked(path: String) = BLOCKED.any { path.lowercase().contains(it) }

    private fun checkFiles() {
        if (!Environment.isExternalStorageManager()) {
            throw IllegalStateException("Jarvis Link can't see the phone's files: tap the gear, then \"Allow files & photos\".")
        }
    }

    private fun size(bytes: Long) = when {
        bytes >= 1_000_000 -> "%.1f MB".format(bytes / 1e6)
        else -> "${bytes / 1000} KB"
    }

    private fun enc(text: String) = URLEncoder.encode(text, "UTF-8")
}
