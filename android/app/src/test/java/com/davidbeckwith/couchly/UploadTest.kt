package com.davidbeckwith.couchly

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Test

class UploadTest {
    @Test fun piecesRebuildTheFile() {
        val data = ByteArray(25) { it.toByte() }
        // A stream that hands out 3 bytes at a time, as file apps on the phone may.
        val s = object : java.io.ByteArrayInputStream(data) {
            override fun read(b: ByteArray, off: Int, len: Int) = super.read(b, off, minOf(len, 3))
        }
        val got = generateSequence { s.piece(10).takeIf { it.isNotEmpty() } }.toList()
        assertEquals(listOf(10, 10, 5), got.map { it.size })
        assertArrayEquals(data, got.reduce { a, b -> a + b })
    }

    @Test fun messageNamesTheFiles() {
        assertEquals("look\nAttached file: /tmp/a.mp4", withFiles("look", listOf("/tmp/a.mp4")))
        assertEquals("Attached file: /tmp/a.mp4", withFiles("", listOf("/tmp/a.mp4")))
        assertEquals("hi", withFiles("hi", emptyList()))
    }
}
