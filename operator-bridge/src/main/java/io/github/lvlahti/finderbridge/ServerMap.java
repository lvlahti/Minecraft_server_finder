package io.github.lvlahti.finderbridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import org.bukkit.HeightMap;
import org.bukkit.Server;

final class ServerMap {
    static final int COLUMNS = 40;
    static final int ROWS = 28;
    private static final int WORLD_LIMIT = 29_999_984;

    private ServerMap() {}

    static JsonObject read(Server server, EssentialsAccess essentials, JsonObject request) {
        var result = new JsonObject();
        result.addProperty("protocol", 1);
        String action = BridgeHttp.text(request, "action", 24);
        if (action.equals("map-worlds")) {
            var worlds = new JsonArray();
            for (var world : server.getWorlds()) worlds.add(BridgeLocations.describe(world.getSpawnLocation()));
            result.add("worlds", worlds);
            return result;
        }

        var world = BridgeLocations.world(server, request);
        if (action.equals("map-markers")) {
            var markers = new JsonArray();
            add(markers, BridgeLocations.describe(world.getSpawnLocation()), "spawn", "Spawn");
            for (var player : world.getPlayers()) {
                var point = BridgeLocations.describe(player.getLocation());
                point.addProperty("uuid", player.getUniqueId().toString());
                add(markers, point, "player", player.getName());
            }
            if (essentials != null && essentials.enabled()) {
                var locations = essentials.mapLocations();
                for (String kind : new String[]{"warp", "jail"}) {
                    for (var value : locations.getAsJsonArray(kind + "s")) {
                        var point = value.getAsJsonObject();
                        if (point.has("world") && point.get("world").getAsString().equals(world.getUID().toString())) {
                            add(markers, point, kind, point.get("name").getAsString());
                        }
                    }
                }
            }
            result.add("markers", markers);
            if (request.has("follow")) {
                var id = BridgeHttp.uuid(BridgeHttp.text(request, "follow", 36), 400);
                var player = server.getPlayer(id);
                if (player != null && player.isOnline()) {
                    var point = BridgeLocations.describe(player.getLocation());
                    point.addProperty("uuid", id.toString());
                    point.addProperty("type", "player");
                    point.addProperty("name", player.getName());
                    result.add("followed", point);
                }
            }
            return result;
        }

        int x = BridgeHttp.integer(request, "x", -WORLD_LIMIT, WORLD_LIMIT);
        int z = BridgeHttp.integer(request, "z", -WORLD_LIMIT, WORLD_LIMIT);
        int step = BridgeHttp.integer(request, "step", 1, 128);
        if (Integer.bitCount(step) != 1) throw new BridgeHttp.Failure(400);
        var colors = new JsonArray();
        for (int row = 0; row < ROWS; row++) {
            int bz = z + row * step + step / 2;
            int previousHeight = Integer.MIN_VALUE;
            for (int column = 0; column < COLUMNS; column++) {
                int bx = x + column * step + step / 2;
                if (Math.abs(bx) > WORLD_LIMIT || Math.abs(bz) > WORLD_LIMIT || !world.isChunkLoaded(bx >> 4, bz >> 4)) {
                    colors.add(JsonNull.INSTANCE);
                    previousHeight = Integer.MIN_VALUE;
                    continue;
                }
                int height = world.getHighestBlockYAt(bx, bz, HeightMap.MOTION_BLOCKING);
                var block = world.getBlockAt(bx, height, bz);
                if (block.isEmpty()) {
                    colors.add(JsonNull.INSTANCE);
                    previousHeight = Integer.MIN_VALUE;
                    continue;
                }
                int color = block.getBlockData().getMapColor().asRGB();
                double light = previousHeight == Integer.MIN_VALUE ? 1 : height > previousHeight ? 1.13 : height < previousHeight ? .82 : 1;
                colors.add(shade(color, light));
                previousHeight = height;
            }
        }
        result.add("colors", colors);
        return result;
    }

    static int shade(int rgb, double light) {
        return channel(rgb >> 16, light) << 16 | channel(rgb >> 8, light) << 8 | channel(rgb, light);
    }

    private static int channel(int color, double light) {
        return Math.min(255, (int) ((color & 255) * light));
    }

    private static void add(JsonArray markers, JsonObject point, String type, String name) {
        point.addProperty("type", type);
        point.addProperty("name", name);
        markers.add(point);
    }
}

