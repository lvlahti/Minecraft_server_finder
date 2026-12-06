package io.github.lvlahti.finderbridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.bukkit.Server;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerPortalEvent;
import org.bukkit.event.player.PlayerTeleportEvent;

final class DimensionAccess implements Listener {
    private static final Rule DEFAULT = new Rule(true, Set.of(), Set.of());
    private static final int SETTINGS_BYTES = 192 * 1024;
    private final Server server;
    private final LuckPermsAccess luckPerms;
    private final Path file;
    private Map<UUID, Rule> rules;

    record Rule(boolean allowed, Set<String> players, Set<String> groups) {
        boolean admits(UUID id, String name, Set<String> memberships) {
            return allowed || players.contains(id.toString()) || players.contains(name.toLowerCase(Locale.ROOT))
                    || memberships.stream().anyMatch(groups::contains);
        }
    }

    DimensionAccess(Server server, LuckPermsAccess luckPerms, Path file) throws IOException {
        this.server = server;
        this.luckPerms = luckPerms;
        this.file = file;
        if (Files.exists(file) && Files.size(file) > SETTINGS_BYTES) throw new IOException("Too many dimension rules");
        var stored = BridgeData.read(file, new JsonObject()).getAsJsonObject();
        var loaded = new HashMap<UUID, Rule>();
        for (var entry : stored.entrySet()) {
            var value = entry.getValue().getAsJsonObject();
            loaded.put(UUID.fromString(entry.getKey()), new Rule(BridgeHttp.flag(value, "allowed"),
                    entries(value.getAsJsonArray("players"), "player"), entries(value.getAsJsonArray("groups"), "group")));
        }
        rules = loaded;
    }

    @EventHandler(priority = EventPriority.HIGHEST, ignoreCancelled = true)
    public void onTeleport(PlayerTeleportEvent event) {
        check(event);
    }

    @EventHandler(priority = EventPriority.HIGHEST, ignoreCancelled = true)
    public void onPortal(PlayerPortalEvent event) {
        check(event);
    }

    private void check(PlayerTeleportEvent event) {
        var destination = event.getTo();
        if (destination == null || destination.getWorld() == null) return;
        var world = destination.getWorld();
        if (world.equals(event.getFrom().getWorld())) return;
        Rule rule = rules.getOrDefault(world.getUID(), DEFAULT);
        Player player = event.getPlayer();
        if (rule.admits(player.getUniqueId(), player.getName(), Set.of())) return;
        if (luckPerms != null && !rule.groups().isEmpty()
                && rule.admits(player.getUniqueId(), player.getName(), luckPerms.activeGroups(player))) return;
        event.setCancelled(true);
        player.sendActionBar(net.kyori.adventure.text.Component.text("You do not have permission to enter " + world.getName() + "."));
    }

    JsonObject execute(JsonObject request) {
        if (BridgeHttp.text(request, "action", 24).equals("dimension-write")) {
            UUID id = BridgeLocations.world(server, request).getUID();
            Rule original = rules.getOrDefault(id, DEFAULT);
            Rule updated;
            String setting = BridgeHttp.text(request, "setting", 20);
            if (setting.equals("allowed")) {
                updated = new Rule(BridgeHttp.flag(request, "value"), original.players(), original.groups());
            } else {
                String kind = BridgeHttp.text(request, "kind", 10);
                String name = identity(BridgeHttp.text(request, "value", 64), kind);
                boolean add = setting.equals("add");
                if (!add && !setting.equals("remove")) throw new BridgeHttp.Failure(400);
                if (add && kind.equals("group") && (luckPerms == null || !luckPerms.groupNames().contains(name))) {
                    throw new BridgeHttp.Failure(404, "group-unavailable");
                }
                var list = new LinkedHashSet<>(kind.equals("player") ? original.players() : original.groups());
                if (add) list.add(name);
                else list.remove(name);
                updated = kind.equals("player") ? new Rule(original.allowed(), Set.copyOf(list), original.groups())
                        : new Rule(original.allowed(), original.players(), Set.copyOf(list));
            }
            var next = new HashMap<>(rules);
            if (updated.equals(DEFAULT)) next.remove(id);
            else next.put(id, updated);
            var data = new JsonObject();
            next.forEach((world, rule) -> data.add(world.toString(), describe(rule)));
            try {
                if (data.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8).length > SETTINGS_BYTES) {
                    throw new BridgeHttp.Failure(400);
                }
                BridgeData.write(file, data);
            } catch (IOException unavailable) {
                throw new IllegalStateException(unavailable);
            }
            rules = next;
        }
        var result = new JsonObject();
        result.addProperty("protocol", 1);
        var worlds = new JsonArray();
        for (var world : server.getWorlds()) {
            var row = describe(rules.getOrDefault(world.getUID(), DEFAULT));
            row.addProperty("uuid", world.getUID().toString());
            row.addProperty("name", world.getName());
            row.addProperty("dimension", world.getKey().toString());
            worlds.add(row);
        }
        result.add("worlds", worlds);
        result.add("availableGroups", values(luckPerms == null ? Set.of() : luckPerms.groupNames()));
        return result;
    }

    private static String identity(String text, String kind) {
        String value = text.trim().toLowerCase(Locale.ROOT);
        if (kind.equals("player")) {
            if (value.matches("[a-z0-9_]{1,16}")) return value;
            return BridgeHttp.uuid(value, 400).toString();
        }
        if (kind.equals("group") && value.matches("[a-z0-9_][a-z0-9_.-]{0,63}")) return value;
        throw new BridgeHttp.Failure(400);
    }

    private static Set<String> entries(JsonArray entries, String kind) {
        var values = new LinkedHashSet<String>();
        for (var entry : entries) values.add(identity(entry.getAsString(), kind));
        return Set.copyOf(values);
    }

    private static JsonObject describe(Rule rule) {
        var result = new JsonObject();
        result.addProperty("allowed", rule.allowed());
        result.add("players", values(rule.players()));
        result.add("groups", values(rule.groups()));
        return result;
    }

    private static JsonArray values(Set<String> values) {
        var result = new JsonArray();
        var sorted = new ArrayList<>(values);
        sorted.sort(Comparator.naturalOrder());
        sorted.forEach(result::add);
        return result;
    }
}
