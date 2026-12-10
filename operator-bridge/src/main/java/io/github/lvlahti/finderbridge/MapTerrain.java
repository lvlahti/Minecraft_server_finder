package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Comparator;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.bukkit.Chunk;
import org.bukkit.Material;
import org.bukkit.World;

/** Bounded, shared surface cache. All chunk access and cache updates run on the server thread. */
final class MapTerrain {
    static final int MAX_WIDTH = 384;
    static final int MAX_HEIGHT = 256;
    private static final int WORLD_LIMIT = 29_999_984;
    private static final int BACKGROUND = 0x242b31;
    private static final int MAX_ACTIVE_LOADS = 8;
    private static final int CACHE_LIMIT = 4096;
    private static final int MAX_NEW_PER_VIEW = 12;
    private static final long RETRY_EMPTY_MS = 120_000;
    private static final long REFRESH_LOADED_MS = 20_000;
    private static final long LOAD_INTERVAL_MS = 150;

    private record Key(UUID world, int x, int z) {}
    private record Surface(int[] colors, long timestamp) {
        int color(int x, int z) {
            return colors == null ? BACKGROUND : colors[(z & 15) * 16 + (x & 15)];
        }
    }
    record View(int x, int z, int step, int width, int height) {
        static View read(JsonObject input) {
            int x = BridgeHttp.integer(input, "x", -WORLD_LIMIT, WORLD_LIMIT);
            int z = BridgeHttp.integer(input, "z", -WORLD_LIMIT, WORLD_LIMIT);
            int step = BridgeHttp.integer(input, "step", 1, 128);
            if (Integer.bitCount(step) != 1) throw new BridgeHttp.Failure(400);
            return new View(x, z, step, BridgeHttp.integer(input, "width", 1, MAX_WIDTH),
                    BridgeHttp.integer(input, "height", 1, MAX_HEIGHT));
        }
    }

    private final Map<Key, Surface> cache = new LinkedHashMap<>(256, .75f, true);
    private final Set<Key> loading = new HashSet<>();
    private long readAfter;

    JsonObject render(World world, View view, int[] candidates) {
        long now = System.currentTimeMillis();
        UUID id = world.getUID();
        Set<Key> missing = new HashSet<>();
        byte[] rgb = new byte[view.width() * view.height() * 3];
        int index = 0, available = 0;
        int lastX = Integer.MIN_VALUE, lastZ = Integer.MIN_VALUE;
        Surface surface = null;
        for (int row = 0; row < view.height(); row++) {
            int z = view.z() + row * view.step() + view.step() / 2;
            for (int col = 0; col < view.width(); col++) {
                int x = view.x() + col * view.step() + view.step() / 2;
                int color = BACKGROUND;
                if (Math.abs(x) <= WORLD_LIMIT && Math.abs(z) <= WORLD_LIMIT) {
                    int cx = x >> 4, cz = z >> 4;
                    int candidate = candidates == null ? 1 : candidates[row * view.width() + col];
                    if (candidate > 1 && !world.isChunkLoaded(cx, cz)) {
                        cx += (candidate >> 6) - 16;
                        cz += (candidate & 63) - 16;
                        candidate = 1;
                    }
                    if (cx != lastX || cz != lastZ) {
                        Key key = new Key(id, cx, cz);
                        surface = cache.get(key);
                        if (wantsSurface(world, key, surface, now, candidate == 1)) missing.add(key);
                        lastX = cx;
                        lastZ = cz;
                    }
                    if (surface != null) color = surface.color(x, z);
                }
                if (color != BACKGROUND) available++;
                rgb[index++] = (byte) (color >> 16);
                rgb[index++] = (byte) (color >> 8);
                rgb[index++] = (byte) color;
            }
        }
        queue(world, view, missing, now);
        var result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("image", Base64.getEncoder().encodeToString(rgb));
        result.addProperty("available", available);
        result.addProperty("pending", !missing.isEmpty());
        return result;
    }

    private boolean wantsSurface(World world, Key key, Surface surface, long now, boolean saved) {
        if (loading.contains(key)) return true;
        if (world.isChunkLoaded(key.x(), key.z())) {
            return surface == null || surface.colors() == null || now - surface.timestamp() >= REFRESH_LOADED_MS;
        }
        return saved && (surface == null || surface.colors() == null && now - surface.timestamp() >= RETRY_EMPTY_MS);
    }

    private void queue(World world, View view, Set<Key> missing, long now) {
        if (now < readAfter || missing.isEmpty()) return;
        readAfter = now + LOAD_INTERVAL_MS;
        double x = (view.x() + view.width() * view.step() / 2.0) / 16.0;
        double z = (view.z() + view.height() * view.step() / 2.0) / 16.0;
        var nearest = new ArrayList<>(missing);
        nearest.sort(Comparator.comparingDouble(key -> Math.hypot(key.x() + .5 - x, key.z() + .5 - z)));
        int started = 0;
        for (Key key : nearest) {
            if (started >= MAX_NEW_PER_VIEW) break;
            if (loading.contains(key)) continue;
            if (world.isChunkLoaded(key.x(), key.z())) {
                store(key, world.getChunkAt(key.x(), key.z()));
            } else {
                if (loading.size() >= MAX_ACTIVE_LOADS) continue;
                loading.add(key);
                try {
                    world.getChunkAtAsync(key.x(), key.z(), false, false).whenComplete((chunk, error) -> {
                        loading.remove(key);
                        store(key, error == null ? chunk : null);
                    });
                } catch (RuntimeException unavailable) {
                    loading.remove(key);
                    store(key, null);
                }
            }
            started++;
        }
    }

    private void store(Key key, Chunk chunk) {
        int[] colors = chunk == null ? null : surface(chunk);
        cache.put(key, new Surface(colors, System.currentTimeMillis()));
        while (cache.size() > CACHE_LIMIT) cache.remove(cache.keySet().iterator().next());
    }

    private static boolean isAir(Material material) {
        return material == Material.AIR || material == Material.CAVE_AIR || material == Material.VOID_AIR;
    }

    private static int[] surface(Chunk chunk) {
        var snapshot = chunk.getChunkSnapshot(true, false, false);
        int floor = chunk.getWorld().getMinHeight();
        int ceiling = chunk.getWorld().getMaxHeight() - 1;
        int[] colors = new int[256];
        for (int z = 0; z < 16; z++) {
            for (int x = 0; x < 16; x++) {
                int y = Math.min(ceiling, snapshot.getHighestBlockYAt(x, z));
                int color = BACKGROUND;
                if (y >= floor) {
                    var block = snapshot.getBlockData(x, y, z);
                    if (isAir(block.getMaterial()) && y > floor) block = snapshot.getBlockData(x, --y, z);
                    if (!isAir(block.getMaterial())) {
                        int difference = x == 0 ? 0 : y - snapshot.getHighestBlockYAt(x - 1, z);
                        color = ServerMap.shade(block.getMapColor().asRGB(), difference > 0 ? 1.12 : difference < 0 ? .87 : 1);
                    }
                }
                colors[z * 16 + x] = color;
            }
        }
        return colors;
    }
}
