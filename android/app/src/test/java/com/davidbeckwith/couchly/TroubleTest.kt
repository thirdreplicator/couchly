package com.davidbeckwith.couchly

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException
import java.net.ConnectException
import java.net.UnknownHostException

class TroubleTest {
    private val mac = "https://my-mac.tail1234.ts.net"

    @Test
    fun serverDownIsNotTheAddress() {
        val t = trouble(502, null, mac) as Trouble
        assertTrue(t.message!!.startsWith("Your Mac is on, but the Couchly server on it is not answering."))
        assertTrue(t.message!!.endsWith("Details: HTTP 502 from $mac"))
        assertFalse(t.address)
    }

    @Test
    fun theServersOwnWordsStay() {
        assertEquals("no such folder", trouble(400, "no such folder", mac).message)
        assertEquals("no audio", trouble(502, "no audio", mac).message)
    }

    @Test
    fun refusedPhone() = assertTrue(trouble(403, "not allowed", mac).message!!.startsWith("Your Mac refused this phone."))

    @Test
    fun connections() {
        val lost = trouble(UnknownHostException("no such host"), mac) as Trouble
        assertTrue(lost.address)
        assertTrue(lost.message!!.contains("UnknownHostException: no such host ($mac)"))
        assertTrue(trouble(ConnectException("refused"), mac) is Trouble)
        assertSame(lost, trouble(lost, mac))
        val plain = IOException("other")
        assertSame(plain, trouble(plain, mac))
    }
}
