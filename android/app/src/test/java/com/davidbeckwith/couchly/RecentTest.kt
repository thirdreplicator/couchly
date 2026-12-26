package com.davidbeckwith.couchly

import org.json.JSONArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class RecentTest {
    @Test
    fun twoAgentsInOneFolderAreTwoRows() {
        val row = """{"path":"/p/web","name":"web","color":null,"t":5,"section":"day","goal":"Fix it","state":"done","where":"desk","agent":"""
        val rows = Work.parse(JSONArray("""[$row"claude"},$row"codex"}]"""))
        assertEquals(listOf("claude", "codex"), rows.map { it.agent })
        assertNull(rows[0].color)
        assertEquals("Fix it", rows[1].goal)
    }

    @Test
    fun saysHowLongAgo() {
        val min = 60_000L
        assertEquals("now", ago(1000, 0))  // the Mac's clock may be a little ahead
        assertEquals("59 min ago", ago(0, 59 * min))
        assertEquals("47 hr ago", ago(0, 47 * 60 * min + min))
        assertEquals("2 days ago", ago(0, 48 * 60 * min))
    }
}
