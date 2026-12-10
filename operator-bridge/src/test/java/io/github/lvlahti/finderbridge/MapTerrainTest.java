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
    void readsUnloadedSavedSurfacesWithoutRequestingGenerationAndCachesPixels() {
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
        assertTrue(map.render(target[0], view, saved).get("pending").getAsBoolean());
        var image = map.render(target[0], view, saved);
        assertFalse(image.get("pending").getAsBoolean());
        assertEquals(4, image.get("available").getAsInt());
        byte[] pixels = Base64.getDecoder().decode(image.get("image").getAsString());
        assertArrayEquals(new byte[]{0x55, (byte) 0x80, 0x33}, java.util.Arrays.copyOf(pixels, 3));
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

    private static <T> T proxy(Class<T> type, BiFunction<String, Object[], Object> call) {
        return type.cast(Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[]{type},
                (object, method, arguments) -> call.apply(method.getName(), arguments)));
    }
}
