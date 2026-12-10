package io.github.lvlahti.finderbridge;

import java.io.DataInputStream;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.BitSet;
import java.util.LinkedHashMap;

/** Reads Anvil location tables off the server thread. It never opens chunk payloads. */
final class MapRegionIndex {
    private record Entry(BitSet saved, long time) {}
    private record Request(Path world, MapTerrain.View view) {}
    private record Index(int[] candidates, long timestamp) {}
    private final LinkedHashMap<Request, Index> recent = new LinkedHashMap<>(8, .75f, true);
    private final LinkedHashMap<Path, Entry> headers = new LinkedHashMap<>(128, .75f, true);

    synchronized int[] candidates(Path world, MapTerrain.View view) {
        long now = System.currentTimeMillis();
        var request = new Request(world, view);
        Index cached = recent.get(request);
        if (cached != null && now - cached.timestamp() < 12_000) return cached.candidates();
        int[] result = scan(world, view);
        recent.put(request, new Index(result, now));
        while (recent.size() > 8) recent.remove(recent.keySet().iterator().next());
        return result;
    }

    private int[] scan(Path world, MapTerrain.View view) {
        Path directory = world.resolve("region");
        if (!Files.isDirectory(directory)) return null;
        int[] output = new int[view.width() * view.height()];
        boolean foundAnvil = false;
        try (var files = Files.newDirectoryStream(directory, "*.mca")) {
            foundAnvil = files.iterator().hasNext();
        } catch (IOException unavailable) {
            return null;
        }
        if (!foundAnvil) return null;

        var window = new java.util.HashMap<Long, BitSet>();
        int index = 0;
        int radius = view.step() / 2;
        for (int row = 0; row < view.height(); row++) {
            int startZ = view.z() + row * view.step();
            int centerZ = startZ + radius;
            for (int col = 0; col < view.width(); col++) {
                int startX = view.x() + col * view.step();
                int centerX = startX + radius;
                int cx = centerX >> 4, cz = centerZ >> 4;
                if (saved(directory, window, cx, cz)) {
                    output[index++] = 1;
                    continue;
                }
                int best = 0, distance = Integer.MAX_VALUE;
                if (view.step() > 16) {
                    for (int z = startZ >> 4; z <= (startZ + view.step() - 1) >> 4; z++) {
                        for (int x = startX >> 4; x <= (startX + view.step() - 1) >> 4; x++) {
                            int d = Math.abs(x - cx) + Math.abs(z - cz);
                            if (d < distance && saved(directory, window, x, z)) {
                                best = ((x - cx + 16) << 6) | (z - cz + 16);
                                distance = d;
                            }
                        }
                    }
                }
                output[index++] = best;
            }
        }
        return output;
    }

    private boolean saved(Path directory, java.util.Map<Long, BitSet> window, int x, int z) {
        int rx = x >> 5, rz = z >> 5;
        long region = ((long) rx << 32) | Integer.toUnsignedLong(rz);
        BitSet chunks = window.computeIfAbsent(region, ignored -> header(directory.resolve("r." + rx + "." + rz + ".mca")));
        return chunks.get((z & 31) * 32 + (x & 31));
    }

    private BitSet header(Path file) {
        long now = System.currentTimeMillis();
        Entry entry = headers.get(file);
        if (entry != null && now - entry.time() < 30_000) return entry.saved();
        var chunks = new BitSet(1024);
        try (var input = new DataInputStream(new java.io.BufferedInputStream(Files.newInputStream(file)))) {
            for (int i = 0; i < 1024; i++) {
                int location = input.readInt();
                if ((location >>> 8) >= 2 && (location & 255) != 0) chunks.set(i);
            }
        } catch (IOException unavailable) {
            chunks.clear();
        }
        headers.put(file, new Entry(chunks, now));
        while (headers.size() > 4096) headers.remove(headers.keySet().iterator().next());
        return chunks;
    }
}
