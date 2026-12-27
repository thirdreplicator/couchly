package com.davidbeckwith.couchly

import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class RowsTest {
    @Test
    fun readsRowsFromOldAndNewServers() {
        val rows = Row.parse(JSONArray("""[{"path":"/p/a","name":"a","color":null,"state":"desk"},
            {"path":"/w/a-b","name":"b","color":"#112233","worktree":true,"state":"phone","news":"done",
             "newsAgents":["codex"],"needs":true,"tree":{"dirty":3,"ahead":2,"merged":false}}]"""))
        assertEquals("", rows[0].news)
        assertNull(rows[0].tree)
        assertEquals(listOf("codex"), rows[1].newsAgents)
        assertEquals("3 changed · 2 to land", rows[1].tree!!.label)
    }

    @Test
    fun givesEachAgentItsOwnRow() {
        val rows = Row.parse(JSONArray("""[{"path":"/p/a","name":"a","color":null,"state":"busy","agents":["codex"],"needs":true,
            "sessions":[{"agent":"codex","state":"busy","news":"","needs":false},{"agent":"agy","state":"","news":"done","needs":true}]},
            {"path":"/p/b","name":"b","color":null,"state":"desk","sessions":[{"agent":"claude","state":"desk","news":"","needs":false}]},
            {"path":"/p/c","name":"c","color":null,"state":"","sessions":[]}]"""))
        assertEquals(listOf("a", "Codex", "Antigravity", "b", "c"), rows.map { it.name })
        assertEquals(listOf("", "busy", "", "desk", ""), rows.map { it.state })
        assertEquals(listOf("claude", "codex", "agy", "claude", "claude"), rows.map { it.agent })
        assertEquals("done", rows[2].news)
        assertEquals(listOf("a", "Antigravity"), needsYou(rows).map { it.name })
    }

    @Test
    fun needsYouKeepsTheWorktreeAboveItsAgent() {
        val a = Row("a", "a", null, emptyList(), false, "")
        val w = Row("w", "w", null, emptyList(), true, "")
        assertEquals(listOf("a", "w", "Codex"),
            needsYou(listOf(a, w, w.copy(name = "Codex", agent = "codex", needs = true))).map { it.name })
    }

    @Test
    fun treeLabels() {
        assertEquals("merged", Tree(0, 0, true).label)
        assertEquals("1 changed", Tree(1, 0, true).label)
        assertEquals("", Tree(0, 0, false).label)
    }

    @Test
    fun needsYouKeepsTheProjectAboveItsWorktree() {
        fun r(p: String, wt: Boolean, needs: Boolean) = Row(p, p, null, emptyList(), wt, "", needs = needs)
        val rows = listOf(r("a", false, false), r("a1", true, true), r("a2", true, true), r("a3", true, false),
            r("b", false, false), r("c", false, true), r("c1", true, true))
        assertEquals(listOf("a", "a1", "a2", "c", "c1"), needsYou(rows).map { it.path })
    }

    @Test
    fun splitsADiffIntoFiles() {
        val files = parseDiff("""diff --git a/x y.txt b/x y.txt
index 1..2 100644
--- a/x y.txt
+++ b/x y.txt
@@ -1,2 +1,2 @@
 same
--- was a comment
+++ now
\ No newline at end of file
diff --git a/gone.txt b/gone.txt
deleted file mode 100644
--- a/gone.txt
+++ /dev/null
@@ -1 +0,0 @@
-bye
diff --git a/p.png b/p.png
Binary files a/p.png and b/p.png differ
""")
        assertEquals(listOf("x y.txt", "gone.txt", "p.png"), files.map { it.name })
        assertEquals(listOf(1, 0, 0), files.map { it.added })
        assertEquals(listOf(1, 1, 0), files.map { it.removed })
        assertEquals(1, files[2].lines.size)
        assertEquals(0, parseDiff("").size)
    }
}
