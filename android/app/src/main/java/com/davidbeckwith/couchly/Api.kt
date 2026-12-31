package com.davidbeckwith.couchly

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.LruCache
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.channels.trySendBlocking
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import kotlin.concurrent.thread

// server.py behind `tailscale serve`. Tailscale adds the header that says who is
// asking, and a native app sends no Origin, so the server's checks pass as they
// do for the web page.
private val BASE get() = Server.address

/** Where the Mac is: asked at first start, kept on the phone. "" until then. */
object Server {
    @Volatile var address = ""
        private set

    private fun prefs(context: Context) =
        context.applicationContext.getSharedPreferences("server", Context.MODE_PRIVATE)

    fun load(context: Context) { address = prefs(context).getString("address", "") ?: "" }

    fun save(context: Context, to: String) {
        address = to
        prefs(context).edit().putString("address", to).apply()
    }
}

/**
 * The typed address as https://host or https://host:port, or null when it can't be one. Only
 * https, so nothing travels in the clear; 10.0.2.2 is the Mac as the Android emulator sees it.
 */
fun macAddress(typed: String): String? {
    val t = typed.trim().trimEnd('/')
    val full = if ("://" in t) t else "https://$t"
    val ok = Regex("(?i)https://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:\\d{1,5})?|http://10\\.0\\.2\\.2(:\\d{1,5})?")
    return full.lowercase().takeIf { ok.matches(it) }
}

object Api {
    /** Runs a request to the Mac; a connection that fails comes out as a `Trouble`. */
    private inline fun <T> toMac(request: () -> T): T =
        try { request() } catch (e: IOException) { throw trouble(e, BASE) }

    private fun said(reply: String) = runCatching { JSONObject(reply).optString("error") }.getOrNull()

    private fun raw(path: String, body: JSONObject?): Pair<Int, String> = toMac {
        val c = URL(BASE + path).openConnection() as HttpURLConnection
        try {
            c.connectTimeout = 10_000
            c.readTimeout = 120_000  // a send can wait on `couchly close` at the desk
            if (body != null) {
                c.requestMethod = "POST"
                c.doOutput = true
                c.setRequestProperty("Content-Type", "application/json")
                c.outputStream.use { it.write(body.toString().toByteArray()) }
            }
            val code = c.responseCode
            val text = (if (code < 400) c.inputStream else c.errorStream)
                ?.bufferedReader()?.use { it.readText() } ?: ""
            code to text
        } finally {
            c.disconnect()
        }
    }

    /** POST (or GET with no body) a JSON object. The server's `error` becomes an IOException. */
    suspend fun obj(path: String, body: JSONObject? = null): JSONObject = withContext(Dispatchers.IO) {
        val (code, text) = raw(path, body)
        val j = try { JSONObject(text) } catch (e: JSONException) {
            throw if (code >= 400) trouble(code, null, BASE) else unreadable(BASE)
        }
        val err = j.optString("error")
        if (code >= 400 || err.isNotEmpty()) throw trouble(code, err, BASE)
        j
    }

    /** A reply read out loud by the Mac, as mp3 bytes. */
    suspend fun speech(text: String, voice: String): ByteArray = withContext(Dispatchers.IO) { toMac {
        val c = URL("$BASE/api/speak").openConnection() as HttpURLConnection
        try {
            c.connectTimeout = 10_000
            c.readTimeout = 180_000  // a long reply takes the Mac a while to voice
            c.requestMethod = "POST"
            c.doOutput = true
            c.setRequestProperty("Content-Type", "application/json")
            c.outputStream.use { it.write(JSONObject().put("text", text).put("voice", voice).toString().toByteArray()) }
            val code = c.responseCode
            if (code >= 400) {
                val err = c.errorStream?.bufferedReader()?.use { it.readText() } ?: ""
                throw if (code == 404) IOException("The Mac's server needs a restart for this")
                    else trouble(code, said(err), BASE)
            }
            c.inputStream.use { it.readBytes() }
        } finally {
            c.disconnect()
        }
    } }

    /** The voices the Mac can read with, which one it uses by default, and each one's
     *  price in US cents per 1,000 characters (missing if the Mac does not say). */
    suspend fun voices(): Triple<List<String>, String, Map<String, Double>> {
        val j = obj("/api/voices")
        val a = j.getJSONArray("voices")
        val names = List(a.length()) { a.getString(it) }
        val p = j.optJSONObject("cents_per_1k")
        val prices = names.filter { p?.has(it) == true }.associateWith { p!!.getDouble(it) }
        return Triple(names, j.optString("default"), prices)
    }

    suspend fun projects() = list("/api/projects")

    /** What was worked on lately, newest first: see recent.py on the Mac. */
    suspend fun recent() = list("/api/recent")

    private suspend fun list(path: String): JSONArray = withContext(Dispatchers.IO) {
        val (code, text) = raw(path, null)
        if (code >= 400) throw trouble(code, said(text), BASE)
        try { JSONArray(text) } catch (e: JSONException) { throw unreadable(BASE) }
    }

    /**
     * One project's server-sent events from `after` on. Each item is (id, event);
     * partials have no id. Ends when the server closes the stream; fails with an
     * IOException when the connection drops. Cancelling closes the socket at once.
     */
    fun events(folder: String, epoch: String, after: Long, agent: String): Flow<Pair<Long?, JSONObject>> = callbackFlow {
        val q = "folder=${enc(folder)}&after=$after&epoch=${enc(epoch)}&agent=${enc(agent)}"
        val c = URL("$BASE/api/events?$q").openConnection() as HttpURLConnection
        c.connectTimeout = 10_000
        c.readTimeout = 40_000  // the server pings every 15 seconds
        c.setRequestProperty("Accept", "text/event-stream")
        thread(name = "events", isDaemon = true) {
            try {
                if (c.responseCode != 200) throw trouble(c.responseCode, null, BASE)
                val sse = Sse()
                c.inputStream.bufferedReader().use { r ->
                    while (true) {
                        val line = r.readLine() ?: break
                        val (id, data) = sse.feed(line) ?: continue
                        trySendBlocking(id to JSONObject(data))
                    }
                }
                close()
            } catch (e: Exception) {
                close(if (e is IOException) trouble(e, BASE) else IOException(e.message ?: e.toString(), e))
            }
        }
        awaitClose { c.disconnect() }
    }

    /** A text file on the Mac that a link in a reply points at. */
    suspend fun file(target: String, folder: String?): String = withContext(Dispatchers.IO) {
        val (code, text) = raw(fileUrl(target, folder).removePrefix(BASE), null)
        if (code == 404 && said(text) == "not found") throw IOException("The Couchly server on your Mac needs a restart before it can show files.")
        if (code >= 400) throw trouble(code, said(text), BASE)
        text
    }

    fun fileUrl(target: String, folder: String?) =
        "$BASE/api/file?path=${enc(target)}" + (folder?.let { "&dir=${enc(it)}" } ?: "")

    /** Where ![..](src) lives: an https URL as is, a file on the Mac through /api/image. */
    fun imageUrl(src: String, folder: String?): String =
        if (src.startsWith("https://") || src.startsWith("http://")) src
        else "$BASE/api/image?path=${enc(src.removePrefix("file://"))}" + (folder?.let { "&dir=${enc(it)}" } ?: "")

    private val pictures = LruCache<String, Bitmap>(24)

    /** Fetch and decode a picture, at most about 1600 px wide. */
    suspend fun picture(url: String): Bitmap = pictures.get(url) ?: withContext(Dispatchers.IO) {
        val bytes = pictureBytes(url)
        val o = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, o)
        var k = 1
        while (o.outWidth / (k * 2) >= 1600) k *= 2
        val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size, BitmapFactory.Options().apply { inSampleSize = k })
            ?: throw IOException("not a picture")
        pictures.put(url, bmp)
        bmp
    }

    /** The picture file exactly as the server sends it, full size (for Download and Share). */
    fun pictureBytes(url: String): ByteArray {
        val c = URL(url).openConnection() as HttpURLConnection
        try {
            c.connectTimeout = 10_000
            c.readTimeout = 30_000
            if (c.responseCode >= 400) throw IOException(
                runCatching { JSONObject(c.errorStream.bufferedReader().readText()).optString("error") }.getOrNull()
                    ?.ifEmpty { null } ?: "HTTP ${c.responseCode}")
            return c.inputStream.use { it.readBytes() }
        } finally {
            c.disconnect()
        }
    }

    private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")
}

/** Turns event-stream lines into (id, data) pairs, one per blank-line-ended event. */
class Sse {
    private val data = StringBuilder()
    private var id: Long? = null
    private var any = false

    fun feed(line: String): Pair<Long?, String>? {
        if (line.isEmpty()) {
            val out = if (any) id to data.toString() else null
            data.clear(); id = null; any = false
            return out
        }
        if (line.startsWith(":")) return null  // a ping
        val name = line.substringBefore(':')
        val value = line.substringAfter(':', "").removePrefix(" ")
        when (name) {
            "data" -> { if (any) data.append('\n'); data.append(value); any = true }
            "id" -> id = value.toLongOrNull()
        }
        return null
    }
}
