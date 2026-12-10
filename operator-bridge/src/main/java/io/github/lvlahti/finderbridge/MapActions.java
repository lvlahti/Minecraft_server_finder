package io.github.lvlahti.finderbridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.UUID;
import org.bukkit.HeightMap;
import org.bukkit.Location;
import org.bukkit.Material;
import org.bukkit.Server;
import org.bukkit.World;
import org.bukkit.block.Block;

final class MapActions {
    private static final Set<Material> HAZARDS = Set.of(Material.CACTUS, Material.MAGMA_BLOCK,
            Material.CAMPFIRE, Material.SOUL_CAMPFIRE, Material.FIRE, Material.SOUL_FIRE,
            Material.POWDER_SNOW, Material.SWEET_BERRY_BUSH, Material.WITHER_ROSE,
            Material.POINTED_DRIPSTONE, Material.NETHER_PORTAL, Material.END_PORTAL);

    private MapActions() {}

    static Location destination(World world, JsonObject request) {
        double x = BridgeLocations.coordinate(request, "x");
        double z = BridgeLocations.coordinate(request, "z");
        int blockX = (int) Math.floor(x), blockZ = (int) Math.floor(z);
        if (!world.isChunkLoaded(blockX >> 4, blockZ >> 4)) throw new BridgeHttp.Failure(409, "map-chunk-unavailable");
        double y = request.has("y") ? BridgeLocations.coordinate(request, "y") : surfaceY(world, blockX, blockZ);
        if (y < world.getMinHeight() || y >= world.getMaxHeight() - 1) throw new BridgeHttp.Failure(409, "map-height");
        var target = new Location(world, x, y, z);
        if (!world.getWorldBorder().isInside(target)) throw new BridgeHttp.Failure(409, "map-border");
        return target;
    }

    static int surfaceY(World world, int x, int z) {
        int top = Math.min(world.getMaxHeight() - 2, world.getHighestBlockYAt(x, z, HeightMap.MOTION_BLOCKING_NO_LEAVES) + 1);
        if (world.getEnvironment() == World.Environment.NETHER) top = Math.min(top, world.getLogicalHeight() - 1);
        for (int y = top; y >= Math.max(world.getMinHeight() + 1, top - 24); y--) {
            Block support = world.getBlockAt(x, y - 1, z);
            if (support.getType().isSolid() && !HAZARDS.contains(support.getType())
                    && clear(world.getBlockAt(x, y, z)) && clear(world.getBlockAt(x, y + 1, z))) return y;
        }
        throw new BridgeHttp.Failure(409, "map-no-surface");
    }

    private static boolean clear(Block block) {
        return block.isPassable() && !block.isLiquid() && !HAZARDS.contains(block.getType());
    }

    static Set<UUID> players(JsonObject request) {
        var value = request.get("players");
        if (value == null || !value.isJsonArray() || value.getAsJsonArray().isEmpty() || value.getAsJsonArray().size() > 40) {
            throw new BridgeHttp.Failure(400);
        }
        var result = new LinkedHashSet<UUID>();
        for (var row : value.getAsJsonArray()) {
            if (!row.isJsonPrimitive() || !row.getAsJsonPrimitive().isString()) throw new BridgeHttp.Failure(400);
            result.add(BridgeHttp.uuid(row.getAsString(), 400));
        }
        return result;
    }

    static JsonObject teleport(Server server, Location destination, Set<UUID> ids) {
        var results = new JsonArray();
        for (UUID id : ids) {
            var row = new JsonObject();
            row.addProperty("uuid", id.toString());
            var player = server.getPlayer(id);
            if (player == null || !player.isOnline()) {
                row.addProperty("status", "offline");
            } else {
                Location target = destination.clone();
                var current = player.getLocation();
                target.setYaw(current.getYaw());
                target.setPitch(current.getPitch());
                if (!player.teleport(target)) {
                    row.addProperty("status", "blocked");
                } else {
                    Location actual = player.getLocation();
                    boolean arrived = target.getWorld().equals(actual.getWorld()) && actual.distanceSquared(target) < .01;
                    row.addProperty("status", arrived ? "moved" : "redirected");
                }
            }
            results.add(row);
        }
        var response = BridgeLocations.describe(destination);
        response.addProperty("protocol", 1);
        response.add("results", results);
        return response;
    }
}
