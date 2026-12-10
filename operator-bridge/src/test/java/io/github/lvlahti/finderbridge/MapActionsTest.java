package io.github.lvlahti.finderbridge;

import java.lang.reflect.Proxy;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.BiFunction;
import org.bukkit.Location;
import org.bukkit.Server;
import org.bukkit.World;
import org.bukkit.entity.Player;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

final class MapActionsTest {
    @Test
    void changesOnlySelectedOnlinePlayersAndReportsIndividualOutcomes() {
        UUID online = UUID.randomUUID(), offline = UUID.randomUUID(), redirected = UUID.randomUUID();
        World world = proxy(World.class, (name, params) -> {
            throw new AssertionError(name);
        });
        var target = new Location(world, 4.5, 83, -6.5) {
            @Override public boolean isWorldLoaded() { return true; }
        };
        var arriving = new AtomicReference<>(new Location(world, 0, 64, 0, 60, 10));
        var moved = player(arriving, false);
        var redirectedPlayer = player(new AtomicReference<>(new Location(world, 0, 64, 0)), true);
        Server server = proxy(Server.class, (name, params) -> {
            assertEquals("getPlayer", name);
            return online.equals(params[0]) ? moved : redirected.equals(params[0]) ? redirectedPlayer : null;
        });
        var results = MapActions.teleport(server, target, new LinkedHashSet<>(List.of(online, offline, redirected)))
                .getAsJsonArray("results");
        assertEquals("moved", results.get(0).getAsJsonObject().get("status").getAsString());
        assertEquals("offline", results.get(1).getAsJsonObject().get("status").getAsString());
        assertEquals("redirected", results.get(2).getAsJsonObject().get("status").getAsString());
        assertEquals(83, arriving.get().getY());
        assertEquals(60, arriving.get().getYaw());
    }

    private static Player player(AtomicReference<Location> location, boolean redirect) {
        return proxy(Player.class, (name, params) -> switch (name) {
            case "isOnline" -> true;
            case "getLocation" -> location.get();
            case "teleport" -> {
                Location destination = (Location) params[0];
                location.set(redirect ? destination.clone().add(10, 0, 0) : destination);
                yield true;
            }
            default -> throw new AssertionError(name);
        });
    }

    private static <T> T proxy(Class<T> api, BiFunction<String, Object[], Object> call) {
        return api.cast(Proxy.newProxyInstance(api.getClassLoader(), new Class<?>[]{api},
                (obj, method, arguments) -> {
                    if (method.getName().equals("equals")) return obj == arguments[0];
                    if (method.getName().equals("getUID")) return new UUID(0, 1);
                    if (method.getName().equals("getName") && api == World.class) return "world";
                    return call.apply(method.getName(), arguments);
                }));
    }
}
