package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.time.Instant;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import org.bukkit.OfflinePlayer;
import org.bukkit.Server;
import org.bukkit.plugin.Plugin;

final class PlayerStatusAccess {
    private static final Set<String> ACTIONS = Set.of("capabilities", "summary", "details", "series", "audit", "live", "compare",
            "audit-map", "audit-policy", "audit-config", "audit-delete", "audit-prune");
    private static final int RESPONSE_LIMIT = 192 * 1024;
    private final Plugin plugin;
    private final Method panel;
    private final Method afk;
    private final boolean allowAudit;

    PlayerStatusAccess(Plugin plugin, boolean allowAudit) {
        this.plugin = plugin;
        this.allowAudit = allowAudit;
        panel = method("finderPlayerStatusPanel", String.class);
        afk = method("finderPlayerStatusAfk", UUID.class);
    }

    private Method method(String name, Class<?> parameter) {
        if (plugin == null) return null;
        try {
            return plugin.getClass().getMethod(name, parameter);
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            return null;
        }
    }

    boolean supported() {
        return plugin != null && plugin.isEnabled() && panel != null;
    }

    boolean auditAllowed() {
        return allowAudit;
    }

    JsonObject fetch(JsonObject request) {
        String action = BridgeHttp.text(request, "action", 16);
        if (!ACTIONS.contains(action) || action.equals("live")) throw new BridgeHttp.Failure(400);
        if (action.startsWith("audit") && !allowAudit) throw new BridgeHttp.Failure(403);
        if (action.equals("capabilities") && !supported()) {
            var result = new JsonObject();
            result.addProperty("protocol", 2);
            result.addProperty("status", plugin == null ? "not-connected" : !plugin.isEnabled() ? "disabled" : "not-supported");
            result.addProperty("auditAllowed", false);
            return result;
        }
        if (!supported()) throw new BridgeHttp.Failure(404);
        try {
            if (!(panel.invoke(plugin, request.toString()) instanceof CompletableFuture<?> pending)) throw new IllegalStateException();
            if (!(pending.get(2400, TimeUnit.MILLISECONDS) instanceof String payload) || payload.length() > RESPONSE_LIMIT) {
                throw new IllegalStateException();
            }
            var result = JsonParser.parseString(payload).getAsJsonObject();
            if (!result.has("protocol") || result.get("protocol").getAsInt() != 2) throw new IllegalStateException();
            if (action.equals("capabilities")) {
                result.addProperty("status", "ready");
                result.addProperty("auditAllowed", allowAudit);
                result.addProperty("directory", true);
                if (!allowAudit) {
                    result.remove("auditMetrics");
                    result.remove("mapAudit");
                    result.remove("auditManagement");
                }
            }
            return result;
        } catch (ExecutionException unavailable) {
            if (unavailable.getCause() instanceof IllegalArgumentException) {
                throw new BridgeHttp.Failure(400);
            }
            throw new IllegalStateException(unavailable);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException(interrupted);
        } catch (InvocationTargetException | IllegalAccessException | TimeoutException | RuntimeException unavailable) {
            throw new IllegalStateException(unavailable);
        }
    }

    JsonObject live(Server server, PlayerDirectory directory, JsonObject request) {
        UUID id = BridgeHttp.uuid(BridgeHttp.text(request, "player", 36), 400);
        var result = new JsonObject();
        result.addProperty("protocol", 2);
        result.addProperty("asOf", Instant.now().toEpochMilli());
        var player = server.getPlayer(id);
        OfflinePlayer identity = player != null ? player : directory.find(id);
        result.addProperty("online", player != null);
        if (identity != null) {
            result.addProperty("uuid", id.toString());
            if (identity.getName() != null) result.addProperty("name", identity.getName());
            long login = identity.getLastLogin();
            if (login > 0) result.addProperty("lastLogin", Instant.ofEpochMilli(login).toString());
            String texture = FinderBridge.textureId(identity.getPlayerProfile().getTextures().getSkin());
            if (texture != null) result.addProperty("texture", texture);
        }
        if (player == null) return result;
        var world = player.getWorld();
        result.addProperty("world", world.getName());
        result.addProperty("dimension", world.getKey().toString());
        result.addProperty("health", player.getHealth());
        result.addProperty("hunger", player.getFoodLevel());
        var armor = player.getAttribute(org.bukkit.attribute.Attribute.ARMOR);
        if (armor != null) result.addProperty("armor", armor.getValue());
        result.addProperty("xpLevel", player.getLevel());
        result.addProperty("gameMode", player.getGameMode().name());
        result.addProperty("ping", player.getPing());
        if (allowAudit) result.add("position", BridgeLocations.describe(player.getLocation()));
        if (afk != null && supported()) {
            try {
                if (afk.invoke(plugin, id) instanceof Boolean idle) result.addProperty("afk", idle);
            } catch (ReflectiveOperationException unavailable) {
                // The live AFK field is optional when no sampler is available.
            }
        }
        return result;
    }
}
