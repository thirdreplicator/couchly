package com.davidbeckwith.couchly

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.geometry.Offset
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.ui.res.painterResource
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.key
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.selection.DisableSelection
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.currentStateAsState
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

// The web page's colors.
private val Bg = Color(0xFF15171B)
private val Panel = Color(0xFF1D2026)
private val Line = Color(0xFF2B2F37)
private val Ink = Color(0xFFE6E8EC)
private val Dim = Color(0xFF8B919C)
private val Accent = Color(0xFFD97757)
private val UserBubble = Color(0xFF2A3342)
private val CodeBg = Color(0xFF0F1114)
private val Err = Color(0xFFEF8F8F)

class MainActivity : ComponentActivity() {
    private lateinit var app: App

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Server.load(this)
        app = App(lifecycleScope, Server.address) { Server.save(applicationContext, it) }
        setContent {
            MaterialTheme(colorScheme = darkColorScheme(primary = Accent, background = Bg, surface = Panel,
                onSurface = Ink, onBackground = Ink, surfaceContainerHigh = Panel)) {
                Screen(app)
            }
        }
        openLink(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        openLink(intent)
    }

    /** couchly://open?path=<folder>&agent=<claude|codex|…> opens that project's chat. */
    private fun openLink(intent: Intent?) {
        val data = intent?.data ?: return
        val path = linkPath(data.toString()) ?: return
        if (app.address.isEmpty()) return
        app.open(path, data.getQueryParameter("agent")?.ifBlank { null } ?: "claude")
        setIntent(Intent(intent).setData(null)) // a rotation or return must not reopen it
    }
}

/** The folder a couchly://open link names, or null when the link is not one. */
fun linkPath(link: String): String? {
    val u = runCatching { java.net.URI(link) }.getOrNull() ?: return null
    if (u.scheme != "couchly" || u.host != "open") return null
    val path = (u.rawQuery ?: return null).split('&')
        .map { it.split('=', limit = 2) }
        .firstOrNull { it[0] == "path" && it.size == 2 }
        ?.let { java.net.URLDecoder.decode(it[1], "UTF-8") } ?: return null
    return path.takeIf { it.startsWith("/") && ".." !in path.split('/') }
}

@Composable
private fun Screen(app: App) {
    val resumed = LocalLifecycleOwner.current.lifecycle.currentStateAsState().value.isAtLeast(Lifecycle.State.RESUMED)
    val chat = app.chat
    Box(Modifier.fillMaxSize().background(Bg)) {
        if (chat == null) {
            // The list is a snapshot of the Mac; refresh it while it is on screen.
            LaunchedEffect(resumed) {
                while (resumed) {
                    app.refresh()
                    delay(15_000)
                }
            }
            Projects(app)
        } else {
            // Follow the conversation only while the app is in front, and pick up
            // from where it left off when it comes back.
            DisposableEffect(chat, resumed) {
                if (resumed) app.start(chat)
                onDispose { app.stop(chat) }
            }
            BackHandler { app.back() }
            ChatScreen(app, chat)
        }
        if (app.showRecent) {
            // Goals are written on the Mac a few seconds after the first look, so keep asking.
            LaunchedEffect(resumed) {
                while (resumed) {
                    app.refreshRecent()
                    delay(10_000)
                }
            }
            BackHandler { app.showRecent = false }
            RecentScreen(app)
        }
        app.changes?.let {
            BackHandler { app.changes = null }
            ChangesScreen(it) { app.changes = null }
        }
        app.file?.let {
            BackHandler { app.file = null }
            FileScreen(it) { app.file = null }
        }
        app.ask?.let { AskDialog(app, it) }
    }
}

// ---- project list

@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
private fun Projects(app: App) {
    if (app.address.isEmpty()) return Welcome(app)
    Column(Modifier.fillMaxSize()) {
        Header {
            // A long press changes which Mac this is.
            Text("Projects", fontSize = 18.sp, fontWeight = FontWeight.Bold, color = Ink,
                modifier = Modifier.combinedClickable(onLongClick = { app.editAddress() }) {})
            Field(app.filter, { app.filter = it }, "Filter", Modifier.weight(1f), singleLine = true, clearable = true)
            RecentButton(app)
            Text("＋", fontSize = 26.sp, color = Dim, modifier = Modifier.clickable { app.newProject() }.padding(horizontal = 4.dp))
        }
        val f = app.filter.trim().lowercase()
        val waiting = app.rows.count { it.needs }
        if (waiting > 0 || app.onlyNeeds) NeedsButton(waiting, app.onlyNeeds) { app.onlyNeeds = !app.onlyNeeds }
        val shown = (if (app.onlyNeeds) needsYou(app.rows) else app.rows).filter { f.isEmpty() || "${it.path} ${it.tags.joinToString(" ")}".lowercase().contains(f) }
        app.rowsError?.let {
            ErrorText(it.message ?: "$it", Modifier.padding(14.dp))
            if (it is Trouble && it.address) TextButton({ app.editAddress() }) { Text("Change the Mac's address", color = Accent) }
        }
        if (app.onlyNeeds && waiting == 0) Text("Nothing is waiting for you.", color = Dim, modifier = Modifier.padding(14.dp))
        LazyColumn(Modifier.fillMaxSize()) {
            items(shown, key = { "${it.path} ${it.agent}" }) { r ->
                ProjectRow(r, onNewWorktree = { app.newWorktree(r) }, onChanges = { app.showChanges(r) },
                    onSeen = { app.markSeen(r) }) { agent -> app.open(r.path, agent) }
            }
        }
    }
}

/** The first start: the app needs the Mac's address before it can show anything. */
@Composable
private fun Welcome(app: App) {
    Column(Modifier.fillMaxSize().padding(28.dp), verticalArrangement = Arrangement.Center) {
        Text("Couchly", fontSize = 28.sp, fontWeight = FontWeight.Bold, color = Ink)
        Text("Run your coding agents from the couch.", fontSize = 16.sp, color = Dim, modifier = Modifier.padding(top = 6.dp, bottom = 20.dp))
        Text("Install Couchly on your Mac, and turn on Tailscale on this phone with the same account. " +
            "Then give this app your Mac's address.", fontSize = 16.sp, lineHeight = 23.sp, color = Ink)
        Text("Enter the address", color = Color(0xFF111111), fontWeight = FontWeight.SemiBold,
            modifier = Modifier.padding(top = 24.dp).clip(RoundedCornerShape(16.dp)).background(Accent)
                .clickable { app.editAddress() }.padding(horizontal = 18.dp, vertical = 11.dp))
    }
}

/** Only what waits for you: a question, or finished work you have not looked at. */
@Composable
private fun NeedsButton(count: Int, on: Boolean, onClick: () -> Unit) {
    val shape = RoundedCornerShape(14.dp)
    Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 8.dp)) {
        Text(if (on) "Needs you  $count   ✕" else "Needs you  $count", color = if (on) Color.White else Ink, fontSize = 14.sp,
            modifier = Modifier.clip(shape).background(if (on) Color(0xFF3B82F6) else Panel)
                .border(1.dp, if (on) Color(0xFF3B82F6) else Line, shape).clickable(onClick = onClick)
                .padding(horizontal = 14.dp, vertical = 6.dp))
    }
    HorizontalDivider(color = Line)
}

// ---- what a folder changed since main

@Composable
private fun ChangesScreen(page: Changes, onClose: () -> Unit) {
    val open = remember(page) { mutableStateListOf<Int>() }
    // The empty click keeps taps from reaching the page underneath.
    Column(Modifier.fillMaxSize().background(Bg).clickable(remember { MutableInteractionSource() }, null) {}) {
        Header {
            Text("‹", fontSize = 26.sp, color = Ink, modifier = Modifier.clickable(onClick = onClose).padding(end = 8.dp))
            Column(Modifier.weight(1f)) {
                Text(page.row.name, fontSize = 17.sp, fontWeight = FontWeight.Bold, color = Ink, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text("Changes since main", fontSize = 12.sp, color = Dim)
            }
        }
        page.error?.let { ErrorText(it, Modifier.padding(14.dp)) }
        val files = page.files
        if (files == null) {
            if (page.error == null) Text("Loading…", color = Dim, modifier = Modifier.padding(14.dp))
            return@Column
        }
        if (files.isEmpty() && page.new.isEmpty()) Text("Nothing changed.", color = Dim, modifier = Modifier.padding(14.dp))
        LazyColumn(Modifier.fillMaxSize()) {
            if (page.cut) item { Text("This is a big change. Only the first part is shown.", color = Dim, fontSize = 14.sp, modifier = Modifier.padding(14.dp)) }
            files.forEachIndexed { i, f ->
                item {
                    Row(Modifier.fillMaxWidth().background(Panel).clickable { if (!open.remove(i)) open.add(i) }
                        .padding(horizontal = 14.dp, vertical = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text(f.name, Modifier.weight(1f), color = Ink, fontSize = 14.sp)
                        if (f.added > 0) Text("+${f.added}", color = Color(0xFF8FD18F), fontSize = 13.sp)
                        if (f.removed > 0) Text("−${f.removed}", color = Err, fontSize = 13.sp)
                        Text(if (i in open) "▾" else "▸", color = Dim, fontSize = 13.sp)
                    }
                    HorizontalDivider(color = Line)
                }
                if (i in open) items(f.lines) { DiffLine(it) }
            }
            if (page.new.isNotEmpty()) item {
                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("New files, not in git yet", color = Dim, fontSize = 13.sp)
                    page.new.forEach { Text(it, color = Color(0xFF8FD18F), fontSize = 14.sp) }
                }
            }
        }
    }
}

@Composable
private fun DiffLine(l: String) {
    val (fg, bg) = when (l.first()) {
        '+' -> Color(0xFFB9E6B9) to Color(0xFF1A2B1E)
        '-' -> Color(0xFFF2B8B8) to Color(0xFF2E1D1F)
        '@' -> Color(0xFF7FB0E8) to CodeBg
        ' ' -> Color(0xFFAAB0BB) to CodeBg
        else -> Dim to CodeBg
    }
    Text(l, color = fg, fontSize = 12.sp, lineHeight = 16.sp, fontFamily = FontFamily.Monospace,
        modifier = Modifier.fillMaxWidth().background(bg).padding(horizontal = 10.dp, vertical = 1.dp))
}

// ---- a file on the Mac, opened from a link in a reply

@Composable
private fun FileScreen(page: LinkedFile, onClose: () -> Unit) {
    // The empty click keeps taps from reaching the page underneath.
    Column(Modifier.fillMaxSize().background(Bg).clickable(remember { MutableInteractionSource() }, null) {}) {
        Header {
            Text("‹", fontSize = 26.sp, color = Ink, modifier = Modifier.clickable(onClick = onClose).padding(end = 8.dp))
            Column(Modifier.weight(1f)) {
                Text(page.name, fontSize = 17.sp, fontWeight = FontWeight.Bold, color = Ink, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(page.path, fontSize = 12.sp, color = Dim, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (page.lines != null) CopyButton(page.text)
        }
        page.error?.let { ErrorText(it, Modifier.padding(14.dp)) }
        if (page.picture) Column(Modifier.verticalScroll(rememberScrollState()).padding(horizontal = 14.dp)) {
            CompositionLocalProvider(LocalFolder provides page.folder) { NetImage(Md.Image(page.name, page.path)) }
        }
        val lines = page.lines
        if (lines == null) {
            if (page.error == null && !page.picture) Text("Loading…", color = Dim, modifier = Modifier.padding(14.dp))
            return@Column
        }
        // Opens at the line the link names, with a little of what comes before it.
        val list = rememberLazyListState(((page.line ?: 1) - 4).coerceIn(0, lines.lastIndex))
        val digits = lines.size.toString().length
        SelectionContainer {
            LazyColumn(Modifier.fillMaxSize().background(CodeBg), state = list) {
                itemsIndexed(lines) { i, l ->
                    Row(Modifier.fillMaxWidth().background(if (i + 1 == page.line) UserBubble else CodeBg).padding(horizontal = 8.dp, vertical = 1.dp)) {
                        DisableSelection {
                            Text("${i + 1}".padStart(digits) + "  ", color = Dim, fontSize = 12.sp, lineHeight = 17.sp, fontFamily = FontFamily.Monospace)
                        }
                        Text(l, color = Ink, fontSize = 12.sp, lineHeight = 17.sp, fontFamily = FontFamily.Monospace)
                    }
                }
            }
        }
    }
}

// ---- recent work, over whatever page is open

@Composable
private fun RecentButton(app: App) {
    val keyboard = LocalSoftwareKeyboardController.current
    Text("Recent", color = Dim, fontSize = 14.sp, maxLines = 1, softWrap = false,
        modifier = Modifier.clip(RoundedCornerShape(8.dp)).border(1.dp, Line, RoundedCornerShape(8.dp))
            .clickable { keyboard?.hide(); app.showRecent = true }.padding(horizontal = 10.dp, vertical = 4.dp))
}

@Composable
private fun RecentScreen(app: App) {
    // The empty click keeps taps from reaching the page underneath.
    Column(Modifier.fillMaxSize().background(Bg).clickable(remember { MutableInteractionSource() }, null) {}) {
        Header {
            Text("‹", fontSize = 26.sp, color = Ink, modifier = Modifier.clickable { app.showRecent = false }.padding(end = 8.dp))
            Text("Recent work", Modifier.weight(1f), fontSize = 18.sp, fontWeight = FontWeight.Bold, color = Ink)
            Text("✕", fontSize = 20.sp, color = Dim, modifier = Modifier.clickable { app.showRecent = false }.padding(horizontal = 8.dp, vertical = 4.dp))
        }
        app.recentError?.let { ErrorText(it, Modifier.padding(14.dp)) }
        val all = app.recent
        if (all == null) {
            if (app.recentError == null) Text("Loading…", color = Dim, modifier = Modifier.padding(14.dp))
            return@Column
        }
        val now = System.currentTimeMillis()
        LazyColumn(Modifier.fillMaxSize()) {
            for ((id, title) in SECTIONS) {
                val mine = all.filter { it.section == id }
                item(key = id) {
                    Text(title, color = Bg, fontSize = 14.sp, fontWeight = FontWeight.Bold,
                        modifier = Modifier.fillMaxWidth().background(Ink).padding(horizontal = 14.dp, vertical = 6.dp))
                    if (mine.isEmpty()) Text("Nothing here", color = Dim, fontSize = 14.sp, modifier = Modifier.padding(14.dp))
                }
                items(mine, key = { "${it.path} ${it.agent}" }) { w -> WorkRow(w, now) { app.openRecent(w) } }
            }
        }
    }
}

@Composable
private fun WorkRow(w: Work, now: Long, onOpen: () -> Unit) {
    Column {
        Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min).clickable(onClick = onOpen)) {
            Box(Modifier.width(5.dp).fillMaxHeight().background(w.color?.let { tint(it) } ?: Line))
            Column(Modifier.weight(1f).padding(start = 9.dp, end = 14.dp, top = 10.dp, bottom = 10.dp),
                verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    agentLogo(w.agent)?.let { Image(painterResource(it), AGENTS[w.agent], Modifier.size(16.dp)) }
                    Text(w.name, Modifier.weight(1f), color = Ink, fontSize = 16.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    StatePill(w.state)
                }
                Text(w.goal, color = Color(0xFFC3C7CE), fontSize = 14.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(ago(w.t, now) + when (w.where) { "phone" -> " · open on phone"; "desk" -> " · open at desk"; else -> "" },
                    color = Dim, fontSize = 12.sp)
            }
        }
        HorizontalDivider(color = Line)
    }
}

/** Tap: the row's agent (Claude, on a folder's own row). Long press: a menu of the other agents, Mark as Seen, and for git repos Show Changes and New Worktree. */
@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
private fun ProjectRow(r: Row, onNewWorktree: () -> Unit, onChanges: () -> Unit, onSeen: () -> Unit, onOpen: (String) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Column {
        DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
            for ((agent, name) in AGENTS) if (agent != r.agent) DropdownMenuItem(
                text = { Text("Open $name") }, onClick = { menu = false; onOpen(agent) })
            if (r.news.isNotEmpty()) DropdownMenuItem(text = { Text("Mark as Seen") }, onClick = { menu = false; onSeen() })
            if (r.git) DropdownMenuItem(text = { Text("Show Changes") }, onClick = { menu = false; onChanges() })
            if (r.git) DropdownMenuItem(text = { Text("New Worktree…") }, onClick = { menu = false; onNewWorktree() })
        }
        Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min)
            .combinedClickable(onClick = { onOpen(r.agent) }, onLongClick = { menu = true })) {
            Box(Modifier.width(5.dp).fillMaxHeight().background(r.color?.let { tint(it) } ?: Line))
            Row(Modifier.weight(1f).padding(start = (if (r.worktree) 25.dp else 9.dp) + (if (r.sub) 16.dp else 0.dp), end = 14.dp,
                    top = if (r.sub) 9.dp else 12.dp, bottom = if (r.sub) 9.dp else 12.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                if (r.sub) agentLogo(r.agent)?.let { Image(painterResource(it), null, Modifier.size(16.dp)) }
                Column(Modifier.weight(1f)) {
                    Text(r.name, color = if (r.worktree || r.sub) Color(0xFFC3C7CE) else Ink,
                        fontSize = if (r.sub) 15.sp else 16.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    r.tree?.label?.takeIf { it.isNotEmpty() }?.let { Text(it, color = Dim, fontSize = 12.sp, maxLines = 1) }
                }
                if (r.tags.isNotEmpty() && !r.sub) Text(r.tags.joinToString(" "), color = Dim, fontSize = 12.sp, maxLines = 1)
                // "done" says more than "on phone" or "at desk", so it takes their place.
                if (r.state.isNotEmpty() && (r.news.isEmpty() || r.state == "asking" || r.state == "busy")) StatePill(r.state, if (r.sub) emptyList() else r.agents)
                if (r.news.isNotEmpty()) StatePill(r.news, if (r.sub) emptyList() else r.newsAgents)
            }
        }
        HorizontalDivider(color = Line)
    }
}

@Composable
private fun StatePill(state: String, agents: List<String> = emptyList()) {
    val (label, fg, bg) = when (state) {
        "asking" -> Triple("question", Color.White, Color(0xFF3B82F6))
        "busy" -> Triple("working", Color(0xFF111111), Accent)
        "working" -> Triple("working", Color(0xFF111111), Accent)
        "done" -> Triple("done", Color(0xFF8FD18F), Color(0xFF1F3324))
        "stopped" -> Triple("stopped", Color(0xFFE9C98A), Color(0xFF33291A))
        "phone" -> Triple("on phone", Color(0xFF111111), Color(0xFF8FD18F))
        else -> Triple("at desk", Dim, Color.Transparent)
    }
    val shape = RoundedCornerShape(10.dp)
    Row(Modifier.alpha(if (state == "busy" || state == "working" || state == "asking") pulse() else 1f).clip(shape).background(bg)
            .then(if (state == "desk") Modifier.border(1.dp, Line, shape) else Modifier)
            .padding(horizontal = 8.dp, vertical = 1.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        // Which agent the state is about (Claude, Antigravity, Codex, OpenCode).
        agents.forEach { a -> agentLogo(a)?.let { Image(painterResource(it), a, Modifier.size(13.dp)) } }
        Text(label, color = fg, fontSize = 12.sp, maxLines = 1)
    }
}

private fun agentLogo(agent: String): Int? = when (agent) {
    "claude" -> R.drawable.agent_claude
    "agy" -> R.drawable.agent_agy
    "codex" -> R.drawable.agent_codex
    "opencode" -> R.drawable.agent_opencode
    else -> null
}

/** The project's color mixed 60/40 with white, as the web page drew the row's edge. */
private fun tint(hex: String): Color = runCatching {
    val c = Color(android.graphics.Color.parseColor(hex))
    Color(c.red * .6f + .4f, c.green * .6f + .4f, c.blue * .6f + .4f)
}.getOrDefault(Line)

// ---- conversation

@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
private fun ChatScreen(app: App, c: Chat) {
    Column(Modifier.fillMaxSize()) {
        Header {
            Text("‹", fontSize = 26.sp, color = Ink, modifier = Modifier.clickable { app.back() }.padding(end = 8.dp))
            // The agent's logo (Claude, Antigravity, Codex, OpenCode) says who this chat is with.
            agentLogo(c.agent)?.let { Image(painterResource(it), c.who, Modifier.size(18.dp)) }
            // A tap opens the page pinned to this project; a long press (or a tap with none pinned) sets it.
            val context = LocalContext.current
            Text(c.title, Modifier.weight(1f).combinedClickable(onLongClick = { app.editLink(c) }) {
                if (c.link.isEmpty()) app.editLink(c)
                else try {
                    context.startActivity(Intent(Intent.ACTION_VIEW, android.net.Uri.parse(c.link)))
                } catch (e: android.content.ActivityNotFoundException) {
                    app.ask = Ask("No app on this phone opens ${c.link}", "OK", no = null, error = true)
                }
            }.padding(vertical = 6.dp), color = if (c.link.isEmpty()) Ink else Accent, fontWeight = FontWeight.SemiBold,
                textDecoration = if (c.link.isEmpty()) null else androidx.compose.ui.text.style.TextDecoration.Underline,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (c.usage.isNotEmpty()) Text(c.usage, color = Dim, fontSize = 12.sp, maxLines = 1)
            RecentButton(app)
            Text("New", color = Dim, fontSize = 14.sp, modifier = Modifier.clip(RoundedCornerShape(8.dp))
                .border(1.dp, Line, RoundedCornerShape(8.dp)).clickable { app.startFresh(c) }
                .padding(horizontal = 10.dp, vertical = 4.dp))
        }
        if (c.banner.isNotEmpty()) {
            val box = Modifier.fillMaxWidth().background(Color(0xFF33291A)).padding(horizontal = 14.dp, vertical = 8.dp)
            if (c.banner == DESK || c.banner == RECONNECTING) Text(c.banner, color = Color(0xFFE9C98A), fontSize = 14.sp, modifier = box)
            else ErrorText(c.banner, box, Color(0xFFE9C98A), 14.sp)
        }
        val folder = c.folder ?: c.path
        CompositionLocalProvider(LocalFolder provides folder, LocalOpenFile provides { app.openFile(it, folder) }) { Log(c, Modifier.weight(1f)) }
        // Claude is blocked until this is answered, so it takes the message box's place.
        c.question?.let { QuestionCard(app, c, it) } ?: Composer(app, c)
    }
}

@Composable
private fun Log(c: Chat, modifier: Modifier) {
    val list = rememberLazyListState()
    // Stay at the bottom while new text arrives, unless the reader has scrolled up.
    var stick by remember { mutableStateOf(true) }
    LaunchedEffect(list) {
        snapshotFlow { list.isScrollInProgress }.collect { scrolling -> if (!scrolling) stick = !list.canScrollForward }
    }
    val working = c.busy && c.question == null
    val count = c.entries.size + (if (c.partial.isNotEmpty()) 1 else 0) + (if (working) 1 else 0)
    LaunchedEffect(c.toEnd) { stick = true }
    LaunchedEffect(count, c.partial, c.toEnd) {
        if ((stick || !list.canScrollForward) && count > 0 && !list.isScrollInProgress) list.scrollToItem(count - 1, Int.MAX_VALUE)
    }
    LazyColumn(modifier.fillMaxWidth(), state = list,
        contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 14.dp, vertical = 12.dp)) {
        items(c.entries) { EntryView(it) }
        if (c.partial.isNotEmpty()) item { SelectionContainer { MdView(md(c.partial), typing = true) } }
        if (working) item {
            Row(Modifier.padding(bottom = 12.dp)) {
                Text("●", color = Accent, fontSize = 13.sp, modifier = Modifier.alpha(pulse()).padding(end = 6.dp))
                Text("Working", color = Dim, fontSize = 13.sp)
            }
        }
    }
}

@Composable
private fun EntryView(e: Entry) {
    when (e) {
        is Entry.User -> Box(Modifier.fillMaxWidth().padding(bottom = 12.dp), contentAlignment = Alignment.CenterEnd) {
            SelectionContainer {
                Text(spans(inline(e.text), false), color = Ink, fontSize = 16.sp, modifier = Modifier.padding(start = 40.dp)
                    .clip(RoundedCornerShape(14.dp, 14.dp, 4.dp, 14.dp)).background(UserBubble)
                    .padding(horizontal = 12.dp, vertical = 8.dp))
            }
        }
        is Entry.Text -> Column(Modifier.padding(top = 6.dp, bottom = 12.dp)) {
            SelectionContainer { MdView(e.blocks) }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically) {
                CopyButton(e.raw)
                // The voice name gives way (ellipsis) so Listen and its price always fit.
                VoiceButton(Modifier.weight(1f, fill = false))
                Spacer(Modifier.weight(0.001f))
                SpeakButton(e.raw)  // big and on the right, where a thumb reaches it
            }
            Speaker.price(e.raw)?.let {  // with the chosen voice
                Text("$it to read aloud", color = Dim, fontSize = 12.sp,
                    modifier = Modifier.align(Alignment.End).padding(top = 4.dp, end = 8.dp))
            }
            if (Speaker.current == e.raw) Speaker.error?.let {
                ErrorText(it, Modifier.padding(top = 4.dp), size = 13.sp)
            }
        }
        is Entry.Tool -> SelectionContainer {
            Text(buildAnnotatedString {
                withStyle(SpanStyle(color = Color(0xFFAAB0BB), fontWeight = FontWeight.SemiBold)) { append(e.name) }
                append(" "); append(e.detail)
            }, color = Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(bottom = 4.dp))
        }
        is Entry.Note -> if (e.err) ErrorText(e.text, Modifier.fillMaxWidth().padding(bottom = 12.dp), size = 13.sp)
        else SelectionContainer {
            Text(e.text, color = Dim, fontSize = 13.sp, textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth().padding(bottom = 12.dp))
        }
    }
}

/** Every error in the app: the text can be selected, and Copy takes all of it. */
@Composable
private fun ErrorText(text: String, modifier: Modifier = Modifier, color: Color = Err,
                      size: androidx.compose.ui.unit.TextUnit = 15.sp) {
    Column(modifier) {
        SelectionContainer { Text(text, color = color, fontSize = size) }
        CopyButton(text)
    }
}

/** Sits outside the SelectionContainer, so its label is never part of selected text. */
@Composable
private fun CopyButton(text: String) {
    val clipboard = LocalClipboardManager.current
    var copied by remember { mutableStateOf(false) }
    LaunchedEffect(copied) {
        if (copied) { delay(1500); copied = false }
    }
    Text(if (copied) "Copied" else "Copy", color = if (copied) Accent else Dim, fontSize = 13.sp,
        modifier = Modifier.padding(top = 8.dp).clip(RoundedCornerShape(8.dp)).border(1.dp, Line, RoundedCornerShape(8.dp))
            .clickable { clipboard.setText(AnnotatedString(text)); copied = true }
            .padding(horizontal = 10.dp, vertical = 6.dp))
}

/** Reads the reply out loud through the Mac (`Speaker`). Tap again to stop. */
@Composable
private fun SpeakButton(text: String) {
    val context = LocalContext.current
    LaunchedEffect(Unit) { Speaker.load(context) }  // for the price, even with no voice picker shown
    val mine = Speaker.current == text && Speaker.error == null
    val label = when {
        mine && Speaker.loading -> "Loading…"
        mine -> "Stop"
        else -> "Listen"
    }
    Text(if (mine) label else "▶  $label", color = if (mine) Ink else Color(0xFF111111), fontSize = 17.sp,
        fontWeight = FontWeight.SemiBold, maxLines = 1, softWrap = false,
        modifier = Modifier.padding(top = 8.dp).clip(RoundedCornerShape(22.dp))
            .background(if (mine) Color(0xFF3A3F49) else Color(0xFFFFD43B))
            .clickable { Speaker.toggle(text, context) }
            .padding(horizontal = 22.dp, vertical = 12.dp))
}

/** Which voice Listen uses. Hidden until the Mac has sent its list of voices. */
@Composable
private fun VoiceButton(modifier: Modifier = Modifier) {
    val context = LocalContext.current
    LaunchedEffect(Unit) { Speaker.load(context) }
    if (Speaker.voices.isEmpty()) return
    var open by remember { mutableStateOf(false) }
    Box(modifier) {
        Text("${Speaker.voice} ▾", color = Dim, fontSize = 13.sp, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.padding(top = 8.dp).clip(RoundedCornerShape(8.dp)).border(1.dp, Line, RoundedCornerShape(8.dp))
                .clickable { open = true }
                .padding(horizontal = 10.dp, vertical = 6.dp))
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            for (v in Speaker.voices) DropdownMenuItem(
                text = { Text((if (v == Speaker.voice) "✓ $v" else v) +
                    (Speaker.prices[v]?.let { "  ·  ${"%.1f".format(it).removeSuffix(".0")}¢ per 1,000 letters" } ?: "")) },
                onClick = { Speaker.choose(v, context); open = false })
        }
    }
}

@Composable
private fun MdView(blocks: List<Md>, typing: Boolean = false) {
    val body = TextStyle(color = Ink, fontSize = 16.sp, lineHeight = 23.sp)
    Column(Modifier.padding(bottom = if (typing) 12.dp else 0.dp)) {
        blocks.forEachIndexed { i, b ->
            val last = typing && i == blocks.lastIndex
            when (b) {
                Md.Gap -> Spacer(Modifier.height(9.dp))
                is Md.Heading -> Text(spans(b.spans, last), style = body.copy(fontWeight = FontWeight.Bold),
                    modifier = Modifier.padding(top = 8.dp, bottom = 3.dp))
                is Md.Item -> Row(Modifier.padding(start = (b.indent * 6).dp)) {
                    Text(b.bullet + " ", style = body)
                    Text(spans(b.spans, last), style = body)
                }
                is Md.Line -> Text(spans(b.spans, last), style = body)
                is Md.Image -> NetImage(b)
                is Md.Code -> Box(Modifier.padding(vertical = 8.dp).fillMaxWidth().clip(RoundedCornerShape(5.dp))
                    .background(CodeBg).horizontalScroll(rememberScrollState()).padding(horizontal = 10.dp, vertical = 9.dp)) {
                    Text(b.text, style = TextStyle(color = Ink, fontFamily = FontFamily.Monospace, fontSize = 13.sp, lineHeight = 18.sp),
                        softWrap = false)
                }
            }
        }
        if (typing && blocks.lastOrNull() is Md.Code) Text("▍", color = Accent, modifier = Modifier.alpha(pulse()))
    }
}

/** The project folder of the open chat, so ![..](relative/path) can be found on the Mac. */
val LocalFolder = compositionLocalOf<String?> { null }

/** Opens a file on the Mac that a link names. */
val LocalOpenFile = compositionLocalOf<(String) -> Unit> { {} }

private sealed interface Loaded {
    data object Wait : Loaded
    data class Got(val bmp: android.graphics.Bitmap) : Loaded
    data class Failed(val why: String) : Loaded
}

@OptIn(androidx.compose.foundation.ExperimentalFoundationApi::class)
@Composable
private fun NetImage(b: Md.Image) {
    val url = Api.imageUrl(b.src, LocalFolder.current)
    val state by produceState<Loaded>(Loaded.Wait, url) {
        value = try { Loaded.Got(Api.picture(url)) } catch (e: java.io.IOException) { Loaded.Failed(e.message ?: "failed") }
    }
    var big by remember { mutableStateOf(false) }
    var menu by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf<String?>(null) }  // a Download or Share
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val shape = RoundedCornerShape(8.dp)
    // Long-press menu, on the chat picture and on the full-screen one.
    fun act(what: String, job: suspend () -> String?) {
        menu = false
        scope.launch {
            val msg = try { job() } catch (e: Exception) {
                if (e is kotlinx.coroutines.CancellationException) throw e
                failed = "$what failed: ${e.message ?: e}"
                null
            }
            if (msg != null) android.widget.Toast.makeText(context, msg, android.widget.Toast.LENGTH_SHORT).show()
        }
    }
    val pictureMenu: @Composable () -> Unit = {
        DropdownMenu(menu, { menu = false }) {
            DropdownMenuItem({ Text("Download") }, onClick = {
                act("Download") { "Saved to Pictures/Couchly: " + Saver.download(context, b.src, url) }
            })
            DropdownMenuItem({ Text("Share") }, onClick = { act("Share") { Saver.share(context, b.src, url); null } })
        }
    }
    failed?.let {
        AlertDialog({ failed = null }, containerColor = Panel, text = { ErrorText(it) },
            confirmButton = { TextButton({ failed = null }) { Text("OK", color = Accent) } })
    }
    when (val s = state) {
        Loaded.Wait -> Box(Modifier.padding(vertical = 6.dp).fillMaxWidth().height(160.dp).clip(shape).background(Panel),
            contentAlignment = Alignment.Center) { Text(b.alt.ifEmpty { "Picture" }, color = Dim, fontSize = 13.sp) }
        is Loaded.Failed -> ErrorText("Picture not shown (${b.alt.ifEmpty { b.src }}): ${s.why}",
            Modifier.padding(vertical = 4.dp), size = 13.sp)
        is Loaded.Got -> {
            val img = remember(s.bmp) { s.bmp.asImageBitmap() }
            Box {
                Image(img, b.alt, contentScale = ContentScale.FillWidth,
                    modifier = Modifier.padding(vertical = 6.dp).fillMaxWidth().clip(shape)
                        .combinedClickable(onLongClick = { menu = true }) { big = true })
                if (!big) pictureMenu()
            }
            if (big) Dialog({ big = false }, DialogProperties(usePlatformDefaultWidth = false)) {
                ZoomBox(onTap = { big = false }, onLongPress = { menu = true }) {
                    Image(img, b.alt, contentScale = ContentScale.Fit, modifier = Modifier.fillMaxSize())
                    pictureMenu()
                }
            }
        }
    }
}

/** Full-screen black box whose content pinches to zoom (up to 8x), drags when zoomed,
 *  and double-taps between 1x and 2.5x. A single tap closes; a long press opens the menu. */
@Composable
private fun ZoomBox(onTap: () -> Unit, onLongPress: () -> Unit, content: @Composable () -> Unit) {
    var scale by remember { mutableFloatStateOf(1f) }
    var offset by remember { mutableStateOf(Offset.Zero) }
    var size by remember { mutableStateOf(IntSize.Zero) }
    // Keep the zoomed picture from being dragged off the screen.
    fun clamp(o: Offset, s: Float): Offset {
        val mx = size.width * (s - 1) / 2; val my = size.height * (s - 1) / 2
        return Offset(o.x.coerceIn(-mx, mx), o.y.coerceIn(-my, my))
    }
    Box(Modifier.fillMaxSize().background(Color.Black).onSizeChanged { size = it }
        .pointerInput(Unit) {
            detectTapGestures(onTap = { onTap() }, onLongPress = { onLongPress() }, onDoubleTap = { at ->
                if (scale > 1f) { scale = 1f; offset = Offset.Zero }
                else {
                    scale = 2.5f
                    val c = Offset(size.width / 2f, size.height / 2f)
                    offset = clamp((c - at) * 1.5f, scale)  // zoom in on the tapped spot
                }
            })
        }
        .pointerInput(Unit) {
            detectTransformGestures { centroid, pan, zoom, _ ->
                val s = (scale * zoom).coerceIn(1f, 8f)
                val c = Offset(size.width / 2f, size.height / 2f)
                // Zoom about the fingers: the point under them stays under them.
                val o = (offset + (centroid - c - offset) * (1 - s / scale)) + pan
                scale = s; offset = if (s == 1f) Offset.Zero else clamp(o, s)
            }
        },
        contentAlignment = Alignment.Center) {
        Box(Modifier.fillMaxSize().graphicsLayer {
            scaleX = scale; scaleY = scale; translationX = offset.x; translationY = offset.y
        }, contentAlignment = Alignment.Center) { content() }
    }
}

@Composable
private fun spans(spans: List<Span>, cursor: Boolean): AnnotatedString {
    val openFile = LocalOpenFile.current
    return styled(spans, cursor, openFile)
}

private fun styled(spans: List<Span>, cursor: Boolean, openFile: (String) -> Unit): AnnotatedString = buildAnnotatedString {
    val blue = TextLinkStyles(SpanStyle(color = Color(0xFF8AB4F8)))
    for (s in spans) when (s) {
        is Span.Plain -> append(s.text)
        is Span.Bold -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(s.text) }
        is Span.Mono -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace, fontSize = 13.sp, background = CodeBg)) { append(s.text) }
        is Span.Link -> withLink(if (isWeb(s.url)) LinkAnnotation.Url(s.url, blue)
            else LinkAnnotation.Clickable(s.url, blue) { openFile(s.url) }) { append(s.text) }
    }
    if (cursor) withStyle(SpanStyle(color = Accent)) { append("▍") }
}

@Composable
private fun Composer(app: App, c: Chat) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var menu by remember { mutableStateOf(false) }
    val browse = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris ->
        for (u in uris) app.attach(c, context.contentResolver, u)
    }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia()) { uris ->
        // Claude sees pictures directly; a video goes to the Mac as a file.
        val (videos, pictures) = uris.partition { context.contentResolver.getType(it)?.startsWith("video/") == true }
        for (u in videos) app.attach(c, context.contentResolver, u)
        scope.launch {
            for (u in pictures) {
                runCatching { withContext(Dispatchers.IO) { shrink(context.contentResolver, u) } }
                    .onSuccess { c.pics += it }
                    .onFailure { c.note("Could not read that picture: ${it.message}", err = true) }
            }
        }
    }
    val empty = c.input.isBlank() && c.pics.isEmpty() && c.files.isEmpty()
    val uploading = c.files.any { it.path == null }
    // While a reply is read out loud, an empty box's button stops the voice first.
    val reading = empty && Speaker.current != null && Speaker.error == null
    val stop = reading || c.busy && empty
    Column(Modifier.fillMaxWidth().background(Panel)) {
        HorizontalDivider(color = Line)
        Column(Modifier.padding(horizontal = 10.dp, vertical = 8.dp)) {
            if (c.pics.isNotEmpty()) Row(Modifier.padding(bottom = 8.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                for (p in c.pics) Image(p.thumb, "Remove picture", contentScale = ContentScale.Crop,
                    modifier = Modifier.size(56.dp).clip(RoundedCornerShape(8.dp)).clickable { c.pics.remove(p) })
            }
            for (f in c.files) Row(Modifier.padding(bottom = 8.dp).fillMaxWidth().clip(RoundedCornerShape(8.dp)).background(Bg)
                .padding(start = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(f.name, color = if (f.path == null) Dim else Ink, fontSize = 14.sp, maxLines = 1,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                if (f.path == null) Text(f.progress, color = Accent, fontSize = 14.sp, modifier = Modifier.padding(start = 8.dp))
                Text("✕", color = Dim, fontSize = 16.sp, modifier = Modifier
                    .clickable { f.job?.cancel(); c.files.remove(f) }.padding(horizontal = 12.dp, vertical = 8.dp))
            }
            Row(verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Box {
                    Text("＋", fontSize = 24.sp, color = Dim, modifier = Modifier.clickable { menu = true }
                        .padding(start = 6.dp, end = 6.dp, bottom = 6.dp))
                    DropdownMenu(menu, { menu = false }) {
                        DropdownMenuItem({ Text("Photo or video") }, onClick = {
                            menu = false
                            pick.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo))
                        })
                        DropdownMenuItem({ Text("File") }, onClick = { menu = false; browse.launch(arrayOf("*/*")) })
                    }
                }
                // Enter adds a line; the button sends, as on the web page.
                Field(c.input, { c.input = it }, "Message ${c.who}",
                    Modifier.weight(1f).heightIn(max = (LocalConfiguration.current.screenHeightDp * .4f).dp), round = 16)
                Text(if (stop) "Stop" else "Send", color = if (stop) Ink else Color(0xFF111111), fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.alpha(if ((c.sending || uploading) && !reading) .5f else 1f).clip(RoundedCornerShape(16.dp))
                        .background(if (stop) Color(0xFF3A3F49) else Color(0xFF3DDC63))
                        .clickable(enabled = reading || !c.sending && !uploading) { if (reading) Speaker.stop() else app.send(c) }.padding(horizontal = 16.dp, vertical = 9.dp))
            }
        }
    }
}

/**
 * Claude's AskUserQuestion, one question at a time. A tap on a single-choice option moves on
 * at once; multi-choice and typed answers move on with Next. After the last question the card
 * closes straight away (App.answer tells the server in the background).
 */
@Composable
private fun QuestionCard(app: App, c: Chat, q: Question) {
    val picked = remember(q.qid) { q.items.map { mutableStateListOf<String>() } }
    val other = remember(q.qid) { q.items.map { mutableStateOf("") } }
    var page by remember(q.qid) { mutableIntStateOf(0) }
    val item = q.items[page]
    val last = page == q.items.lastIndex
    fun text(i: Int) = Question.answer(picked[i], other[i].value)
    val ready = text(page).isNotEmpty()
    fun next() {
        if (text(page).isEmpty()) return
        if (!last) page++
        else app.answer(c, q, q.items.indices.associate { q.items[it].question to text(it) })
    }
    val shape = RoundedCornerShape(10.dp)
    val pill = RoundedCornerShape(16.dp)
    Column(Modifier.fillMaxWidth().background(Panel)) {
        HorizontalDivider(color = Accent)
        // weight: the button row gets its space first, so Send stays above the keyboard and this part scrolls.
        Column(Modifier.weight(1f, fill = false).heightIn(max = (LocalConfiguration.current.screenHeightDp * .6f).dp)
            .verticalScroll(rememberScrollState()).padding(horizontal = 12.dp, vertical = 10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (item.header.isNotEmpty()) Text(item.header.uppercase(), color = Accent, fontSize = 11.sp,
                    fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                else Spacer(Modifier.weight(1f))
                if (q.items.size > 1) Text("${page + 1} of ${q.items.size}", color = Dim, fontSize = 12.sp)
            }
            SelectionContainer {
                Text(item.question, color = Ink, fontSize = 16.sp, lineHeight = 22.sp, modifier = Modifier.padding(top = 2.dp, bottom = 8.dp))
            }
            if (item.multi) Text("Pick any", color = Dim, fontSize = 12.sp, modifier = Modifier.padding(bottom = 6.dp))
            for (o in item.options) {
                val on = o.label in picked[page]
                Column(Modifier.padding(bottom = 6.dp).fillMaxWidth().clip(shape)
                    .background(if (on) Color(0xFF3A2A23) else Bg).border(1.dp, if (on) Accent else Line, shape)
                    .clickable {
                        if (item.multi) { if (on) picked[page].remove(o.label) else picked[page].add(o.label) }
                        else { picked[page].clear(); picked[page].add(o.label); other[page].value = ""; next() }
                    }.padding(horizontal = 12.dp, vertical = 9.dp)) {
                    Text((if (item.multi) (if (on) "☑ " else "☐ ") else "") + o.label, color = Ink, fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold)
                    if (o.description.isNotEmpty()) Text(o.description, color = Dim, fontSize = 13.sp, lineHeight = 18.sp)
                }
            }
            key(page) {  // a fresh box per question, so typed text stays with its question
                Field(other[page].value, {
                    other[page].value = it
                    if (!item.multi && it.isNotBlank()) picked[page].clear()
                }, "Other…", Modifier.fillMaxWidth(), round = 10)
            }
        }
        Row(Modifier.fillMaxWidth().padding(start = 12.dp, end = 12.dp, bottom = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("Skip", color = Dim, fontSize = 15.sp, modifier = Modifier.clip(pill).border(1.dp, Line, pill)
                .clickable { app.answer(c, q, null) }.padding(horizontal = 16.dp, vertical = 9.dp))
            Spacer(Modifier.weight(1f))
            if (page > 0) Text("Back", color = Ink, fontSize = 15.sp, modifier = Modifier.clip(pill).border(1.dp, Line, pill)
                .clickable { page-- }.padding(horizontal = 16.dp, vertical = 9.dp))
            // A single-choice tap already moves on; the button is for typed and multi-choice answers.
            if (item.multi || other[page].value.isNotBlank()) Text(if (last) "Send" else "Next", color = Color(0xFF111111),
                fontWeight = FontWeight.SemiBold, modifier = Modifier.alpha(if (ready) 1f else .4f).clip(pill).background(Accent)
                    .clickable(enabled = ready) { next() }.padding(horizontal = 16.dp, vertical = 9.dp))
        }
    }
}

// ---- pieces

@Composable
private fun Header(content: @Composable androidx.compose.foundation.layout.RowScope.() -> Unit) {
    Column {
        Row(Modifier.fillMaxWidth().background(Panel).padding(horizontal = 14.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp), content = content)
        HorizontalDivider(color = Line)
    }
}

@Composable
private fun Field(value: String, onChange: (String) -> Unit, hint: String, modifier: Modifier = Modifier,
                  singleLine: Boolean = false, round: Int = 8, focus: FocusRequester? = null, onDone: (() -> Unit)? = null,
                  clearable: Boolean = false) {
    BasicTextField(value, onChange, singleLine = singleLine,
        textStyle = TextStyle(color = Ink, fontSize = 16.sp), cursorBrush = SolidColor(Accent),
        keyboardOptions = if (singleLine) KeyboardOptions(capitalization = KeyboardCapitalization.None, autoCorrectEnabled = false,
            imeAction = ImeAction.Done) else KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
        keyboardActions = KeyboardActions(onDone = { onDone?.invoke() }),
        modifier = modifier.then(if (focus != null) Modifier.focusRequester(focus) else Modifier),
        decorationBox = { inner ->
            Row(Modifier.clip(RoundedCornerShape(round.dp)).background(Bg).border(1.dp, Line, RoundedCornerShape(round.dp))
                .padding(start = 12.dp, end = if (clearable) 4.dp else 12.dp), verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f).padding(vertical = 8.dp)) {
                    if (value.isEmpty()) Text(hint, color = Dim, fontSize = 16.sp)
                    inner()
                }
                // ✕ at the right end clears the field; shown only when there is text.
                if (clearable && value.isNotEmpty()) {
                    Text("✕", color = Dim, fontSize = 16.sp,
                        modifier = Modifier.clickable { onChange("") }.padding(horizontal = 8.dp, vertical = 6.dp))
                }
            }
        })
}

@Composable
private fun AskDialog(app: App, a: Ask) {
    var typed by remember(a) { mutableStateOf(a.start) }
    val focus = remember { FocusRequester() }
    fun yes() { app.ask = null; a.then(typed.trim()) }
    AlertDialog(
        onDismissRequest = { app.ask = null },
        containerColor = Panel,
        text = {
            Column {
                if (a.error) ErrorText(a.text, color = Ink, size = 16.sp) else Text(a.text, color = Ink, fontSize = 16.sp)
                if (a.typed) {
                    Spacer(Modifier.height(16.dp))
                    Field(typed, { typed = it }, "", Modifier.fillMaxWidth().widthIn(min = 200.dp), singleLine = true,
                        clearable = true, focus = focus, onDone = ::yes)
                    LaunchedEffect(Unit) { focus.requestFocus() }
                }
            }
        },
        confirmButton = { TextButton(::yes) { Text(a.yes, color = Accent, fontWeight = FontWeight.SemiBold) } },
        dismissButton = a.no?.let { no -> { TextButton({ app.ask = null }) { Text(no, color = Dim) } } },
    )
}

@Composable
private fun pulse(): Float = rememberInfiniteTransition(label = "pulse")
    .animateFloat(1f, .55f, infiniteRepeatable(tween(600), RepeatMode.Reverse), label = "pulse").value
