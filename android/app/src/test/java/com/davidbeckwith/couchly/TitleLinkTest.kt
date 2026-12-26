package com.davidbeckwith.couchly

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class TitleLinkTest {
    @Test
    fun addsHttps() {
        assertEquals("https://shop.example/admin", webAddress(" shop.example/admin "))
        assertEquals("https://localhost:3000", webAddress("localhost:3000"))
    }

    @Test
    fun keepsFullAddresses() {
        assertEquals("http://100.1.2.3:8080/x?a=b#c", webAddress("http://100.1.2.3:8080/x?a=b#c"))
        assertEquals("HTTPS://Example.com", webAddress("HTTPS://Example.com"))
    }

    @Test
    fun emptyMeansNone() = assertEquals("", webAddress("  "))

    @Test
    fun onlyWebAddresses() {
        assertNull(webAddress("file:///etc/passwd"))
        assertNull(webAddress("intent://x"))
        assertNull(webAddress("two words"))
        assertNull(webAddress("https://"))
    }
}
