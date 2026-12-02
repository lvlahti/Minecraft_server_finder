package io.github.lvlahti.finderbridge;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

import com.google.gson.JsonObject;
import java.lang.reflect.Proxy;
import java.util.HashMap;
import java.util.Map;
import java.util.UUID;
import java.util.function.BiFunction;
import org.bukkit.OfflinePlayer;
import org.bukkit.Server;
import org.bukkit.entity.Player;
import org.junit.jupiter.api.Test;

final class PlayerDirectoryTest {
    private final Map<UUID, OfflinePlayer> profiles = new HashMap<>();
    private final Map<UUID, Player> online = new HashMap<>();
    private final PlayerDirectory directory = new PlayerDirectory(fake(Server.class, (method, args) -> switch (method) {
        case "getOfflinePlayers" -> profiles.values().toArray(OfflinePlayer[]::new);
        case "getOnlinePlayers" -> online.values();
        case "getPlayer" -> online.get(args[0]);
        case "getOfflinePlayer" -> profiles.get(args[0]);
        default -> throw new AssertionError(method);
    }));

    @Test
    void filtersAndPagesOfflineProfilesAndTracksReconnects() {
        for (int i = 0; i < 42; i++) {
            UUID id = new UUID(0, i);
            profiles.put(id, profile(OfflinePlayer.class, id, String.format("Player%02d", i), false));
        }
        UUID active = new UUID(0, 0);
        online.put(active, profile(Player.class, active, "Player00", true));
        var first = page(0, "");
        assertEquals(41, first.get("total").getAsInt());
        assertEquals(40, first.getAsJsonArray("players").size());
        assertEquals("Player01", first.getAsJsonArray("players").get(0).getAsJsonObject().get("name").getAsString());
        assertEquals(1, page(80, "").getAsJsonArray("players").size());
        assertEquals(40, page(80, "").get("offset").getAsInt());
        assertEquals(1, page(0, "pLaYeR12").get("total").getAsInt());
        assertEquals(1, page(0, new UUID(0, 12).toString()).get("total").getAsInt());
        online.clear();
        assertEquals(42, page(0, "").get("total").getAsInt());
    }

    @Test
    void matchesOnlyKnownIdsAndRejectsSharedNamesForAccountActions() {
        UUID first = UUID.randomUUID(), second = UUID.randomUUID();
        profiles.put(first, profile(OfflinePlayer.class, first, "Miner", false));
        assertEquals("Miner", directory.uniqueName(first));
        assertNull(directory.find(second));
        var duplicate = profile(Player.class, second, "MINER", true);
        online.put(second, duplicate);
        directory.remember(duplicate);
        var rejected = assertThrows(BridgeHttp.Failure.class, () -> directory.uniqueName(first));
        assertEquals(409, rejected.status);
    }

    private JsonObject page(int offset, String query) {
        var request = new JsonObject();
        request.addProperty("offset", offset);
        request.addProperty("query", query);
        return directory.page(request);
    }

    private static <T extends OfflinePlayer> T profile(Class<T> api, UUID id, String name, boolean online) {
        return fake(api, (method, args) -> switch (method) {
            case "getUniqueId" -> id;
            case "getName" -> name;
            case "isOnline" -> online;
            default -> throw new AssertionError(method);
        });
    }

    private static <T> T fake(Class<T> api, BiFunction<String, Object[], Object> invoke) {
        return api.cast(Proxy.newProxyInstance(api.getClassLoader(), new Class<?>[]{api},
                (proxy, method, arguments) -> invoke.apply(method.getName(), arguments)));
    }
}
