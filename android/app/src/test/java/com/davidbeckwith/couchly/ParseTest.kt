package com.davidbeckwith.couchly

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ParseTest {
    @Test fun fenceDropsLanguageLine() {
        // The empty piece after the closing fence is a gap, as on the web page.
        assertEquals(listOf(Md.Line(listOf(Span.Plain("Run:"))), Md.Code("ls -la\npwd"), Md.Gap),
            md("Run:\n```sh\nls -la\npwd\n```"))
    }

    @Test fun headingsItemsAndGaps() {
        assertEquals(listOf(
            Md.Heading(listOf(Span.Plain("Plan"))),
            Md.Gap,
            Md.Item(0, "•", listOf(Span.Plain("one"))),
            Md.Item(2, "2.", listOf(Span.Plain("two"))),
        ), md("## Plan\n\n- one\n  2. two"))
    }

    @Test fun inlineCodeBoldAndLinks() {
        assertEquals(listOf(Span.Plain("see "), Span.Mono("a.py"), Span.Plain(", "), Span.Bold("now"),
            Span.Plain(" at "), Span.Link("docs", "https://x.io/a")),
            inline("see `a.py`, **now** at [docs](https://x.io/a)"))
    }

    @Test fun notALinkWithoutHttp() {
        assertEquals(listOf(Span.Plain("[a](file.md)")), inline("[a](file.md)"))
    }

    @Test fun bareAddressesAreLinksWithoutTrailingPunctuation() {
        val u = "https://sciencebased.news/p-0d09fdce/covid-cancer-7/"
        assertEquals(listOf(Span.Plain("Live at "), Span.Link(u, u), Span.Plain(".")), inline("Live at $u."))
        assertEquals(listOf(Span.Plain("("), Span.Link("https://x.io/a?b=1", "https://x.io/a?b=1"), Span.Plain(")")),
            inline("(https://x.io/a?b=1)"))
    }

    @Test fun markdownLinkIsNotLinkedTwice() {
        assertEquals(listOf(Span.Link("docs", "https://x.io")), inline("[docs](https://x.io)"))
    }

    @Test fun imagesGetTheirOwnRow() {
        assertEquals(listOf(
            Md.Line(listOf(Span.Plain("Here:"))),
            Md.Image("chart", "/Users/you/out/chart.png"),
            Md.Line(listOf(Span.Plain("done"))),
        ), md("Here: ![chart](/Users/you/out/chart.png) done"))
        assertEquals(listOf(Md.Image("", "https://x.io/a.jpg")), md("![](https://x.io/a.jpg)"))
    }

    @Test fun askEventBecomesAQuestion() {
        // The shape server.py emits: Claude's AskUserQuestion input plus the control request id.
        val q = Question.parse(org.json.JSONObject("""{"kind": "ask", "qid": "r1", "questions": [
            {"question": "Which color?", "header": "Color", "multiSelect": false,
             "options": [{"label": "Red", "description": "warm"}, {"label": "Blue"}]},
            {"question": "Which sizes?", "header": "Size", "multiSelect": true, "options": []}]}"""))!!
        assertEquals("r1", q.qid)
        assertEquals(Question.Item("Which color?", "Color", false,
            listOf(Question.Option("Red", "warm"), Question.Option("Blue", ""))), q.items[0])
        assertEquals(true, q.items[1].multi)
        assertNull(Question.parse(org.json.JSONObject("""{"kind": "ask", "qid": "r2", "questions": []}""")))
    }

    @Test fun answersJoinLikeClaudeCode() {
        assertEquals("Red, Blue", Question.answer(listOf("Red", "Blue"), ""))
        assertEquals("Red, also green", Question.answer(listOf("Red"), "  also green "))
        assertEquals("", Question.answer(emptyList(), " "))
    }

    @Test fun sseEventsPingsAndIds() {
        val s = Sse()
        assertNull(s.feed(": ping"))
        assertNull(s.feed(""))  // a ping alone is not an event
        assertNull(s.feed("id: 7"))
        assertNull(s.feed("""data: {"kind": "text"}"""))
        assertEquals(7L to """{"kind": "text"}""", s.feed(""))
        assertNull(s.feed("""data: {"kind": "partial"}"""))
        assertEquals(null to """{"kind": "partial"}""", s.feed(""))  // partials carry no id
    }
}
