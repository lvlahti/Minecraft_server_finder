package io.github.lvlahti.finderbridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.io.RandomAccessFile;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.Set;
import java.util.regex.Pattern;
import org.bukkit.Server;

final class ServerHealth {
    private static final int LOG_TAIL_BYTES = 64 * 1024;
    private static final int RECENT_LIMIT = 25;
    private static final Pattern PLUGIN_EVENT = Pattern.compile(
            "^\\[(\\d{2}:\\d{2}:\\d{2})] \\[[^]\\r\\n]+/(WARN|ERROR|SEVERE)]: \\[([^]\\r\\n]+)]");

    private ServerHealth() {}

    static JsonObject sample(Server server) {
        var result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("serverTime", Instant.now().toString());
        var tps = new JsonArray();
        for (double value : server.getTPS()) if (Double.isFinite(value)) tps.add(value);
        result.add("tps", tps);
        double mspt = server.getAverageTickTime();
        if (Double.isFinite(mspt)) result.addProperty("mspt", mspt);
        var runtime = Runtime.getRuntime();
        result.addProperty("heapUsed", runtime.totalMemory() - runtime.freeMemory());
        result.addProperty("heapMax", runtime.maxMemory());
        return result;
    }

    static void addStorage(JsonObject result, Path worldDirectory, Path log, Set<String> pluginNames) {
        try {
            var store = Files.getFileStore(worldDirectory);
            result.addProperty("diskTotal", store.getTotalSpace());
            result.addProperty("diskAvailable", store.getUsableSpace());
        } catch (IOException unavailable) {
            // Leave unavailable measurements absent.
        }
        try (var stream = new RandomAccessFile(log.toFile(), "r")) {
            long start = Math.max(0, stream.length() - LOG_TAIL_BYTES);
            stream.seek(start);
            var tail = new byte[(int) Math.min(LOG_TAIL_BYTES, stream.length() - start)];
            stream.readFully(tail);
            result.add("pluginEvents", recentEvents(new String(tail, StandardCharsets.UTF_8), start > 0, pluginNames));
        } catch (IOException unavailable) {
            // The console log is optional in some hosting environments.
        }
    }

    static JsonArray recentEvents(String tail, boolean truncated, Set<String> pluginNames) {
        var recent = new ArrayDeque<JsonObject>();
        String[] lines = tail.split("\\R", -1);
        for (int i = truncated ? 1 : 0; i < lines.length; i++) {
            var match = PLUGIN_EVENT.matcher(lines[i]);
            if (!match.find() || !pluginNames.contains(match.group(3))) continue;
            var entry = new JsonObject();
            entry.addProperty("time", match.group(1));
            entry.addProperty("level", match.group(2));
            entry.addProperty("plugin", match.group(3));
            if (recent.size() == RECENT_LIMIT) recent.removeFirst();
            recent.addLast(entry);
        }
        var result = new JsonArray();
        recent.descendingIterator().forEachRemaining(result::add);
        return result;
    }
}
