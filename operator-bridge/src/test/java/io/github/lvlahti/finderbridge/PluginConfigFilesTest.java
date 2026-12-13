package io.github.lvlahti.finderbridge;

import com.google.gson.JsonParser;
import java.util.List;
import org.bukkit.configuration.file.YamlConfiguration;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class PluginConfigFilesTest {
    @Test
    void readsCommentsForTheExactSetting() throws Exception {
        var yaml = new YamlConfiguration();
        yaml.options().parseComments(true);
        yaml.loadFromString("""
                commands:
                  # Minimum wait in seconds.
                  cooldown: 30 # Applies after a successful change.
                  undocumented: true
                """);
        assertEquals("Minimum wait in seconds.\nApplies after a successful change.",
                PluginConfigFiles.helpFor(yaml, "commands.cooldown"));
        assertEquals("", PluginConfigFiles.helpFor(yaml, "commands.undocumented"));
    }

    @Test
    void rejectsCredentialsAndStructuredObjects() {
        assertFalse(PluginConfigFiles.editable("api.mineskinAPIKey", "private"));
        assertFalse(PluginConfigFiles.editable("redis.url", "redis://user:secret@example.org/2"));
        assertFalse(PluginConfigFiles.editable("webhook", "https://example.org/?token=private"));
        assertFalse(PluginConfigFiles.editable("messages", List.of(java.util.Map.of("token", "private"))));
        assertTrue(PluginConfigFiles.editable("storage.defaultSkins.list", List.of("lobby")));
    }

    @Test
    void preservesScalarAndListTypes() {
        assertEquals(24, PluginConfigFiles.checkedValue(30, JsonParser.parseString("24")));
        assertEquals(List.of("default"), PluginConfigFiles.checkedValue(
                List.of("lobby"), JsonParser.parseString("[\"default\"]")));
        assertThrows(BridgeHttp.Failure.class,
                () -> PluginConfigFiles.checkedValue(false, JsonParser.parseString("\"true\"")));
        assertThrows(BridgeHttp.Failure.class,
                () -> PluginConfigFiles.checkedValue(30, JsonParser.parseString("24.5")));
    }
}
