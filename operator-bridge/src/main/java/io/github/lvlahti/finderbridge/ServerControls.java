package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.flag;
import static io.github.lvlahti.finderbridge.BridgeHttp.number;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.io.StringReader;
import java.net.URI;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Properties;
import java.util.List;
import java.util.UUID;
import java.util.regex.Pattern;
import java.util.regex.Matcher;
import org.bukkit.Difficulty;
import org.bukkit.GameRule;
import org.bukkit.GameMode;
import org.bukkit.OfflinePlayer;
import org.bukkit.Server;
import org.bukkit.World;

final class ServerControls {
    private static final Pattern JAVA_USERNAME = Pattern.compile("[A-Za-z0-9_]{1,16}");
    private static final Path SERVER_PROPERTIES = Path.of("server.properties").toAbsolutePath();
    private record StartupProperty(String key, String fallback, String choices, int min, int max) {}
    private static final List<StartupProperty> PROPERTIES = List.of(
            new StartupProperty("spawn-protection", "16", "", 0, Integer.MAX_VALUE),
            new StartupProperty("simulation-distance", "10", "", 3, 32),
            new StartupProperty("allow-flight", "false", "true,false", 0, 0),
            new StartupProperty("hardcore", "false", "true,false", 0, 0),
            new StartupProperty("force-gamemode", "false", "true,false", 0, 0),
            new StartupProperty("difficulty", "easy", "peaceful,easy,normal,hard", 0, 0),
            new StartupProperty("gamemode", "survival", "survival,creative,adventure,spectator", 0, 0),
            new StartupProperty("enforce-whitelist", "false", "true,false", 0, 0),
            new StartupProperty("enforce-secure-profile", "true", "true,false", 0, 0),
            new StartupProperty("player-idle-timeout", "0", "", 0, Integer.MAX_VALUE),
            new StartupProperty("max-world-size", "29999984", "", 1, 29999984),
            new StartupProperty("enable-status", "true", "true,false", 0, 0),
            new StartupProperty("hide-online-players", "false", "true,false", 0, 0),
            new StartupProperty("entity-broadcast-range-percentage", "100", "", 10, 1000),
            new StartupProperty("rate-limit", "0", "", 0, Integer.MAX_VALUE),
            new StartupProperty("require-resource-pack", "false", "true,false", 0, 0),
            new StartupProperty("resource-pack", "", "@url", 0, 0),
            new StartupProperty("resource-pack-sha1", "", "@sha1", 0, 0),
            new StartupProperty("pause-when-empty-seconds", "-1", "", -1, Integer.MAX_VALUE),
            new StartupProperty("network-compression-threshold", "256", "", -1, Integer.MAX_VALUE),
            new StartupProperty("server-port", "25565", "", 1, 65535));

    private ServerControls() {
    }

    static JsonObject read(Server server) {
        var ticks = server.getServerTickManager();
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("tickRate", ticks.getTickRate());
        result.addProperty("frozen", ticks.isFrozen());
        result.addProperty("defaultGameMode", server.getDefaultGameMode().name());
        addStartupSettings(server, result);
        result.addProperty("whitelistEnabled", server.hasWhitelist());
        JsonArray allowed = new JsonArray();
        for (OfflinePlayer player : server.getWhitelistedPlayers()) {
            JsonObject row = new JsonObject();
            row.addProperty("uuid", player.getUniqueId().toString());
            row.addProperty("name", player.getName());
            allowed.add(row);
        }
        result.add("whitelistedPlayers", allowed);
        JsonArray worlds = new JsonArray();
        for (World world : server.getWorlds()) {
            JsonObject row = new JsonObject();
            row.addProperty("uuid", world.getUID().toString());
            row.addProperty("name", world.getName());
            row.addProperty("pvp", world.getPVP());
            row.addProperty("weather", world.hasStorm() ? (world.isThundering() ? "thunder" : "rain") : "clear");
            row.addProperty("difficulty", world.getDifficulty().name());
            row.addProperty("time", world.getTime());
            row.addProperty("keepInventory", Boolean.TRUE.equals(world.getGameRuleValue(GameRule.KEEP_INVENTORY)));
            row.add("spawn", BridgeLocations.describe(world.getSpawnLocation()));
            worlds.add(row);
        }
        result.add("worlds", worlds);
        return result;
    }

    static void apply(Server server, JsonObject request) {
        String setting = text(request, "setting", 24);
        switch (setting) {
            case "freeze-ticks" -> server.getServerTickManager().setFrozen(flag(request, "value"));
            case "tick-rate" -> {
                double value = number(request, "value");
                if (value < 1 || value > 10_000) {
                    throw new BridgeHttp.Failure(400);
                }
                server.getServerTickManager().setTickRate((float) value);
            }
            case "whitelist-enabled" -> {
                boolean enabled = flag(request, "value");
                server.setWhitelist(enabled);
                if (server.hasWhitelist() != enabled) {
                    throw new BridgeHttp.Failure(409);
                }
            }
            case "whitelist-add" -> addWhitelisted(server, text(request, "value", 16));
            case "whitelist-remove" -> removeWhitelisted(server, BridgeHttp.uuid(text(request, "value", 36), 400));
            case "allow-cracked" -> {
                if (server.getServerConfig().isProxyEnabled()) throw new BridgeHttp.Failure(409);
                writeProperty("online-mode", Boolean.toString(!flag(request, "value")));
            }
            case "view-distance" -> writeProperty(setting, Integer.toString(BridgeHttp.integer(request, "value", 3, 32)));
            case "max-players" -> writeProperty(setting, Integer.toString(BridgeHttp.integer(request, "value", 1, Integer.MAX_VALUE)));
            case "startup-property" -> {
                String key = text(request, "key", 50);
                var property = PROPERTIES.stream().filter(entry -> entry.key().equals(key)).findFirst()
                        .orElseThrow(() -> new BridgeHttp.Failure(400));
                String value = text(request, "value", property.choices().equals("@url") ? 2048 : 40);
                if (property.choices().equals("@url")) {
                    if (!value.isEmpty()) {
                        try {
                            URI url = URI.create(value);
                            if (!("https".equalsIgnoreCase(url.getScheme()) || "http".equalsIgnoreCase(url.getScheme()))
                                    || url.getHost() == null || url.getUserInfo() != null) throw new IllegalArgumentException();
                        } catch (IllegalArgumentException invalid) {
                            throw new BridgeHttp.Failure(400);
                        }
                    }
                } else if (property.choices().equals("@sha1")) {
                    if (!value.isEmpty() && !value.matches("[a-fA-F0-9]{40}")) throw new BridgeHttp.Failure(400);
                } else if (!property.choices().isEmpty()) {
                    if (!List.of(property.choices().split(",")).contains(value)) throw new BridgeHttp.Failure(400);
                } else {
                    try {
                        int parsed = Integer.parseInt(value);
                        if (parsed < property.min() || parsed > property.max()) throw new BridgeHttp.Failure(400);
                        value = Integer.toString(parsed);
                    } catch (NumberFormatException invalid) {
                        throw new BridgeHttp.Failure(400);
                    }
                }
                writeProperty(key, value);
            }
            case "default-game-mode" -> {
                try {
                    server.setDefaultGameMode(GameMode.valueOf(text(request, "value", 12)));
                } catch (IllegalArgumentException invalid) {
                    throw new BridgeHttp.Failure(400);
                }
            }
            case "world-spawn" -> {
                var location = BridgeLocations.read(server, request);
                if (!location.getWorld().setSpawnLocation(location)) {
                    throw new BridgeHttp.Failure(409);
                }
            }
            case "pvp", "weather", "difficulty", "time", "keep-inventory" -> worldSetting(server, setting, request);
            default -> throw new BridgeHttp.Failure(400);
        }
    }

    private static Properties readProperties(String contents) throws IOException {
        Properties properties = new Properties();
        properties.load(new StringReader(contents));
        return properties;
    }

    private static void addStartupSettings(Server server, JsonObject result) {
        try {
            if (!Files.isRegularFile(SERVER_PROPERTIES, java.nio.file.LinkOption.NOFOLLOW_LINKS)
                    || !Files.isWritable(SERVER_PROPERTIES)) return;
            Properties settings = readProperties(Files.readString(SERVER_PROPERTIES));
            JsonArray startupProperties = new JsonArray();
            for (var property : PROPERTIES) {
                JsonObject row = new JsonObject();
                row.addProperty("key", property.key());
                row.addProperty("value", settings.getProperty(property.key(), property.fallback()));
                row.addProperty("choices", property.choices());
                row.addProperty("min", property.min());
                row.addProperty("max", property.max());
                startupProperties.add(row);
            }
            result.add("startupProperties", startupProperties);
            int view = Integer.parseInt(settings.getProperty("view-distance", Integer.toString(server.getViewDistance())));
            int max = Integer.parseInt(settings.getProperty("max-players", Integer.toString(server.getMaxPlayers())));
            if (view >= 3 && view <= 32) result.addProperty("configuredViewDistance", view);
            if (max >= 1) result.addProperty("configuredMaxPlayers", max);
            result.addProperty("liveViewDistance", server.getViewDistance());
            result.addProperty("liveMaxPlayers", server.getMaxPlayers());
            if (!server.getServerConfig().isProxyEnabled()) {
                result.addProperty("allowCracked", !Boolean.parseBoolean(settings.getProperty("online-mode", "true")));
                result.addProperty("liveAllowCracked", !server.getOnlineMode());
            }
        } catch (IOException | IllegalArgumentException ignored) {
            // Leave unsupported startup controls disabled while live controls remain available.
        }
    }

    private static void writeProperty(String key, String value) {
        try {
            if (!Files.isRegularFile(SERVER_PROPERTIES, java.nio.file.LinkOption.NOFOLLOW_LINKS)
                    || !Files.isWritable(SERVER_PROPERTIES)) throw new IOException("Server properties unavailable");
            String original = Files.readString(SERVER_PROPERTIES);
            String updated = withProperty(original, key, value);
            if (!updated.equals(original)) BridgeData.writeText(SERVER_PROPERTIES, updated);
        } catch (IOException | IllegalArgumentException failure) {
            throw new BridgeHttp.Failure(422);
        }
    }

    static String withProperty(String source, String key, String value) throws IOException {
        Properties before = readProperties(source);
        var line = Pattern.compile("(?m)^[ \\t]*" + Pattern.quote(key) + "(?:[ \\t]*[=:][ \\t]*|[ \\t]+)[^\\r\\n]*");
        var matcher = line.matcher(source);
        String updated;
        if (matcher.find()) {
            updated = matcher.replaceAll(Matcher.quoteReplacement(key + "=" + value));
        } else {
            String newline = source.contains("\r\n") ? "\r\n" : "\n";
            updated = source + (source.endsWith("\n") || source.isEmpty() ? "" : newline) + key + "=" + value + newline;
        }
        before.setProperty(key, value);
        if (!before.equals(readProperties(updated))) throw new IOException("Unsupported properties layout");
        return updated;
    }

    private static boolean hasWhitelistedName(Server server, String name) {
        return server.getWhitelistedPlayers().stream().anyMatch(player -> name.equalsIgnoreCase(player.getName()));
    }

    private static void addWhitelisted(Server server, String name) {
        if (!JAVA_USERNAME.matcher(name).matches()) {
            throw new BridgeHttp.Failure(400);
        }
        if (!hasWhitelistedName(server, name)) {
            // Use Minecraft's own profile resolution, including players who have yet to join.
            server.dispatchCommand(server.getConsoleSender(), "minecraft:whitelist add " + name);
            if (!hasWhitelistedName(server, name)) {
                throw new BridgeHttp.Failure(422);
            }
        }
    }

    private static void removeWhitelisted(Server server, UUID id) {
        for (OfflinePlayer player : server.getWhitelistedPlayers()) {
            if (id.equals(player.getUniqueId())) {
                player.setWhitelisted(false);
                return;
            }
        }
        throw new BridgeHttp.Failure(404);
    }

    private static void worldSetting(Server server, String setting, JsonObject request) {
        World world = server.getWorld(BridgeHttp.uuid(text(request, "world", 36), 400));
        if (world == null) {
            throw new BridgeHttp.Failure(404);
        }
        switch (setting) {
            case "pvp" -> world.setPVP(flag(request, "value"));
            case "weather" -> {
                String weather = text(request, "value", 7);
                switch (weather) {
                    case "clear", "rain", "thunder" -> {
                        world.setStorm(!weather.equals("clear"));
                        world.setThundering(weather.equals("thunder"));
                    }
                    default -> throw new BridgeHttp.Failure(400);
                }
            }
            case "difficulty" -> {
                try {
                    world.setDifficulty(Difficulty.valueOf(text(request, "value", 8)));
                } catch (IllegalArgumentException invalid) {
                    throw new BridgeHttp.Failure(400);
                }
            }
            case "time" -> {
                double time = number(request, "value");
                if (time != (long) time || time < 0 || time >= 24_000) {
                    throw new BridgeHttp.Failure(400);
                }
                world.setTime((long) time);
            }
            case "keep-inventory" -> world.setGameRule(GameRule.KEEP_INVENTORY, flag(request, "value"));
            default -> throw new BridgeHttp.Failure(400);
        }
    }
}
