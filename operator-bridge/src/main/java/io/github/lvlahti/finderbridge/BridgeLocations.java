package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import org.bukkit.Location;
import org.bukkit.Server;
import org.bukkit.World;

final class BridgeLocations {
    private BridgeLocations() {}

    static World world(Server server, JsonObject request) {
        var id = BridgeHttp.uuid(BridgeHttp.text(request, "world", 36), 400);
        World world = server.getWorld(id);
        if (world == null) {
            throw new BridgeHttp.Failure(404, "world-unavailable");
        }
        return world;
    }

    static Location read(Server server, JsonObject request) {
        return new Location(world(server, request), coordinate(request, "x"), coordinate(request, "y"),
                coordinate(request, "z"),
                request.has("yaw") ? (float) coordinate(request, "yaw") : 0,
                request.has("pitch") ? (float) coordinate(request, "pitch") : 0);
    }

    static double coordinate(JsonObject request, String field) {
        double value = BridgeHttp.number(request, field);
        if (Math.abs(value) > 29_999_984) {
            throw new BridgeHttp.Failure(400);
        }
        return value;
    }

    static JsonObject describe(Location point) {
        JsonObject row = new JsonObject();
        if (point != null && point.isWorldLoaded() && point.getWorld() != null) {
            row.addProperty("world", point.getWorld().getUID().toString());
            row.addProperty("worldName", point.getWorld().getName());
            row.addProperty("x", point.getX());
            row.addProperty("y", point.getY());
            row.addProperty("z", point.getZ());
            row.addProperty("yaw", point.getYaw());
            row.addProperty("pitch", point.getPitch());
        }
        return row;
    }
}
