package com.davidbeckwith.couchly

// The same small slice of Markdown the web page drew: code fences, headings,
// list items, and `code`, **bold** and [links](https://… or a file on the Mac) inside a line. On top of that:
// bare https:// addresses are links, and ![alt](src) is an image on its own row.

sealed interface Md {
    data object Gap : Md
    data class Heading(val spans: List<Span>) : Md
    data class Item(val indent: Int, val bullet: String, val spans: List<Span>) : Md
    data class Line(val spans: List<Span>) : Md
    data class Code(val text: String) : Md
    data class Image(val alt: String, val src: String) : Md
}

sealed interface Span {
    val text: String
    data class Plain(override val text: String) : Span
    data class Bold(override val text: String) : Span
    data class Mono(override val text: String) : Span
    data class Link(override val text: String, val url: String) : Span
}

private val HEADING = Regex("""^#{1,4}\s+(.*)""")
private val ITEM = Regex("""^(\s*)([-*]|\d+\.)\s+(.*)""")
private val INLINE = Regex("""`([^`\n]+)`|\*\*([^*\n]+)\*\*|\[([^\]\n]+)\]\((?:(""" +
    """https?:[^)\s]+|file://[^)\s]+|""" +
    """(?![A-Za-z][\w+.-]*:(?!\d))[^)\s<>#]*[./][^)\s<>]*""" +  // a path: has a . or /, and no scheme
    """)|<([^>\n]+)>)\)|""" +
    """(https?://[^\s<>()\[\]"']*[^\s<>()\[\]"'.,;:!?])""")  // a bare address, less trailing punctuation
private val IMAGE = Regex("""!\[([^\]\n]*)\]\(<?([^)\s>]+)>?\)""")

fun md(text: String): List<Md> = text.split("```").flatMapIndexed { i, part ->
    if (i % 2 == 1) {
        val nl = part.indexOf('\n')  // the fence's first line names the language
        listOf(Md.Code((if (nl < 0) part else part.substring(nl + 1)).removeSuffix("\n")))
    } else {
        part.trim().split('\n').flatMap(::images).map { l ->
            if (l is Md) return@map l
            l as String
            val h = HEADING.find(l)
            val m = ITEM.find(l)
            when {
                l.isBlank() -> Md.Gap
                h != null -> Md.Heading(inline(h.groupValues[1]))
                m != null -> Md.Item(m.groupValues[1].length,
                    if (m.groupValues[2].length > 1) m.groupValues[2] else "•", inline(m.groupValues[3]))
                else -> Md.Line(inline(l))
            }
        }
    }
}

/** A line with images in it, cut into text pieces (String) and Md.Image rows. */
private fun images(l: String): List<Any> {
    if (IMAGE.find(l) == null) return listOf(l)
    val out = mutableListOf<Any>()
    var at = 0
    for (m in IMAGE.findAll(l)) {
        l.substring(at, m.range.first).trim().takeIf { it.isNotEmpty() }?.let { out += it }
        out += Md.Image(m.groupValues[1], m.groupValues[2])
        at = m.range.last + 1
    }
    l.substring(at).trim().takeIf { it.isNotEmpty() }?.let { out += it }
    return out
}

/** Whether a link goes to the web; every other one is a file on the Mac. */
fun isWeb(url: String) = url.startsWith("https:") || url.startsWith("http:")

/** The line a file link points at (a.py:12, a.py#L12-L20), or null. */
fun linkLine(target: String): Int? = Regex("""(?:#L|:)(\d+)(?:[:-]L?\d+)?$""").find(target)?.groupValues?.get(1)?.toIntOrNull()

fun inline(s: String): List<Span> {
    val out = mutableListOf<Span>()
    var at = 0
    for (m in INLINE.findAll(s)) {
        if (m.range.first > at) out += Span.Plain(s.substring(at, m.range.first))
        val g = m.groupValues
        when {
            g[1].isNotEmpty() -> Span.Mono(g[1])
            // Bold text can hold a link or code.
            g[2].isNotEmpty() -> { out += inline(g[2]).map { if (it is Span.Plain) Span.Bold(it.text) else it }; null }
            g[3].isNotEmpty() -> Span.Link(g[3].removeSurrounding("`"), g[4].ifEmpty { g[5] })
            else -> Span.Link(g[6], g[6])
        }?.let { out += it }
        at = m.range.last + 1
    }
    if (at < s.length) out += Span.Plain(s.substring(at))
    return out
}
