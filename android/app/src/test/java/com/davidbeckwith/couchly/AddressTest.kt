package com.davidbeckwith.couchly

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AddressTest {
    @Test
    fun addsHttps() = assertEquals("https://my-mac.tail1234.ts.net", macAddress(" My-Mac.tail1234.ts.net/ "))

    @Test
    fun keepsThePort() = assertEquals("https://my-mac.tail1234.ts.net:8443", macAddress("https://my-mac.tail1234.ts.net:8443"))

    @Test
    fun refusesTheRest() {
        for (t in listOf("", "http://my-mac.tail1234.ts.net", "https://a b", "https://mac/path", "https://me@mac", "ftp://mac"))
            assertNull(t, macAddress(t))
    }

    @Test
    fun emulator() = assertEquals("http://10.0.2.2:8399", macAddress("http://10.0.2.2:8399"))
}
