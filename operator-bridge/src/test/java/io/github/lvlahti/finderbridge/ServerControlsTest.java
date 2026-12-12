package io.github.lvlahti.finderbridge;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class ServerControlsTest {
    @Test
    void updatesOnlyTheRequestedStartupProperty() throws Exception {
        String source = "# comment\r\nonline-mode = true\r\nmax-players=20\r\nmotd=Example\r\n";
        assertEquals(source.replace("online-mode = true", "online-mode=false"),
                ServerControls.withProperty(source, "online-mode", "false"));
        assertEquals(source + "view-distance=12\r\n",
                ServerControls.withProperty(source, "view-distance", "12"));
    }
}
