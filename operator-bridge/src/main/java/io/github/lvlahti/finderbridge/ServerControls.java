package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.flag;
import static io.github.lvlahti.finderbridge.BridgeHttp.number;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import org.bukkit.Difficulty;
import org.bukkit.GameRule;
import org.bukkit.Server;
import org.bukkit.World;

final class ServerControls {
    private ServerControls() {
    }

    static JsonObject read(Server server) {
        var ticks = server.getServerTickManager();
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("tickRate", ticks.getTickRate());
        result.addProperty("frozen", ticks.isFrozen());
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
            case "pvp", "weather", "difficulty", "time", "keep-inventory" -> worldSetting(server, setting, request);
            default -> throw new BridgeHttp.Failure(400);
        }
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
