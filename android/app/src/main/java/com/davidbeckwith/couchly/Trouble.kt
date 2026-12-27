package com.davidbeckwith.couchly

import java.io.IOException
import java.net.SocketException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import javax.net.ssl.SSLException

/**
 * The Mac could not be reached or used. The message says in plain words what is wrong and what to do,
 * then the technical part on a line of its own, for pasting to whoever helps.
 * `address`: a wrong address could be the cause, so the app offers to change it.
 */
class Trouble(what: String, detail: String, val address: Boolean = false, cause: Throwable? = null) :
    IOException("$what\n\nDetails: $detail", cause)

/** An error status. `said` is the server's own error text, or null when the answer was not from Couchly. */
fun trouble(code: Int, said: String?, base: String): IOException {
    val detail = "HTTP $code from $base"
    return when {
        code == 403 && said == "not allowed" -> Trouble("Your Mac refused this phone. Sign in to Tailscale on the " +
            "phone with the same account as on the Mac.", detail)
        !said.isNullOrEmpty() -> IOException(said)
        // `tailscale serve` answers these itself when nothing listens behind it.
        code in 502..504 -> Trouble("Your Mac is on, but the Couchly server on it is not answering. It may be " +
            "restarting, so give it a minute. If this stays, run install.py on the Mac again.", detail)
        code == 404 -> Trouble("Something answered, but it is not a current Couchly server. Check the address, " +
            "or update Couchly on the Mac.", detail, address = true)
        else -> Trouble("The Couchly server on your Mac ran into a problem.", detail)
    }
}

/** A reply that is not what Couchly sends. */
fun unreadable(base: String) = Trouble("Something answered, but it does not look like Couchly. Check the address.",
    "unreadable reply from $base", address = true)

/** A connection that failed, in plain words. Anything already explained stays as it is. */
fun trouble(e: IOException, base: String): IOException {
    val detail = "${e.javaClass.simpleName}: ${e.message} ($base)"
    return when (e) {
        is Trouble -> e
        is UnknownHostException -> Trouble("The phone cannot find your Mac. Check that Tailscale is connected on " +
            "this phone and that the address is right.", detail, address = true, cause = e)
        is SocketTimeoutException -> Trouble("Your Mac did not answer in time. It may be asleep or off, or " +
            "Tailscale may be off on the Mac or the phone.", detail, cause = e)
        is SSLException -> Trouble("The secure connection to your Mac failed. Check the address, and that Tailscale " +
            "is connected on this phone.", detail, address = true, cause = e)
        is SocketException -> Trouble("The phone could not connect to your Mac, or the connection broke off. Check " +
            "that the Mac is on and Tailscale is connected on both.", detail, address = true, cause = e)
        else -> e
    }
}
