package io.github.lvlahti.finderbridge;

import java.io.DataOutputStream;
import java.lang.reflect.Proxy;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BiFunction;
import org.bukkit.Chunk;
import org.bukkit.ChunkSnapshot;
import org.bukkit.Color;
import org.bukkit.Material;
import org.bukkit.World;
import org.bukkit.block.data.BlockData;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import static org.junit.jupiter.api.Assertions.*;

final class MapTerrainTest {
    @Test
    void showsThinSnowAboveGrassAndLeavesUncoveredGrassGreen() {
        var grass = sample(Material.GRASS_BLOCK, 0x558033);
        var snow = sample(Material.SNOW, 0xffffff);
        var air = sample(Material.AIR, 0);
        var snapshot = proxy(ChunkSnapshot.class, (name, args) -> switch (name) {
            case "getHighestBlockYAt" -> (int)args[0] == 3 ? 65 : 64;
            case "getBlockData" -> (int)args[1] == 64 ? grass :
                    (int)args[1] == 65 && (int)args[0] < 4 ? snow : air;
            default -> throw new AssertionError(name);
        });
        var world = proxy(World.class, (name,args) -> name.equals("getMinHeight") ? -64 : 320);
        var chunk = proxy(Chunk.class, (name,args) -> name.equals("getWorld") ? world : snapshot);
        int[] pixels = MapTerrain.surface(chunk);
        assertEquals(0xffffff, pixels[0]);
        assertEquals(0xffffff, pixels[3]);
        assertEquals(0x558033, pixels[5]);
    }

    private static BlockData sample(Material material, int rgb) {
        return proxy(BlockData.class, (name,args) -> switch (name) {
            case "getMaterial" -> material;
            case "getMapColor" -> Color.fromRGB(rgb);
            default -> throw new AssertionError(name);
        });
    }

    @Test
    void readsUnloadedSavedSurfacesWithoutRequestingGenerationAndCachesPixels() throws Exception {
        var color = proxy(BlockData.class, (name, args) -> switch (name) {
            case "getMaterial" -> Material.GRASS_BLOCK;
            case "getMapColor" -> Color.fromRGB(0x558033);
            default -> throw new AssertionError(name);
        });
        var snapshot = proxy(ChunkSnapshot.class, (name, args) -> switch (name) {
            case "getHighestBlockYAt" -> 64;
            case "getBlockData" -> color;
            default -> throw new AssertionError(name);
        });
        AtomicInteger reads = new AtomicInteger();
        UUID id = UUID.randomUUID();
        World[] target = new World[1];
        var chunk = proxy(Chunk.class, (name, args) -> switch (name) {
            case "getWorld" -> target[0];
            case "getChunkSnapshot" -> snapshot;
            default -> throw new AssertionError(name);
        });
        target[0] = proxy(World.class, (name, args) -> switch (name) {
            case "getUID" -> id;
            case "getLoadedChunks" -> new Chunk[0];
            case "getMinHeight" -> -64;
            case "getMaxHeight" -> 320;
            case "isChunkLoaded" -> false;
            case "getChunkAtAsync" -> {
                assertEquals(0, args[0]);
                assertEquals(0, args[1]);
                assertEquals(false, args[2]);
                assertEquals(false, args[3]);
                reads.incrementAndGet();
                yield CompletableFuture.completedFuture(chunk);
            }
            default -> throw new AssertionError(name);
        });
        var map = new MapTerrain();
        var view = new MapTerrain.View(0, 0, 1, 2, 2);
        int[] saved = {1, 1, 1, 1};
        var state = map.capture(target[0]);
        var frame = map.frame(state, view, saved);
        assertFalse(frame.missing().isEmpty());
        map.offer("test", target[0], map.order(state, view, frame.missing()));
        map.pump();
        var updated = map.frame(map.capture(target[0]), view, saved);
        assertTrue(updated.missing().isEmpty());
        assertEquals(4, updated.available());
        assertArrayEquals(new byte[]{0x55, (byte) 0x80, 0x33}, java.util.Arrays.copyOf(updated.rgb(), 3));
        var full = MapTerrain.reply(updated, "", true);
        assertTrue(full.has("compressed"));
        var packed = Base64.getDecoder().decode(full.get("compressed").getAsString());
        try (var input = new java.util.zip.InflaterInputStream(new java.io.ByteArrayInputStream(packed))) {
            assertArrayEquals(updated.rgb(), input.readAllBytes());
        }
        assertFalse(MapTerrain.reply(updated, full.get("revision").getAsString(), true).has("compressed"));
        assertEquals(1, reads.get());
    }

    @Test
    void findsSavedChunkAtNegativeCoordinatesAndKeepsItInTheZoomedOutCell(@TempDir Path world) throws Exception {
        Path region = Files.createDirectory(world.resolve("region"));
        try (var out = new DataOutputStream(Files.newOutputStream(region.resolve("r.-1.-1.mca")))) {
            for (int i = 0; i < 1024; i++) out.writeInt(i == 1023 ? (2 << 8) | 1 : 0);
        }
        var reader = new MapRegionIndex();
        assertArrayEquals(new int[]{1, 0}, reader.candidates(world, new MapTerrain.View(-16, -16, 16, 2, 1)));
        int code = reader.candidates(world, new MapTerrain.View(-64, -64, 64, 1, 1))[0];
        assertEquals(1, (code >> 6) - 16);
        assertEquals(1, (code & 63) - 16);
    }

    @Test
    void persistsSeparateChunksAndWorldsInTheMapCache(@TempDir Path path) throws Exception {
        var key = new MapTerrain.Key(UUID.randomUUID(), -1, -1);
        var other = new MapTerrain.Key(key.world(), -2, -1);
        var colors = new int[256];
        java.util.Arrays.fill(colors, 0xAABBCC);
        new MapSurfaceStore(path).write(key, colors);
        assertArrayEquals(colors, new MapSurfaceStore(path).read(key));
        assertNull(new MapSurfaceStore(path).read(other));
        assertNull(new MapSurfaceStore(path).read(new MapTerrain.Key(UUID.randomUUID(), -1, -1)));
    }

    private static <T> T proxy(Class<T> type, BiFunction<String, Object[], Object> call) {
        return type.cast(Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[]{type},
                (object, method, arguments) -> call.apply(method.getName(), arguments)));
    }
}
