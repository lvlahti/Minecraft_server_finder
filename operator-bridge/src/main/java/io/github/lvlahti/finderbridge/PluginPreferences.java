package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import org.bukkit.configuration.InvalidConfigurationException;
import org.bukkit.configuration.file.YamlConfiguration;
import org.bukkit.plugin.Plugin;
import org.bukkit.plugin.java.JavaPlugin;

/** Reads and edits only the configuration keys exposed in the operator panel. */
final class PluginPreferences {
    private static final String MINIMUM = "settings.security.minPasswordLength";
    private static final String MAXIMUM = "settings.security.passwordMaxLength";
    private static final String REGISTRATIONS = "settings.restrictions.maxRegPerIp";
    private static final String REGISTRATION_ENABLED = "settings.registration.enabled";
    private static final String JAIL_ONLINE = "jail-online-time";
    private static final String TELEPORT_DELAY = "teleport-delay";

    private PluginPreferences() {}

    static JsonObject authMe(Plugin plugin, JsonObject change) {
        return edit(plugin, change, true);
    }

    static JsonObject essentials(Plugin plugin, JsonObject change) {
        return edit(plugin, change, false);
    }

    private static JsonObject edit(Plugin plugin, JsonObject change, boolean auth) {
        Path path = plugin.getDataFolder().toPath().resolve("config.yml");
        var config = new YamlConfiguration();
        config.options().parseComments(true);
        try {
            String original = Files.readString(path);
            config.loadFromString(original);
            if (change != null) {
                if (auth) {
                    int min = BridgeHttp.integer(change, "minPassword", 1, Integer.MAX_VALUE);
                    int max = BridgeHttp.integer(change, "maxPassword", min, Integer.MAX_VALUE);
                    int registrations = BridgeHttp.integer(change, "registrationsPerIp", 0, Integer.MAX_VALUE);
                    boolean registrationEnabled = BridgeHttp.flag(change, "registrationEnabled");
                    config.set(MINIMUM, min);
                    config.set(MAXIMUM, max);
                    config.set(REGISTRATIONS, registrations);
                    config.set(REGISTRATION_ENABLED, registrationEnabled);
                } else {
                    boolean online = BridgeHttp.flag(change, "jailOnlineTime");
                    double delay = BridgeHttp.number(change, "teleportDelay");
                    if (delay < 0 || delay > Integer.MAX_VALUE) {
                        throw new BridgeHttp.Failure(400);
                    }
                    config.set(JAIL_ONLINE, online);
                    config.set(TELEPORT_DELAY, delay);
                }
                String label = auth ? "authme" : "essentials";
                var command = plugin instanceof JavaPlugin javaPlugin ? javaPlugin.getCommand(label) : null;
                if (command == null || command.getPlugin() != plugin) {
                    throw new BridgeHttp.Failure(503, "plugin-reload");
                }
                BridgeData.writeText(path, config.saveToString());
                boolean applied;
                try {
                    applied = command.execute(plugin.getServer().getConsoleSender(), label, new String[]{"reload"});
                } catch (RuntimeException error) {
                    applied = false;
                }
                if (!applied) {
                    BridgeData.writeText(path, original);
                    throw new BridgeHttp.Failure(503, "plugin-reload");
                }
            }
            var result = new JsonObject();
            if (auth) {
                result.addProperty("minPassword", config.getInt(MINIMUM, 5));
                result.addProperty("maxPassword", config.getInt(MAXIMUM, 30));
                result.addProperty("registrationsPerIp", config.getInt(REGISTRATIONS, 1));
                result.addProperty("registrationEnabled", config.getBoolean(REGISTRATION_ENABLED, true));
            } else {
                result.addProperty("jailOnlineTime", config.getBoolean(JAIL_ONLINE));
                result.addProperty("teleportDelay", config.getDouble(TELEPORT_DELAY));
            }
            return result;
        } catch (IOException | InvalidConfigurationException error) {
            throw new BridgeHttp.Failure(503, "plugin-config");
        }
    }
}
