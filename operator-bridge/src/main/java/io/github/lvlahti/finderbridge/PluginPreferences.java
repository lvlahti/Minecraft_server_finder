package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Set;
import java.util.function.BiConsumer;
import java.util.function.Function;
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
    private static final String JAIL_RELEASE = "teleport-when-freed";
    private static final Set<String> JAIL_DESTINATIONS = Set.of("back", "spawn", "off");
    private static final String TELEPORT_DELAY = "teleport-delay";
    private static final String LOGIN_TIMEOUT = "settings.restrictions.loginTimeout";
    private static final String REGISTER_TIMEOUT = "settings.restrictions.registerTimeout";
    private static final String SHARED_TIMEOUT = "settings.restrictions.timeout";
    private static final String PRIMARY_GROUP = "primary-group-calculation";
    private static final Set<String> PRIMARY_POLICIES = Set.of("stored", "parents-by-weight", "all-parents-by-weight");

    private PluginPreferences() {}

    static JsonObject authMe(Plugin plugin, JsonObject change) {
        boolean split = splitTimeouts(plugin);
        return edit(plugin, change, "authme", "reload", (config, update) -> {
            int min = BridgeHttp.integer(update, "minPassword", 1, Integer.MAX_VALUE);
            config.set(MINIMUM, min);
            config.set(MAXIMUM, BridgeHttp.integer(update, "maxPassword", min, Integer.MAX_VALUE));
            config.set(REGISTRATIONS, BridgeHttp.integer(update, "registrationsPerIp", 0, Integer.MAX_VALUE));
            config.set(REGISTRATION_ENABLED, BridgeHttp.flag(update, "registrationEnabled"));
            if (update.has("loginTimeout")) {
                config.set(split ? LOGIN_TIMEOUT : SHARED_TIMEOUT,
                        BridgeHttp.integer(update, "loginTimeout", 0, Integer.MAX_VALUE));
            }
            if (split && update.has("registerTimeout")) {
                config.set(REGISTER_TIMEOUT, BridgeHttp.integer(update, "registerTimeout", 0, Integer.MAX_VALUE));
            }
        }, config -> {
            var result = new JsonObject();
            result.addProperty("minPassword", config.getInt(MINIMUM, 5));
            result.addProperty("maxPassword", config.getInt(MAXIMUM, 30));
            result.addProperty("registrationsPerIp", config.getInt(REGISTRATIONS, 1));
            result.addProperty("registrationEnabled", config.getBoolean(REGISTRATION_ENABLED, true));
            result.addProperty("loginTimeout", config.getInt(split ? LOGIN_TIMEOUT : SHARED_TIMEOUT, 30));
            if (split) result.addProperty("registerTimeout", config.getInt(REGISTER_TIMEOUT, 30));
            return result;
        });
    }

    private static boolean splitTimeouts(Plugin plugin) {
        try {
            plugin.getClass().getClassLoader().loadClass("fr.xephi.authme.settings.properties.RestrictionSettings")
                    .getField("REGISTER_TIMEOUT");
            return true;
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            return false;
        }
    }

    static JsonObject essentials(Plugin plugin, JsonObject change) {
        return edit(plugin, change, "essentials", "reload", (config, update) -> {
            config.set(JAIL_ONLINE, BridgeHttp.flag(update, "jailOnlineTime"));
            double delay = BridgeHttp.number(update, "teleportDelay");
            if (delay < 0 || delay > Integer.MAX_VALUE) {
                throw new BridgeHttp.Failure(400);
            }
            config.set(TELEPORT_DELAY, delay);
            if (update.has("jailRelease")) {
                String release = BridgeHttp.text(update, "jailRelease", 8);
                if (!JAIL_DESTINATIONS.contains(release)) throw new BridgeHttp.Failure(400);
                config.set(JAIL_RELEASE, release);
            }
        }, config -> {
            var result = new JsonObject();
            result.addProperty("jailOnlineTime", config.getBoolean(JAIL_ONLINE));
            result.addProperty("teleportDelay", config.getDouble(TELEPORT_DELAY));
            String release = config.getString(JAIL_RELEASE, "back");
            result.addProperty("jailRelease", JAIL_DESTINATIONS.contains(release) ? release : "back");
            return result;
        });
    }

    static JsonObject luckPerms(Plugin plugin, JsonObject change) {
        return edit(plugin, change, "luckperms", "reloadconfig", (config, update) -> {
            String policy = BridgeHttp.text(update, "primaryGroup", 24);
            String server = BridgeHttp.text(update, "server", 64);
            if (!PRIMARY_POLICIES.contains(policy) || !server.matches("[A-Za-z0-9_.-]{1,64}")) {
                throw new BridgeHttp.Failure(400);
            }
            config.set(PRIMARY_GROUP, policy);
            config.set("server", server);
            config.set("include-global", BridgeHttp.flag(update, "includeGlobal"));
            config.set("include-global-world", BridgeHttp.flag(update, "includeGlobalWorld"));
            config.set("apply-global-groups", BridgeHttp.flag(update, "applyGlobalGroups"));
            config.set("apply-global-world-groups", BridgeHttp.flag(update, "applyGlobalWorldGroups"));
        }, config -> {
            var result = new JsonObject();
            result.addProperty("server", config.getString("server", "global"));
            result.addProperty("primaryGroup", config.getString(PRIMARY_GROUP, "parents-by-weight"));
            result.addProperty("includeGlobal", config.getBoolean("include-global", true));
            result.addProperty("includeGlobalWorld", config.getBoolean("include-global-world", true));
            result.addProperty("applyGlobalGroups", config.getBoolean("apply-global-groups", true));
            result.addProperty("applyGlobalWorldGroups", config.getBoolean("apply-global-world-groups", true));
            return result;
        });
    }

    private static JsonObject edit(Plugin plugin, JsonObject change, String label, String reload,
                                   BiConsumer<YamlConfiguration, JsonObject> write,
                                   Function<YamlConfiguration, JsonObject> read) {
        Path path = plugin.getDataFolder().toPath().resolve("config.yml");
        var config = new YamlConfiguration();
        config.options().parseComments(true);
        try {
            String original = Files.readString(path);
            config.loadFromString(original);
            if (change != null) {
                write.accept(config, change);
                var command = plugin instanceof JavaPlugin javaPlugin ? javaPlugin.getCommand(label) : null;
                if (command == null || command.getPlugin() != plugin) {
                    throw new BridgeHttp.Failure(503, "plugin-reload");
                }
                BridgeData.writeText(path, config.saveToString());
                boolean applied;
                try {
                    applied = command.execute(plugin.getServer().getConsoleSender(), label, new String[]{reload});
                } catch (RuntimeException error) {
                    applied = false;
                }
                if (!applied) {
                    BridgeData.writeText(path, original);
                    throw new BridgeHttp.Failure(503, "plugin-reload");
                }
            }
            return read.apply(config);
        } catch (IOException | InvalidConfigurationException error) {
            throw new BridgeHttp.Failure(503, "plugin-config");
        }
    }
}
