package com.davidbeckwith.couchly

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SaverTest {
    private fun bytes(vararg v: Int) = ByteArray(v.size) { v[it].toByte() }

    @Test fun typeFromFirstBytes() {
        assertEquals("image/png" to "png", pictureType(bytes(0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A)))
        assertEquals("image/jpeg" to "jpg", pictureType(bytes(0xFF, 0xD8, 0xFF, 0xE0)))
        assertEquals("image/gif" to "gif", pictureType("GIF89a".toByteArray()))
        assertEquals("image/webp" to "webp", pictureType("RIFF\u0000\u0000\u0000\u0000WEBPVP8 ".toByteArray()))
    }

    @Test fun notAPicture() {
        assertNull(pictureType("{\"error\":\"not found\"}".toByteArray()))
        assertNull(pictureType(bytes(0x89, 0x50)))  // too short
        assertNull(pictureType("RIFF\u0000\u0000\u0000\u0000WAVE".toByteArray()))
    }

    @Test fun nameFromPathOrUrl() {
        assertEquals("guest-pass-gift-tag.png", pictureName("/tmp/gp/codex/guest-pass-gift-tag.png", "png"))
        assertEquals("photo.jpg", pictureName("https://example.com/a/photo.jpeg?w=800#top", "jpg"))
        // The extension follows the real file type, not the name.
        assertEquals("shot.png", pictureName("file:///Users/x/shot.jpg", "png"))
        assertEquals("My-Pic-1.png", pictureName("My Pic (1).png", "png"))
        assertEquals("example.png", pictureName("https://example.com/", "png"))
        assertEquals("picture.png", pictureName("", "png"))
    }
}
