package io.github.lvlahti.finderbridge;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.zip.CRC32C;

/** A replaceable cache of surfaces. World files remain the source of truth. */
final class MapSurfaceStore {
    private static final int MAGIC = 0x464d5032; // v2 includes snow layers above the motion-blocking surface
    private static final int BYTES = 256 * Integer.BYTES;
    private static final int RECORD = BYTES + 2 * Integer.BYTES;
    private final Path directory;

    MapSurfaceStore(Path directory) {
        this.directory = directory;
    }

    int[] read(MapTerrain.Key key) throws IOException {
        Path file = path(key);
        if (!Files.isRegularFile(file)) return null;
        ByteBuffer bytes = ByteBuffer.allocate(RECORD);
        try (var handle = FileChannel.open(file, StandardOpenOption.READ)) {
            while (bytes.hasRemaining()) {
                if (handle.read(bytes, offset(key) + bytes.position()) <= 0) return null;
            }
        }
        bytes.flip();
        if (bytes.getInt() != MAGIC || bytes.getInt() != checksum(bytes.array())) return null;
        int[] colors = new int[256];
        for (int index = 0; index < colors.length; index++) colors[index] = bytes.getInt();
        return colors;
    }

    void write(MapTerrain.Key key, int[] colors) throws IOException {
        Path file = path(key);
        Files.createDirectories(file.getParent());
        ByteBuffer bytes = ByteBuffer.allocate(RECORD);
        bytes.putInt(MAGIC).putInt(0);
        for (int color : colors) bytes.putInt(color);
        bytes.putInt(Integer.BYTES, checksum(bytes.array())).flip();
        try (var handle = FileChannel.open(file, StandardOpenOption.CREATE, StandardOpenOption.WRITE)) {
            while (bytes.hasRemaining()) handle.write(bytes, offset(key) + bytes.position());
        }
    }

    private Path path(MapTerrain.Key key) {
        return directory.resolve(key.world().toString()).resolve("r." + (key.x() >> 5) + "." + (key.z() >> 5) + ".bin");
    }

    private static long offset(MapTerrain.Key key) {
        return (long) ((key.z() & 31) * 32 + (key.x() & 31)) * RECORD;
    }

    private static int checksum(byte[] bytes) {
        var checksum = new CRC32C();
        checksum.update(bytes, 2 * Integer.BYTES, BYTES);
        return (int) checksum.getValue();
    }
}
