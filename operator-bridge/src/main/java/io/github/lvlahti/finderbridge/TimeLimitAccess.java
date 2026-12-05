package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.util.UUID;
import org.bukkit.Server;
import org.bukkit.plugin.Plugin;

final class TimeLimitAccess {
    private static Plugin find(Server server) {
        Plugin plugin = server.getPluginManager().getPlugin("lvl-timelimit");
        return plugin != null && plugin.isEnabled() ? plugin : null;
    }

    static boolean available(Server server) {
        return method(find(server), "finderTimeLimit", String.class) != null;
    }

    private static java.lang.reflect.Method method(Plugin plugin, String name, Class<?>... arguments) {
        if (plugin == null) return null;
        try {
            return plugin.getClass().getMethod(name, arguments);
        } catch (NoSuchMethodException incompatible) {
            return null;
        }
    }

    static JsonObject execute(Server server, JsonObject request) {
        Plugin plugin = find(server);
        var call = method(plugin, "finderTimeLimit", String.class);
        if (call == null) throw new BridgeHttp.Failure(404);
        try {
            var reply = JsonParser.parseString((String) call.invoke(plugin, request.toString())).getAsJsonObject();
            reply.addProperty("protocol", 1);
            return reply;
        } catch (ReflectiveOperationException | RuntimeException error) {
            throw new BridgeHttp.Failure(503);
        }
    }

    static void addBalance(Server server, JsonObject row, UUID id, String name) {
        Plugin plugin = find(server);
        var call = method(plugin, "finderRemainingMillis", UUID.class, String.class);
        if (call == null) return;
        try {
            Long remaining = (Long) call.invoke(plugin, id, name);
            if (remaining != null) row.addProperty("remainingMillis", remaining);
        } catch (ReflectiveOperationException | RuntimeException unavailable) {
            // An unavailable optional plugin must not break the player table.
        }
    }
}
