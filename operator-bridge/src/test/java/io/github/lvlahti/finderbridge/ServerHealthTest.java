package io.github.lvlahti.finderbridge;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

import java.util.Set;
import org.junit.jupiter.api.Test;

final class ServerHealthTest {
    @Test
    void showsLatestTaggedPluginWarningsWithoutExposingLogContents() {
        String log = """
                [12:35:10] [Server thread/WARN]: [AuthMe] Older entry
                [12:35:11] [Server thread/INFO]: [AuthMe] Ordinary output
                [12:35:12] [Server thread/ERROR]: [chat] Untrusted logger name
                [12:35:13] [Server thread/ERROR]: [AuthMe] Credential text must stay in the log
                """;
        var rows = ServerHealth.recentEvents(log, false, Set.of("AuthMe"));
        assertEquals(2, rows.size());
        assertEquals("12:35:13", rows.get(0).getAsJsonObject().get("time").getAsString());
        assertEquals("ERROR", rows.get(0).getAsJsonObject().get("level").getAsString());
        assertFalse(rows.toString().contains("Credential"));
        assertEquals(1, ServerHealth.recentEvents(log, true, Set.of("AuthMe")).size());
    }
}
