package io.github.lvlahti.finderbridge;

import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.HashSet;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Pattern;
import com.destroystokyo.paper.event.player.PlayerConnectionCloseEvent;
import io.papermc.paper.event.player.AsyncPlayerSpawnLocationEvent;
import org.bukkit.Location;
import org.bukkit.entity.Player;
import org.bukkit.event.Event;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerTeleportEvent;
import org.bukkit.plugin.Plugin;
import org.bukkit.plugin.java.JavaPlugin;

final class LoginTeleport implements Listener {
    private static final Pattern NAME = Pattern.compile("[a-zA-Z0-9_]{1,16}");
    private static final int MAX_FILE_BYTES = 256 * 1024;
    private final JavaPlugin plugin;
    private final Plugin authPlugin;
    private final AuthMeAccess auth;
    private final EssentialsAccess essentials;
    private final Path file;
    private final Set<UUID> handled = new HashSet<>();
    private final ConcurrentHashMap<UUID, Location> lastPositions = new ConcurrentHashMap<>();
    private volatile JsonObject rules;
    private boolean loginEvent;

    LoginTeleport(JavaPlugin plugin, Plugin authPlugin, AuthMeAccess auth, EssentialsAccess essentials,
                  Path file) throws IOException {
        this.plugin = plugin;
        this.authPlugin = authPlugin;
        this.auth = auth;
        this.essentials = essentials;
        this.file = file;
        if (Files.exists(file) && Files.size(file) > MAX_FILE_BYTES) throw new IOException("Login rules file is too large");
        rules = Files.exists(file) ? JsonParser.parseString(Files.readString(file)).getAsJsonObject() : new JsonObject();
        for (var entry : rules.entrySet()) {
            if ((!entry.getKey().equals("*") && !NAME.matcher(entry.getKey()).matches()) || !entry.getValue().isJsonObject()
                    || !Set.of("last", "home", "custom", "warp").contains(
                            BridgeHttp.text(entry.getValue().getAsJsonObject(), "mode", 16))) {
                throw new IOException("Invalid login destination rule");
            }
        }
    }

    void registerAuthentication() {
        plugin.getServer().getPluginManager().registerEvents(this, plugin);
        if (authPlugin == null || !authPlugin.isEnabled() || auth == null) return;
        try {
            Class<? extends Event> type = authPlugin.getClass().getClassLoader()
                    .loadClass("fr.xephi.authme.events.LoginEvent").asSubclass(Event.class);
            var getPlayer = type.getMethod("getPlayer");
            plugin.getServer().getPluginManager().registerEvent(type, this, EventPriority.MONITOR, (listener, event) -> {
                try {
                    if (getPlayer.invoke(event) instanceof Player player) queue(player);
                } catch (ReflectiveOperationException failed) {
                    throw new org.bukkit.event.EventException(failed);
                }
            }, plugin, true);
            loginEvent = true;
        } catch (ReflectiveOperationException | LinkageError incompatible) {
            plugin.getLogger().warning("Post-login teleport could not subscribe to the AuthMe login event.");
        }
    }

    @EventHandler(priority = EventPriority.LOWEST)
    public void rememberPosition(AsyncPlayerSpawnLocationEvent event) {
        var profile = event.getConnection().getProfile();
        if (profile.getId() == null || profile.getName() == null) return;
        var rule = ruleFor(profile.getName());
        if (rule != null && "last".equals(rule.get("mode").getAsString())) {
            lastPositions.put(profile.getId(), event.getSpawnLocation().clone());
        }
    }

    @EventHandler
    public void connectionClosed(PlayerConnectionCloseEvent event) {
        lastPositions.remove(event.getPlayerUniqueId());
    }

    private JsonObject ruleFor(String username) {
        var current = rules;
        var rule = current.getAsJsonObject(username.toLowerCase(Locale.ROOT));
        return rule != null ? rule : current.getAsJsonObject("*");
    }

    void queue(Player player) {
        plugin.getServer().getScheduler().runTask(plugin, () -> {
            var id = player.getUniqueId();
            if (!player.isOnline() || plugin.getServer().getPlayer(id) != player || handled.contains(id)) return;
            if (authPlugin != null && authPlugin.isEnabled() && (auth == null || !auth.isAuthenticated(player))) return;
            handled.add(id);
            var last = lastPositions.remove(id);
            var rule = ruleFor(player.getName());
            if (rule == null) return;
            Location point;
            try {
                if (essentialsAvailable() && essentials.jailed(id)) return;
                point = switch (rule.get("mode").getAsString()) {
                    case "last" -> last != null && !last.equals(player.getLocation()) ? last : null;
                    case "home" -> essentialsAvailable() ? essentials.home(id, "") : null;
                    case "warp" -> essentialsAvailable() ? essentials.warp(rule.get("warp").getAsString()) : null;
                    case "custom" -> BridgeLocations.read(plugin.getServer(), rule);
                    default -> null;
                };
            } catch (BridgeHttp.Failure | IllegalStateException unavailable) {
                return;
            }
            if (point != null && point.isWorldLoaded()) {
                player.teleportAsync(point, PlayerTeleportEvent.TeleportCause.PLUGIN);
            }
        });
    }

    void quit(Player player) {
        handled.remove(player.getUniqueId());
        lastPositions.remove(player.getUniqueId());
    }

    private boolean essentialsAvailable() {
        return essentials != null && essentials.enabled();
    }

    JsonObject execute(JsonObject request) {
        if (BridgeHttp.text(request, "action", 24).equals("login-teleport-write")) write(request);
        var result = new JsonObject();
        result.addProperty("protocol", 1);
        result.add("rules", rules.deepCopy());
        result.addProperty("essentials", essentialsAvailable());
        result.addProperty("authMeWarning", authPlugin != null && authPlugin.isEnabled() && !loginEvent);
        result.add("warps", essentialsAvailable() ? essentials.locations().get("warps") : JsonNull.INSTANCE);
        return result;
    }

    private void write(JsonObject request) {
        String target = BridgeHttp.text(request, "target", 16).toLowerCase(Locale.ROOT);
        if (!target.equals("*") && !NAME.matcher(target).matches()) throw new BridgeHttp.Failure(400);
        String mode = BridgeHttp.text(request, "mode", 16);
        var updated = rules.deepCopy();
        if (mode.equals("inherit") && !target.equals("*")) {
            updated.remove(target);
        } else {
            var rule = new JsonObject();
            switch (mode) {
                case "last" -> { }
                case "home" -> {
                    if (!essentialsAvailable()) throw new BridgeHttp.Failure(403);
                }
                case "warp" -> {
                    if (!essentialsAvailable()) throw new BridgeHttp.Failure(403);
                    String warp = BridgeHttp.text(request, "warp", 64);
                    essentials.warp(warp);
                    rule.addProperty("warp", warp);
                }
                case "custom" -> {
                    var point = BridgeLocations.read(plugin.getServer(), request);
                    if (point.getY() < point.getWorld().getMinHeight() || point.getY() >= point.getWorld().getMaxHeight()) {
                        throw new BridgeHttp.Failure(400);
                    }
                    rule = BridgeLocations.describe(point);
                }
                default -> throw new BridgeHttp.Failure(400);
            }
            rule.addProperty("mode", mode);
            updated.add(target, rule);
        }
        try {
            String saved = updated.toString();
            if (saved.getBytes(java.nio.charset.StandardCharsets.UTF_8).length > MAX_FILE_BYTES) {
                throw new BridgeHttp.Failure(400);
            }
            Path temporary = Files.createTempFile(file.getParent(), "login-teleport-", ".tmp");
            try {
                Files.writeString(temporary, saved);
                Files.move(temporary, file, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } finally {
                Files.deleteIfExists(temporary);
            }
            rules = updated;
        } catch (IOException failed) {
            throw new IllegalStateException("Could not save post-login teleport settings", failed);
        }
    }
}
