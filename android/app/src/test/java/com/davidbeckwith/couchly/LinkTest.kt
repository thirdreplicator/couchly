package com.davidbeckwith.couchly

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LinkTest {
    @Test
    fun readsTheFolder() = assertEquals("/Users/you/.worktrees/shop-user profiles",
        linkPath("couchly://open?path=%2FUsers%2Fyou%2F.worktrees%2Fshop-user%20profiles&agent=codex"))

    @Test
    fun otherLinksAreIgnored() {
        assertNull(linkPath("https://open?path=/x"))
        assertNull(linkPath("couchly://other?path=/x"))
        assertNull(linkPath("couchly://open?agent=claude"))
    }

    @Test
    fun onlyPlainAbsoluteFolders() {
        assertNull(linkPath("couchly://open?path=Projects/x"))
        assertNull(linkPath("couchly://open?path=/Users/you/../etc"))
    }
}
