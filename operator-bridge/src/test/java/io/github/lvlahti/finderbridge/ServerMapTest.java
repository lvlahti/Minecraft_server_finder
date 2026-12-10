package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import java.lang.reflect.Proxy;
import java.util.List;
import java.util.UUID;
import java.util.function.BiFunction;
import org.bukkit.Color;
import org.bukkit.Location;
import org.bukkit.Server;
import org.bukkit.World;
import org.bukkit.block.Block;
import org.bukkit.block.data.BlockData;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

final class ServerMapTest {
    private final UUID id = UUID.randomUUID();
    private final World world = proxy(World.class, this::worldCall);
    private final Server server = proxy(Server.class, (name, args) -> switch (name) {
        case "getWorld" -> id.equals(args[0]) ? world : null;
        case "getWorlds" -> List.of(world);
        default -> throw new AssertionError(name);
    });

    @Test
    void samplesOnlyLoadedChunksAndLeavesOtherCellsEmpty() {
        var request = request("map-terrain");
        request.addProperty("x", -16);
        request.addProperty("z", -16);
        request.addProperty("step", 16);
        var colors = ServerMap.read(server, null, request).getAsJsonArray("colors");
        assertEquals(ServerMap.COLUMNS * ServerMap.ROWS, colors.size());
        assertTrue(colors.get(0).isJsonNull());
        assertEquals(0x407020, colors.get(ServerMap.COLUMNS + 1).getAsInt());
        assertTrue(colors.get(ServerMap.COLUMNS + 2).isJsonNull());
        request.addProperty("step", 3);
        assertThrows(BridgeHttp.Failure.class, () -> ServerMap.read(server, null, request));
    }

    @Test
    void returnsSpawnAndWorldWithExactCoordinates() {
        var worlds = ServerMap.read(server, null, request("map-worlds")).getAsJsonArray("worlds");
        assertEquals(id.toString(), worlds.get(0).getAsJsonObject().get("world").getAsString());
        var markers = ServerMap.read(server, null, request("map-markers")).getAsJsonArray("markers");
        assertEquals(1, markers.size());
        var marker = markers.get(0).getAsJsonObject();
        assertEquals("spawn", marker.get("type").getAsString());
        assertEquals(-10.5, marker.get("z").getAsDouble());
    }

    private JsonObject request(String action) {
        var request = new JsonObject();
        request.addProperty("action", action);
        request.addProperty("world", id.toString());
        return request;
    }

    private Object worldCall(String name, Object[] args) {
        return switch (name) {
            case "getUID" -> id;
            case "getName" -> "world";
            case "getPlayers" -> List.of();
            case "getSpawnLocation" -> new Location(world, 1.5, 64, -10.5) {
                @Override public boolean isWorldLoaded() { return true; }
            };
            case "isChunkLoaded" -> args[0].equals(0) && args[1].equals(0);
            case "getHighestBlockYAt" -> {
                assertEquals(8, args[0]);
                assertEquals(8, args[1]);
                yield 64;
            }
            case "getBlockAt" -> proxy(Block.class, (method, ignored) -> switch (method) {
                case "isEmpty" -> false;
                case "getBlockData" -> proxy(BlockData.class, (methodName, unused) -> {
                    assertEquals("getMapColor", methodName);
                    return Color.fromRGB(0x407020);
                });
                default -> throw new AssertionError(method);
            });
            default -> throw new AssertionError(name);
        };
    }

    private static <T> T proxy(Class<T> type, BiFunction<String, Object[], Object> calls) {
        return type.cast(Proxy.newProxyInstance(type.getClassLoader(), new Class<?>[]{type},
                (target, method, args) -> calls.apply(method.getName(), args)));
    }
}
