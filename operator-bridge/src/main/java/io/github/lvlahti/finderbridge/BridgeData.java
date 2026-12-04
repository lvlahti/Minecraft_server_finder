package io.github.lvlahti.finderbridge;

import com.google.gson.JsonElement;
import com.google.gson.JsonParser;
import java.io.IOException;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;

final class BridgeData {
    private BridgeData() {}

    static JsonElement read(Path path, JsonElement empty) throws IOException {
        if (!Files.exists(path)) {
            return empty;
        }
        try (var input = Files.newBufferedReader(path)) {
            return JsonParser.parseReader(input);
        } catch (RuntimeException invalid) {
            throw new IOException("Invalid " + path.getFileName(), invalid);
        }
    }

    static void write(Path path, JsonElement data) throws IOException {
        writeText(path, data + System.lineSeparator());
    }

    static void writeText(Path path, String contents) throws IOException {
        Files.createDirectories(path.getParent());
        Path temporary = Files.createTempFile(path.getParent(), "finder-", ".tmp");
        try {
            Files.writeString(temporary, contents);
            try {
                Files.move(temporary, path, StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
            } catch (AtomicMoveNotSupportedException unavailable) {
                Files.move(temporary, path, StandardCopyOption.REPLACE_EXISTING);
            }
        } finally {
            Files.deleteIfExists(temporary);
        }
    }
}
