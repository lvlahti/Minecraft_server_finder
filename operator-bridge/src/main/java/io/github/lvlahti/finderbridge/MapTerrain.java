package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.file.Path;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.Comparator;
import java.util.HashSet;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.RejectedExecutionException;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.zip.CRC32C;
import java.util.zip.Deflater;
import java.util.zip.DeflaterOutputStream;
import org.bukkit.Chunk;
import org.bukkit.Material;
import org.bukkit.World;
import org.bukkit.plugin.IllegalPluginAccessException;

/** Chunk access stays on the server thread. Frame construction and compression run on the HTTP worker. */
final class MapTerrain {
    static final int MAX_WIDTH = 384;
    static final int MAX_HEIGHT = 256;
    private static final int WORLD_LIMIT = 29_999_984;
    private static final int BACKGROUND = 0x242b31;
    private static final int MAX_ACTIVE_LOADS = 12;
    private static final int CACHE_LIMIT = 4096;
    private static final int STARTS_PER_PUMP = 4;
    private static final int MAX_WANTED = 1536;
    private static final long RETRY_EMPTY_MS = 120_000;
    private static final long REFRESH_LOADED_MS = 20_000;
    private static final long VIEW_ACTIVE_MS = 2_000;

    record Key(UUID world, int x, int z) {}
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
    private final Map<String, Demand> views = new LinkedHashMap<>();
    private record Demand(World world, ArrayDeque<Key> keys, long expires) {}
    record State(UUID world, Map<Key, Surface> cached, Set<Key> loaded, Set<Key> loading, long now) {}
    record Frame(byte[] rgb, int available, Set<Key> missing) {}

    private FinderBridge plugin;
    private MapSurfaceStore storage;
    private ThreadPoolExecutor disk;
    private int visitorCursor;

    void enable(FinderBridge owner, Path directory) {
        plugin = owner;
        storage = new MapSurfaceStore(directory);
        disk = new ThreadPoolExecutor(1, 1, 0, TimeUnit.SECONDS, new ArrayBlockingQueue<>(128), task -> {
            var thread = new Thread(task, "finder-map-cache");
            thread.setDaemon(true);
            return thread;
        });
    }

    void close() {
        if (disk == null) return;
        disk.shutdown();
        try {
            if (!disk.awaitTermination(1, TimeUnit.SECONDS)) disk.shutdownNow();
        } catch (InterruptedException interrupted) {
            disk.shutdownNow();
            Thread.currentThread().interrupt();
        }
    }

    void recordVisits() {
        var players = new ArrayList<>(plugin.getServer().getOnlinePlayers());
        if (players.isEmpty()) return;
        int count = Math.min(players.size(), 4);
        int start = Math.floorMod(visitorCursor, players.size());
        visitorCursor = start + count;
        long now = System.currentTimeMillis();
        for (int i = 0; i < count; i++) {
            var player = players.get((start + i) % players.size());
            World world = player.getWorld();
            var position = player.getLocation();
            int x = position.getBlockX() >> 4, z = position.getBlockZ() >> 4;
            Key key = new Key(world.getUID(), x, z);
            Surface saved = cache.get(key);
            if (!loading.contains(key) && world.isChunkLoaded(x, z)
                    && (saved == null || now - saved.timestamp() >= REFRESH_LOADED_MS)) {
                store(key, world.getChunkAt(x, z));
            }
        }
    }

    State capture(World world) {
        UUID id = world.getUID();
        Set<Key> loaded = new HashSet<>();
        for (Chunk chunk : world.getLoadedChunks()) loaded.add(new Key(id, chunk.getX(), chunk.getZ()));
        return new State(id, new HashMap<>(cache), loaded, Set.copyOf(loading), System.currentTimeMillis());
    }

    Frame frame(State state, View view, int[] candidates) {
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
                    if (candidate > 1 && !state.loaded().contains(new Key(state.world(), cx, cz))) {
                        cx += (candidate >> 6) - 16;
                        cz += (candidate & 63) - 16;
                        candidate = 1;
                    }
                    if (cx != lastX || cz != lastZ) {
                        Key key = new Key(state.world(), cx, cz);
                        surface = state.cached().get(key);
                        if (wantsSurface(state, key, surface, candidate == 1)) missing.add(key);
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
        return new Frame(rgb, available, missing);
    }

    static JsonObject reply(Frame frame, String known, boolean compact) throws java.io.IOException {
        var result = new JsonObject();
        result.addProperty("protocol", 1);
        if (compact) {
            var checksum = new CRC32C();
            checksum.update(frame.rgb());
            String revision = Long.toHexString(checksum.getValue());
            result.addProperty("revision", revision);
            if (!revision.equals(known)) {
                var output = new ByteArrayOutputStream();
                var deflater = new Deflater(Deflater.BEST_SPEED);
                try (var stream = new DeflaterOutputStream(output, deflater)) {
                    stream.write(frame.rgb());
                } finally {
                    deflater.end();
                }
                result.addProperty("compressed", Base64.getEncoder().encodeToString(output.toByteArray()));
            }
        } else {
            result.addProperty("image", Base64.getEncoder().encodeToString(frame.rgb()));
        }
        result.addProperty("available", frame.available());
        result.addProperty("pending", !frame.missing().isEmpty());
        return result;
    }

    private static boolean wantsSurface(State state, Key key, Surface surface, boolean saved) {
        if (state.loading().contains(key)) return true;
        if (state.loaded().contains(key)) {
            return surface == null || surface.colors() == null || state.now() - surface.timestamp() >= REFRESH_LOADED_MS;
        }
        return saved && (surface == null || surface.colors() == null && state.now() - surface.timestamp() >= RETRY_EMPTY_MS);
    }

    ArrayDeque<Key> order(State state, View view, Set<Key> missing) {
        double x = (view.x() + view.width() * view.step() / 2.0) / 16.0;
        double z = (view.z() + view.height() * view.step() / 2.0) / 16.0;
        var nearest = new ArrayList<>(missing);
        nearest.sort(Comparator.<Key, Boolean>comparing(key -> !state.loaded().contains(key))
                .thenComparingDouble(key -> Math.hypot(key.x() + .5 - x, key.z() + .5 - z)));
        return new ArrayDeque<>(nearest.subList(0, Math.min(nearest.size(), MAX_WANTED)));
    }

    void offer(String viewer, World world, ArrayDeque<Key> wanted) {
        views.remove(viewer);
        if (wanted.isEmpty()) return;
        views.put(viewer, new Demand(world, wanted, System.currentTimeMillis() + VIEW_ACTIVE_MS));
        while (views.size() > 8) views.remove(views.keySet().iterator().next());
    }

    void pump() {
        long now = System.currentTimeMillis();
        views.values().removeIf(demand -> demand.expires() < now || demand.keys().isEmpty());
        int started = 0;
        for (var demand : views.values()) {
            int examined = 0;
            while (!demand.keys().isEmpty() && examined++ < 24 && started < STARTS_PER_PUMP) {
                if (loading.size() >= MAX_ACTIVE_LOADS) return;
                Key key = demand.keys().removeFirst();
                World world = demand.world();
                if (loading.contains(key)) continue;
                Surface cached = cache.get(key);
                boolean loaded = world.isChunkLoaded(key.x(), key.z());
                if (cached != null && now - cached.timestamp() < (loaded ? REFRESH_LOADED_MS : RETRY_EMPTY_MS)) {
                    if (!loaded || cached.colors() != null) continue;
                }
                if (loaded) {
                    store(key, world.getChunkAt(key.x(), key.z()));
                } else {
                    loading.add(key);
                    requestSaved(world, key);
                }
                started++;
            }
            if (started >= STARTS_PER_PUMP) break;
        }
    }

    private void requestSaved(World world, Key key) {
        if (disk == null) {
            requestChunk(world, key);
            return;
        }
        try {
            disk.execute(() -> {
                int[] saved;
                try {
                    saved = storage.read(key);
                } catch (IOException unavailable) {
                    saved = null;
                }
                int[] colors = saved;
                try {
                    plugin.getServer().getScheduler().runTask(plugin, () -> {
                        if (colors == null) {
                            requestChunk(world, key);
                        } else {
                            loading.remove(key);
                            remember(key, colors);
                        }
                    });
                } catch (IllegalPluginAccessException stopping) {
                    // The owner stopped while the disk read was in flight.
                }
            });
        } catch (RejectedExecutionException busy) {
            loading.remove(key);
        }
    }

    private void requestChunk(World world, Key key) {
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

    private void remember(Key key, int[] colors) {
        cache.put(key, new Surface(colors, System.currentTimeMillis()));
        while (cache.size() > CACHE_LIMIT) cache.remove(cache.keySet().iterator().next());
    }

    private void store(Key key, Chunk chunk) {
        int[] colors = chunk == null ? null : surface(chunk);
        Surface previous = cache.get(key);
        remember(key, colors);
        if (disk != null && colors != null && (previous == null || !Arrays.equals(previous.colors(), colors))) {
            try {
                disk.execute(() -> {
                    try {
                        storage.write(key, colors);
                    } catch (IOException unavailable) {
                        // The in-memory frame is still usable if the optional cache cannot be written.
                    }
                });
            } catch (RejectedExecutionException busy) {
                // Cache writes can be skipped while the server is busy.
            }
        }
    }

    private static boolean isAir(Material material) {
        return material == Material.AIR || material == Material.CAVE_AIR || material == Material.VOID_AIR;
    }

    static int[] surface(Chunk chunk) {
        var snapshot = chunk.getChunkSnapshot(true, false, false);
        int floor = chunk.getWorld().getMinHeight();
        int ceiling = chunk.getWorld().getMaxHeight() - 1;
        int[] colors = new int[256];
        for (int z = 0; z < 16; z++) {
            int previous = Integer.MIN_VALUE;
            for (int x = 0; x < 16; x++) {
                int y = Math.min(ceiling, snapshot.getHighestBlockYAt(x, z));
                int color = BACKGROUND;
                if (y >= floor) {
                    var block = snapshot.getBlockData(x, y, z);
                    if (isAir(block.getMaterial()) && y > floor) block = snapshot.getBlockData(x, --y, z);
                    // The motion-blocking height can stop below a thin snow layer.
                    if (y < ceiling) {
                        var above = snapshot.getBlockData(x, y + 1, z);
                        if (above.getMaterial() == Material.SNOW) {
                            block = above;
                            y++;
                        }
                    }
                    if (!isAir(block.getMaterial())) {
                        int difference = previous == Integer.MIN_VALUE ? 0 : y - previous;
                        color = ServerMap.shade(block.getMapColor().asRGB(), difference > 0 ? 1.12 : difference < 0 ? .87 : 1);
                    }
                }
                previous = color == BACKGROUND ? Integer.MIN_VALUE : y;
                colors[z * 16 + x] = color;
            }
        }
        return colors;
    }
}
