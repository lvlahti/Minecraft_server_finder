package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.flag;
import static io.github.lvlahti.finderbridge.BridgeHttp.number;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.util.UUID;
import java.util.regex.Pattern;
import org.bukkit.Difficulty;
import org.bukkit.GameRule;
import org.bukkit.GameMode;
import org.bukkit.OfflinePlayer;
import org.bukkit.Server;
import org.bukkit.World;

final class ServerControls {
    private static final Pattern JAVA_USERNAME = Pattern.compile("[A-Za-z0-9_]{1,16}");

    private ServerControls() {
    }

    static JsonObject read(Server server) {
        var ticks = server.getServerTickManager();
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("tickRate", ticks.getTickRate());
        result.addProperty("frozen", ticks.isFrozen());
        result.addProperty("defaultGameMode", server.getDefaultGameMode().name());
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
