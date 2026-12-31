package com.davidbeckwith.couchly

import android.content.ContentResolver
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.net.Uri
import android.provider.OpenableColumns
import android.util.Base64
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.takeWhile
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

data class Row(val path: String, val name: String, val color: String?, val tags: List<String>,
               val worktree: Boolean, val state: String, val git: Boolean = false,
               val agents: List<String> = emptyList(),
               /** "done" or "stopped": work that ended and you have not looked at, and whose it is. */
               val news: String = "", val newsAgents: List<String> = emptyList(),
               /** A question or unseen finished work waits here. */
               val needs: Boolean = false, val tree: Tree? = null,
               /** Whose session the row is. A folder's own row is Claude's; every other agent gets one under it. */
               val agent: String = "claude") {
    val sub get() = agent != "claude"

    companion object {
        fun parse(a: JSONArray) = (0 until a.length()).flatMap { i ->
            val r = a.getJSONObject(i)
            val folder = Row(r.getString("path"), r.getString("name"), if (r.isNull("color")) null else r.getString("color"),
                strings(r.optJSONArray("tags")), r.optBoolean("worktree"), r.optString("state"),
                r.optBoolean("git"), strings(r.optJSONArray("agents")), r.optString("news"),
                strings(r.optJSONArray("newsAgents")), r.optBoolean("needs"),
                r.optJSONObject("tree")?.let { Tree(it.optInt("dirty"), it.optInt("ahead"), it.optBoolean("merged")) })
            val sessions = r.optJSONArray("sessions") ?: return@flatMap listOf(folder)  // an older server
            val rows = (0 until sessions.length()).map { sessions.getJSONObject(it) }.map { s ->
                val agent = s.getString("agent")
                val news = s.optString("news")
                folder.copy(state = s.optString("state"), agents = listOf(agent), news = news,
                    newsAgents = if (news.isEmpty()) emptyList() else listOf(agent), needs = s.optBoolean("needs"), agent = agent)
            }
            val claude = rows.find { !it.sub }
                ?: folder.copy(state = "", agents = emptyList(), news = "", newsAgents = emptyList(), needs = false)
            listOf(claude) + rows.filter { it.sub }.map { it.copy(name = AGENTS[it.agent] ?: it.agent, tree = null) }
        }
    }
}

/** How far a worktree is from landing on main. */
data class Tree(val dirty: Int, val ahead: Int, val merged: Boolean) {
    val label: String get() = listOfNotNull("$dirty changed".takeIf { dirty > 0 }, "$ahead to land".takeIf { ahead > 0 })
        .joinToString(" · ").ifEmpty { if (merged) "merged" else "" }
}

/** Only the rows that wait for you, each still under its folder and project. */
fun needsYou(rows: List<Row>): List<Row> {
    val out = mutableListOf<Row>()
    var project: Row? = null
    var folder: Row? = null
    for (r in rows) {
        if (!r.sub) folder = r
        if (!r.sub && !r.worktree) project = r
        if (r.needs) for (x in listOfNotNull(project, folder, r)) if (x !in out) out += x
    }
    return out
}

/** One file of a git diff. `lines` are its hunks as git prints them. */
data class FileDiff(val name: String, val added: Int, val removed: Int, val lines: List<String>)

fun parseDiff(text: String): List<FileDiff> {
    val out = mutableListOf<FileDiff>()
    var name = ""; var lines = mutableListOf<String>(); var open = false; var inHunk = false
    fun close() {
        if (open) out += FileDiff(name, lines.count { it.startsWith("+") }, lines.count { it.startsWith("-") }, lines)
    }
    for (l in text.lines()) {
        when {
            l.startsWith("diff --git ") -> {
                close()
                name = l.substringAfterLast(" b/"); lines = mutableListOf(); open = true; inHunk = false
            }
            l.startsWith("@@") -> { inHunk = true; lines += l }
            inHunk -> if (l.isNotEmpty()) lines += l
            // The header, before the first hunk. Its +++ and --- lines are not changes.
            l.startsWith("new file") || l.startsWith("deleted file") || l.startsWith("rename from")
                || l.startsWith("Binary files") -> lines += l
        }
    }
    close()
    return out
}

/** The page that shows what a folder changed since main. `files` is null until it loads. */
class Changes(val row: Row) {
    var files by mutableStateOf<List<FileDiff>?>(null)
    var new by mutableStateOf<List<String>>(emptyList())
    var cut by mutableStateOf(false)
    var error by mutableStateOf<String?>(null)
}

/** A file on the Mac that a link in a reply points at. `lines` is null until it loads, and for a picture. */
class LinkedFile(val target: String, val folder: String?) {
    val path = target.removePrefix("file://").replace(Regex("""(#L\d+\S*|:\d+([:-]\d+)?)$"""), "").replace("%20", " ")
    val name = path.trimEnd('/').substringAfterLast('/')
    val line = linkLine(target)
    val picture = name.substringAfterLast('.', "").lowercase() in setOf("png", "jpg", "jpeg", "gif", "webp")
    var text = ""
    var lines by mutableStateOf<List<String>?>(null)
    var error by mutableStateOf<String?>(null)
}

/** One project and agent on the Recent page. `t` is when you last wrote there. */
data class Work(val path: String, val name: String, val color: String?, val agent: String, val t: Long,
                val section: String, val goal: String, val state: String, val where: String) {
    companion object {
        fun parse(a: JSONArray) = (0 until a.length()).map { i ->
            val r = a.getJSONObject(i)
            Work(r.getString("path"), r.getString("name"), if (r.isNull("color")) null else r.getString("color"),
                r.getString("agent"), r.getLong("t"), r.getString("section"), r.optString("goal"),
                r.optString("state"), r.optString("where"))
        }
    }
}

/** The page's lists, in order. A list with nothing in it still shows its title. */
val SECTIONS = linkedMapOf("day" to "Last 24 hrs", "yesterday" to "Yesterday", "ancient" to "Ancient history")

/** "now", "5 min ago", "3 hr ago", "2 days ago". */
fun ago(t: Long, now: Long): String {
    val min = max(0, now - t) / 60_000
    return when {
        min < 1 -> "now"
        min < 60 -> "$min min ago"
        min < 48 * 60 -> "${min / 60} hr ago"
        else -> "${min / (24 * 60)} days ago"
    }
}

sealed interface Entry {
    data class User(val text: String) : Entry
    data class Text(val raw: String, val blocks: List<Md>) : Entry
    data class Tool(val name: String, val detail: String) : Entry
    data class Note(val text: String, val err: Boolean = false) : Entry
}

class Pic(val jpeg: String, val thumb: ImageBitmap)

/** A video or other file on its way to the Mac. `path` is where it landed there, once it is all sent. */
class Upload(val name: String, val size: Long) {
    var sent by mutableLongStateOf(0L)
    var path by mutableStateOf<String?>(null)
    var job: Job? = null
    val progress get() = when {
        path != null -> ""
        size > 0 -> "${min(99, sent * 100 / size)}%"
        else -> "${sent shr 20} MB"
    }
}

/** The message as Claude gets it: the typed text, then where each attached file is on the Mac. */
fun withFiles(text: String, paths: List<String>): String =
    (listOf(text) + paths.map { "Attached file: $it" }).filter { it.isNotEmpty() }.joinToString("\n")

/** The next piece of a stream: `max` bytes, fewer at the end, none after it. */
fun InputStream.piece(max: Int): ByteArray {
    val buf = ByteArray(max)
    var n = 0
    while (n < max) { val k = read(buf, n, max - n); if (k < 0) break; n += k }
    return buf.copyOf(n)
}

/** AskUserQuestion: Claude waits until the phone answers (or dismisses) all of these. */
data class Question(val qid: String, val items: List<Item>) {
    data class Item(val question: String, val header: String, val multi: Boolean, val options: List<Option>)
    data class Option(val label: String, val description: String)

    companion object {
        fun parse(e: JSONObject): Question? {
            val qs = e.optJSONArray("questions") ?: return null
            val items = (0 until qs.length()).mapNotNull { i ->
                val q = qs.optJSONObject(i) ?: return@mapNotNull null
                val opts = q.optJSONArray("options") ?: JSONArray()
                Item(q.optString("question"), q.optString("header"), q.optBoolean("multiSelect"),
                    (0 until opts.length()).mapNotNull { j ->
                        opts.optJSONObject(j)?.let { Option(it.optString("label"), it.optString("description")) }
                    })
            }
            return if (items.isEmpty()) null else Question(e.optString("qid"), items)
        }

        /** What Claude Code itself sends: picked labels joined by ", ", typed text last. */
        fun answer(picked: Collection<String>, other: String): String =
            (picked + listOfNotNull(other.trim().ifEmpty { null })).joinToString(", ")
    }
}

/** A question in the middle of the screen, or with `error` a problem, which can be copied.
 *  `typed` adds a text box, starting with `start`; its text goes to `then`. */
data class Ask(val text: String, val yes: String, val no: String? = "Cancel", val typed: Boolean = false,
               val start: String = "", val error: Boolean = false, val then: (String) -> Unit = {})

/** What was typed as a web address: "" for nothing, https:// added when missing, null when it can't be one. */
fun webAddress(typed: String): String? {
    val t = typed.trim()
    if (t.isEmpty()) return ""
    val full = if (Regex("^[a-zA-Z][a-zA-Z0-9+.-]*://").containsMatchIn(t)) t else "https://$t"
    return full.takeIf { Regex("(?i)https?://[^\\s/]\\S*").matches(it) }
}

const val RECONNECTING = "Reconnecting to the Mac…"
const val DESK = "This is open in a window at your desk. Sending a message moves it to your phone."

/** Who answers in a chat. A plain tap opens Claude; a long press offers the others. */
val AGENTS = linkedMapOf("claude" to "Claude", "codex" to "Codex", "agy" to "Antigravity", "opencode" to "OpenCode")

class Chat(val path: String, val agent: String = "claude") {
    val who get() = AGENTS[agent] ?: agent
    val entries = mutableStateListOf<Entry>()
    var partial by mutableStateOf("")
    var busy by mutableStateOf(false)
    var banner by mutableStateOf("")
    var usage by mutableStateOf("")
    var title by mutableStateOf(path.trimEnd('/').substringAfterLast('/'))
    var input by mutableStateOf("")
    val pics = mutableStateListOf<Pic>()
    val files = mutableStateListOf<Upload>()
    var sending by mutableStateOf(false)
    var toEnd by mutableIntStateOf(0)  // bumped to scroll to the bottom whatever the position
    var question by mutableStateOf<Question?>(null)
    val mine = mutableSetOf<String>()  // questions whose answer bubble this phone already added
    var fresh = false
    var link by mutableStateOf("")  // the page the title opens; "" for none
    var folder: String? = null
    var epoch = ""
    var after = 0L
    var job: Job? = null

    fun note(text: String, err: Boolean = false) { entries += Entry.Note(text, err) }
}

/** `saveAddress` keeps the Mac's address on the phone. */
class App(private val scope: CoroutineScope, address: String, private val saveAddress: (String) -> Unit) {
    var address by mutableStateOf(address)  // "" until it is given; the first screen asks for it
        private set
    var rows by mutableStateOf<List<Row>>(emptyList())
    var rowsError by mutableStateOf<IOException?>(null)
    var filter by mutableStateOf("")
    var chat by mutableStateOf<Chat?>(null)
    var ask by mutableStateOf<Ask?>(null)
    var recent by mutableStateOf<List<Work>?>(null)  // null until first loaded
    var recentError by mutableStateOf<String?>(null)
    var showRecent by mutableStateOf(false)
    var onlyNeeds by mutableStateOf(false)  // the "Needs you" button is on
    var changes by mutableStateOf<Changes?>(null)
    var file by mutableStateOf<LinkedFile?>(null)

    fun showChanges(r: Row) {
        val page = Changes(r)
        changes = page
        scope.launch {
            try {
                val o = Api.obj("/api/changes", JSONObject().put("path", r.path))
                val files = withContext(Dispatchers.Default) { parseDiff(o.optString("diff")) }
                page.new = strings(o.optJSONArray("new"))
                page.cut = o.optBoolean("cut")
                page.files = files
            } catch (e: IOException) {
                page.error = "Could not load the changes: ${e.message}"
            }
        }
    }

    fun openFile(target: String, folder: String?) {
        val page = LinkedFile(target, folder)
        file = page
        if (page.picture) return  // drawn by NetImage, which loads it
        scope.launch {
            try {
                page.text = Api.file(target, folder)
                page.lines = page.text.removeSuffix("\n").split("\n")
            } catch (e: IOException) {
                page.error = e.message ?: "$e"
            }
        }
    }

    fun markSeen(r: Row) {
        scope.launch {
            try {
                Api.obj("/api/seen", JSONObject().put("path", r.path).put("agent", r.agent))
                refresh()
            } catch (e: IOException) {
                ask = Ask("Could not mark it as seen: ${e.message}", "OK", no = null, error = true)
            }
        }
    }

    suspend fun refreshRecent() {
        if (address.isEmpty()) return
        try {
            recent = Work.parse(Api.recent())
            recentError = null
        } catch (e: IOException) {
            recentError = e.message ?: "$e"
        }
    }

    /** Open a chat from the Recent page. The chat already behind it is kept as it is. */
    fun openRecent(w: Work) {
        showRecent = false
        val c = chat
        if (c != null && c.agent == w.agent && (c.path == w.path || c.folder == w.path)) return
        c?.job?.cancel()
        c?.files?.forEach { it.job?.cancel() }
        open(w.path, w.agent)
    }

    fun editAddress(start: String = address) {
        ask = Ask("Address of your Mac. The installer prints it, for example https://my-mac.tail1234.ts.net",
            "Connect", typed = true, start = start) { text ->
            val to = macAddress(text)
            if (to == null) {
                ask = Ask("That is not an https address.", "Try again") { editAddress(text) }
                return@Ask
            }
            saveAddress(to)
            address = to
            rows = emptyList(); rowsError = null; recent = null; recentError = null
            scope.launch { refresh() }
        }
    }

    suspend fun refresh() {
        if (address.isEmpty()) return
        try {
            rows = Row.parse(Api.projects())
            rowsError = null
        } catch (e: IOException) {
            rowsError = e
        }
    }

    fun open(path: String, agent: String = "claude") { chat = Chat(path, agent) }

    fun back() {
        chat?.job?.cancel()
        chat?.files?.forEach { it.job?.cancel() }
        chat = null
        scope.launch { refresh() }
    }

    // ---- following one conversation

    /** Load the conversation (unless already loaded) and follow it until stopped. */
    fun start(c: Chat) {
        c.job?.cancel()
        c.job = scope.launch {
            if (c.folder == null) load(c)
            while (true) {
                follow(c)
                load(c)  // the server restarted
            }
        }
    }

    fun stop(c: Chat) { c.job?.cancel(); c.job = null }

    private suspend fun load(c: Chat) {
        while (true) {
            try {
                val o = Api.obj("/api/open", JSONObject().put("path", c.path).put("agent", c.agent))
                c.folder = o.getString("folder")
                c.epoch = o.getString("epoch")
                c.after = o.getLong("after")
                c.title = o.optString("name").ifEmpty { c.title }
                c.link = o.optString("link")
                // Replayed events bring back the question and the answer bubbles.
                c.entries.clear(); c.partial = ""; c.busy = false; c.question = null; c.mine.clear()
                usage(c, o.optJSONObject("usage"))
                val h = o.getJSONArray("history")
                for (i in 0 until h.length()) entry(h.getJSONObject(i))?.let { c.entries += it }
                if (h.length() == 0) c.note("No conversation here yet. Send a message to start one.")
                if (c.fresh) { c.entries.clear(); c.note("New conversation. Send a message to start it.") }
                c.banner = if (o.optBoolean("desk")) DESK else ""
                c.toEnd++
                return
            } catch (e: IOException) {
                c.banner = e.message ?: "$e"
                delay(3000)
            }
        }
    }

    /** Returns when the server says to load again; reconnects on its own when the line drops. */
    private suspend fun follow(c: Chat) {
        var drops = 0  // in a row
        while (true) {
            var reset = false
            try {
                Api.events(c.folder!!, c.epoch, c.after, c.agent)
                    .takeWhile { (_, e) ->
                        reset = e.optString("kind") == "reset"
                        !reset
                    }
                    .collect { (id, e) ->
                        if (drops > 0) { c.banner = ""; drops = 0 }
                        if (id != null) c.after = id
                        on(c, e)
                    }
                if (reset) return
            } catch (e: IOException) {
                // A short drop is normal on a phone. After a few, say what is wrong.
                c.banner = if (++drops < 4) RECONNECTING else e.message ?: "$e"
                delay(2000)
            }
        }
    }

    private fun on(c: Chat, e: JSONObject) {
        when (e.optString("kind")) {
            "user" -> { entry(e)?.let { c.entries += it }; c.busy = true }
            "text", "tool" -> { c.partial = ""; entry(e)?.let { c.entries += it } }
            "partial" -> c.partial = e.optString("text")
            "busy" -> c.busy = true
            "sync" -> c.busy = e.optBoolean("busy")
            "ask" -> { c.partial = ""; c.question = Question.parse(e); c.toEnd++ }
            "answered" -> {
                val qid = e.optString("qid")
                if (c.question?.qid == qid) c.question = null
                if (!c.mine.remove(qid)) e.optString("text").takeIf { it.isNotEmpty() }?.let { c.entries += Entry.User(it) }
            }
            "result" -> {
                c.partial = ""; c.busy = false; c.question = null
                usage(c, e.optJSONObject("usage"))
                if (e.optBoolean("stopped")) c.note("Stopped.")
                else if (!e.optBoolean("ok")) c.note(e.optString("error").takeIf { !e.isNull("error") }
                    ?: "${c.who} stopped with an error.", err = true)
            }
            "closed" -> {
                c.partial = ""; c.busy = false; c.question = null
                if (!e.optBoolean("idle")) c.note("Claude stopped on the Mac. If you opened this project at your desk, it is there now.")
            }
            "fresh" -> c.entries.clear()
        }
    }

    // ---- sending

    /** Start copying a file to the Mac, in pieces, so a big video fits and a dropped connection costs little. */
    fun attach(c: Chat, cr: ContentResolver, uri: Uri) {
        var name = uri.lastPathSegment?.substringAfterLast('/') ?: "file"
        var size = 0L
        runCatching {
            cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use {
                if (it.moveToFirst()) { it.getString(0)?.let { n -> name = n }; size = it.getLong(1) }
            }
        }
        val f = Upload(name, size)
        c.files += f
        f.job = scope.launch {
            try {
                withContext(Dispatchers.IO) { cr.openInputStream(uri) ?: throw IOException("the phone could not open it") }.use { s ->
                    var id: String? = null
                    var path = ""
                    while (true) {
                        val bytes = withContext(Dispatchers.IO) { s.piece(2 shl 20) }
                        if (bytes.isEmpty() && id != null) break
                        val body = JSONObject().put("name", name).put("offset", f.sent)
                            .put("data", Base64.encodeToString(bytes, Base64.NO_WRAP))
                        if (id != null) body.put("id", id)
                        val r = sendPiece(body)
                        id = r.getString("id"); path = r.getString("path")
                        f.sent += bytes.size
                    }
                    f.path = path
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {  // the phone's file apps can throw more than IOException
                c.files.remove(f)
                c.note("Could not attach $name: ${e.message}", err = true)
            }
        }
    }

    private suspend fun sendPiece(body: JSONObject): JSONObject {
        repeat(4) {
            try { return Api.obj("/api/upload", body) } catch (e: IOException) { delay(2000) }
        }
        return Api.obj("/api/upload", body)
    }

    fun send(c: Chat, takeover: Boolean = false) {
        val files = c.files.toList()
        if (files.any { it.path == null }) return  // the button waits for these
        val text = withFiles(c.input.trim(), files.mapNotNull { it.path })
        if (text.isEmpty() && c.pics.isEmpty()) {
            if (c.busy) scope.launch { runCatching { Api.obj("/api/stop", JSONObject().put("path", c.path).put("agent", c.agent)) } }
            return
        }
        c.sending = true
        scope.launch {
            try {
                val images = JSONArray(c.pics.map { JSONObject().put("media_type", "image/jpeg").put("data", it.jpeg) })
                val r = Api.obj("/api/send", JSONObject().put("path", c.path).put("agent", c.agent).put("text", text).put("images", images)
                    .put("takeover", takeover).put("fresh", c.fresh))
                if (r.optBoolean("needs_takeover")) {
                    ask = Ask("This project is open in a window at your desk. Move it to your phone? The desk window " +
                        "closes. If Claude is in the middle of something there, that work stops.", "Move to phone") { send(c, true) }
                    return@launch
                }
                c.input = ""; c.pics.clear(); c.files.removeAll(files); c.fresh = false
                c.banner = ""; c.toEnd++
            } catch (e: CancellationException) {
                throw e
            } catch (e: IOException) {
                c.note("Not sent: ${e.message}", err = true)
            } finally {
                c.sending = false
            }
        }
    }

    /**
     * Answer Claude's question: question text -> answer, or null to dismiss it. The card goes and
     * the answer shows at once; the server is told in the background. If that fails, the
     * question comes back so it can be answered again.
     */
    fun answer(c: Chat, q: Question, answers: Map<String, String>?) {
        if (c.question?.qid != q.qid) return
        c.question = null
        val bubble = answers?.let { Entry.User(it.values.joinToString("\n")) }
        if (bubble != null) { c.entries += bubble; c.mine += q.qid }
        c.toEnd++
        scope.launch {
            try {
                Api.obj("/api/answer", JSONObject().put("path", c.path).put("agent", c.agent).put("qid", q.qid)
                    .put("answers", answers?.let { JSONObject(it) } ?: JSONObject.NULL))
            } catch (e: CancellationException) {
                throw e
            } catch (e: IOException) {
                if (bubble != null) c.entries.remove(bubble)
                c.mine -= q.qid
                c.note("Answer not sent: ${e.message}", err = true)
                // Gone for good if the server says so; otherwise (no connection) ask again.
                if (e.message?.contains("no longer waiting") != true && c.question == null) c.question = q
            }
        }
    }

    fun startFresh(c: Chat) {
        ask = Ask("Start a new conversation in this project? The current one stays saved on the Mac.", "Start new") {
            c.fresh = true
            c.entries.clear(); c.partial = ""
            c.note("New conversation. Send a message to start it.")
        }
    }

    fun newProject() {
        ask = Ask("Name the new project. It becomes a folder in Projects.", "Create", typed = true) { name ->
            if (name.isEmpty()) return@Ask
            scope.launch {
                try {
                    open(Api.obj("/api/new", JSONObject().put("name", name)).getString("path"))
                } catch (e: IOException) {
                    ask = Ask(e.message ?: "Could not make the project.", "OK", no = null, error = true)
                }
            }
        }
    }

    /** Sets, changes or (left empty) takes off the page this chat's title opens. */
    fun editLink(c: Chat, start: String = c.link) {
        ask = Ask("Web page to open when you tap “${c.title}”." + if (c.link.isEmpty()) "" else " Leave it empty to remove the link.",
            "Save", typed = true, start = start) { text ->
            val link = webAddress(text)
            if (link == null) {
                ask = Ask("That is not a web address.", "Try again") { editLink(c, text) }
                return@Ask
            }
            if (link == c.link) return@Ask
            scope.launch {
                try {
                    c.link = Api.obj("/api/link", JSONObject().put("path", c.path).put("link", link)).getString("link")
                } catch (e: IOException) {
                    ask = Ask(e.message ?: "Could not save the link.", "Try again", error = true) { editLink(c, text) }
                }
            }
        }
    }

    /** Same as Couchly's + on the Mac: a worktree of the row's repo, then its chat. */
    fun newWorktree(r: Row) {
        ask = Ask("New worktree of ${r.name}. Type a branch name, or say what it is for and it gets named.",
            "Create", typed = true) { text ->
            if (text.isEmpty()) return@Ask
            val waiting = Ask("Making the worktree…", "Hide", no = null)
            ask = waiting
            scope.launch {
                try {
                    val path = Api.obj("/api/worktree", JSONObject().put("path", r.path).put("text", text)).getString("path")
                    if (ask == waiting) ask = null
                    refresh()
                    open(path)
                } catch (e: IOException) {
                    ask = Ask(e.message ?: "Could not make the worktree.", "OK", no = null, error = true)
                }
            }
        }
    }

    // ---- helpers

    private fun usage(c: Chat, u: JSONObject?) {
        if (u == null) return
        fun pct(k: String) = if (u.isNull(k) || !u.has(k)) null else "${(u.getDouble(k) * 100).roundToInt()}%"
        c.usage = listOfNotNull(pct("five_hour")?.let { "5h $it" }, pct("seven_day")?.let { "wk $it" }).joinToString(" · ")
    }

    private fun entry(e: JSONObject): Entry? = when (e.optString("kind")) {
        "user" -> {
            val n = e.optInt("images")
            Entry.User((if (n > 0) "[$n picture${if (n > 1) "s" else ""}] " else "") + e.optString("text"))
        }
        "text" -> e.optString("text").let { Entry.Text(it, md(it)) }
        "tool" -> Entry.Tool(e.optString("name"), e.optString("detail"))
        "note" -> Entry.Note(e.optString("text"))
        else -> null
    }
}

private fun strings(a: JSONArray?) = if (a == null) emptyList() else (0 until a.length()).map { a.getString(it) }

/** Phone photos are huge; shrink to at most 1568 px on the long side, as the web page did. */
fun shrink(cr: ContentResolver, uri: Uri): Pic {
    val bmp = ImageDecoder.decodeBitmap(ImageDecoder.createSource(cr, uri)) { d, info, _ ->
        val w = info.size.width
        val h = info.size.height
        val k = min(1.0, 1568.0 / max(w, h))
        d.setTargetSize((w * k).roundToInt(), (h * k).roundToInt())
        d.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
    }
    val out = ByteArrayOutputStream()
    bmp.compress(Bitmap.CompressFormat.JPEG, 85, out)
    return Pic(Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP), bmp.asImageBitmap())
}
