package com.davidbeckwith.couchly

import android.content.Context
import android.media.MediaPlayer
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Reads one reply out loud at a time. The Mac turns the reply's Markdown into speech
 * (`/api/speak` -> `couchly tts`, OpenAI's voice) and sends back an mp3, which plays here.
 * Tapping the reply that is playing (or loading) stops it; tapping another switches to it.
 */
object Speaker {
    /** The reply (its raw Markdown) being fetched, played, or that failed; or null. */
    var current by mutableStateOf<String?>(null); private set
    var loading by mutableStateOf(false); private set
    /** Why `current` could not be read out. Shown under that reply until the next tap. */
    var error by mutableStateOf<String?>(null); private set

    /** Voice names from the Mac (`/api/voices`); empty until loaded, or if that failed. */
    var voices by mutableStateOf<List<String>>(emptyList()); private set
    /** The chosen voice, kept across launches. Empty means the Mac's default. */
    var voice by mutableStateOf(""); private set
    /** Voice name -> US cents per 1,000 characters read. */
    var prices by mutableStateOf<Map<String, Double>>(emptyMap()); private set

    private var player: MediaPlayer? = null
    private var asked = false  // load() has started
    private var job: Job? = null

    // Its own scope: a reply scrolled off screen must not cancel its reading.
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    private fun prefs(context: Context) =
        context.applicationContext.getSharedPreferences("speaker", Context.MODE_PRIVATE)

    /** Load the saved voice and the Mac's list of voices, once. */
    fun load(context: Context) {
        if (asked) return
        asked = true
        voice = prefs(context).getString("voice", "") ?: ""
        scope.launch {
            runCatching { Api.voices() }.onSuccess { (names, default, cents) ->
                voices = names
                prices = cents
                if (voice !in names) voice = default
            }.onFailure { asked = false }  // try again next time
        }
    }

    /** About what reading this reply with the chosen voice costs, like "~3¢"; null if unknown.
     *  Counts what the Mac reads: no code blocks, tables, links' addresses or markup. */
    fun price(markdown: String): String? {
        val rate = prices[voice] ?: return null
        val t = markdown.replace(Regex("```.*?(```|\\z)", RegexOption.DOT_MATCHES_ALL), "")
            .lines().filterNot { it.trimStart().startsWith("|") }.joinToString("\n")
            .replace(Regex("\\]\\([^)]*\\)"), "")
            .replace(Regex("https?://\\S+"), "")
            .replace(Regex("[*_`#\\[]"), "")
        val cents = t.trim().length * rate / 1000
        return if (cents < 1) "<1¢" else "~${Math.round(cents)}¢"
    }

    fun choose(name: String, context: Context) {
        voice = name
        prefs(context).edit().putString("voice", name).apply()
    }

    fun toggle(text: String, context: Context) {
        val again = current == text
        stop()
        if (again) return
        current = text
        loading = true
        job = scope.launch {
            try {
                val mp3 = Api.speech(text, voice)
                val file = File(context.applicationContext.cacheDir, "reply.mp3")
                withContext(Dispatchers.IO) { file.writeBytes(mp3) }
                if (current != text) return@launch
                val p = MediaPlayer().apply {
                    setDataSource(file.path)
                    setOnCompletionListener { if (player === it) stop() }
                    setOnErrorListener { mp, _, _ -> if (player === mp) stop(); true }
                    prepare()
                    start()
                }
                player = p
                loading = false
                // The completion callback does not always come (some mp3s end without it),
                // so also watch for the end: we never pause, so not playing means done.
                while (player === p) {
                    delay(400)
                    if (player === p && !p.isPlaying) { stop(); break }
                }
            } catch (e: Exception) {
                if (e is kotlinx.coroutines.CancellationException) throw e
                if (current == text) { player?.release(); player = null; error = e.message ?: "Could not read it out" }
            } finally {
                if (current == text) loading = false
            }
        }
    }

    fun stop() {
        job?.cancel(); job = null
        player?.release(); player = null
        current = null
        loading = false
        error = null
    }
}
