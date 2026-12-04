package io.github.lvlahti.finderbridge;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.google.gson.JsonObject;
import com.google.gson.JsonPrimitive;
import java.lang.reflect.Proxy;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.function.BiFunction;
import org.bukkit.GameMode;
import org.bukkit.OfflinePlayer;
import org.bukkit.Server;
import org.bukkit.ServerTickManager;
import org.junit.jupiter.api.Test;

final class WhitelistControlsTest {
    private final UUID miner = UUID.fromString("5d652f5c-7dc5-4617-8874-c268b94db709");
    private final Map<UUID, OfflinePlayer> allowed = new HashMap<>();
    private final ServerTickManager ticks = fake(ServerTickManager.class, (method, args) -> switch (method) {
        case "getTickRate" -> 20.0f;
        case "isFrozen" -> false;
        default -> throw new AssertionError(method);
    });
    private boolean enabled;
    private GameMode gameMode = GameMode.SURVIVAL;
    private int commands;
    private final Server server = fake(Server.class, (method, args) -> switch (method) {
        case "getServerTickManager" -> ticks;
        case "getDefaultGameMode" -> gameMode;
        case "setDefaultGameMode" -> {
            gameMode = (GameMode) args[0];
            yield null;
        }
        case "getWorlds" -> List.of();
        case "hasWhitelist" -> enabled;
        case "setWhitelist" -> {
            enabled = (boolean) args[0];
            yield null;
        }
        case "getWhitelistedPlayers" -> Set.copyOf(allowed.values());
        case "getConsoleSender" -> null;
        case "dispatchCommand" -> {
            commands++;
            if (args[1].equals("minecraft:whitelist add Miner")) {
                allowed.put(miner, profile());
                yield true;
            }
            yield false;
        }
        default -> throw new AssertionError(method);
    });

    @Test
    void operatorCanSetTheWhitelistAndAddAndRemoveAMember() {
        assertFalse(ServerControls.read(server).get("whitelistEnabled").getAsBoolean());
        apply("whitelist-add", new JsonPrimitive("Miner"));
        apply("whitelist-add", new JsonPrimitive("miner"));
        assertEquals(1, commands);
        var entries = ServerControls.read(server).getAsJsonArray("whitelistedPlayers");
        assertEquals(1, entries.size());
        assertEquals(miner.toString(), entries.get(0).getAsJsonObject().get("uuid").getAsString());
        apply("whitelist-enabled", new JsonPrimitive(true));
        assertTrue(ServerControls.read(server).get("whitelistEnabled").getAsBoolean());
        apply("whitelist-remove", new JsonPrimitive(miner.toString()));
        assertTrue(ServerControls.read(server).getAsJsonArray("whitelistedPlayers").isEmpty());
        apply("whitelist-enabled", new JsonPrimitive(false));
        assertFalse(ServerControls.read(server).get("whitelistEnabled").getAsBoolean());
    }

    @Test
    void rejectsSelectorsAndReportsNamesTheServerCannotResolve() {
        for (String invalid : List.of("@a", "miner other", "miner\nban", "username_over_16_chars")) {
            var error = assertThrows(BridgeHttp.Failure.class, () -> apply("whitelist-add", new JsonPrimitive(invalid)));
            assertEquals(400, error.status);
        }
        assertEquals(0, commands);
        var missing = assertThrows(BridgeHttp.Failure.class, () -> apply("whitelist-add", new JsonPrimitive("Missing")));
        assertEquals(422, missing.status);
        var absent = assertThrows(BridgeHttp.Failure.class, () -> apply("whitelist-remove", new JsonPrimitive(miner.toString())));
        assertEquals(404, absent.status);
    }

    @Test
    void operatorCanReadAndChangeDefaultGameMode() {
        assertEquals("SURVIVAL", ServerControls.read(server).get("defaultGameMode").getAsString());
        apply("default-game-mode", new JsonPrimitive("ADVENTURE"));
        assertEquals("ADVENTURE", ServerControls.read(server).get("defaultGameMode").getAsString());
        assertEquals(400, assertThrows(BridgeHttp.Failure.class,
                () -> apply("default-game-mode", new JsonPrimitive("invalid"))).status);
    }

    private void apply(String setting, JsonPrimitive value) {
        var payload = new JsonObject();
        payload.addProperty("setting", setting);
        payload.add("value", value);
        ServerControls.apply(server, payload);
    }

    private OfflinePlayer profile() {
        return fake(OfflinePlayer.class, (method, args) -> switch (method) {
            case "getUniqueId" -> miner;
            case "getName" -> "Miner";
            case "hashCode" -> miner.hashCode();
            case "setWhitelisted" -> {
                assertFalse((boolean) args[0]);
                allowed.remove(miner);
                yield null;
            }
            default -> throw new AssertionError(method);
        });
    }

    private static <T> T fake(Class<T> api, BiFunction<String, Object[], Object> invoke) {
        return api.cast(Proxy.newProxyInstance(api.getClassLoader(), new Class<?>[]{api},
                (proxy, method, arguments) -> invoke.apply(method.getName(), arguments)));
    }
}
