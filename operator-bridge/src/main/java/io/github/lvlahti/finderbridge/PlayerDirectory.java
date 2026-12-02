package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.number;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.bukkit.OfflinePlayer;
import org.bukkit.Server;

/** Known profiles, accessed on the server thread. */
final class PlayerDirectory {
    private static final int PAGE_SIZE = 40;
    private record Profile(UUID id, String name) {}

    private final Server server;
    private Map<UUID, Profile> known;
    private List<Profile> sorted;
    private List<Profile> matches;
    private Set<UUID> lastOnline = Set.of();
    private String lastQuery = "";

    PlayerDirectory(Server server) {
        this.server = server;
    }

    private void load() {
        if (known == null) {
            known = new HashMap<>();
            for (var player : server.getOfflinePlayers()) {
                remember(player);
            }
            server.getOnlinePlayers().forEach(this::remember);
        }
    }

    void remember(OfflinePlayer player) {
        if (known != null) {
            String name = player.getName();
            var profile = new Profile(player.getUniqueId(), name == null ? "" : name);
            if (!profile.equals(known.put(profile.id(), profile))) {
                sorted = null;
                matches = null;
            }
        }
    }

    OfflinePlayer find(UUID id) {
        var online = server.getPlayer(id);
        if (online != null && online.isOnline()) {
            return online;
        }
        load();
        return known.containsKey(id) ? server.getOfflinePlayer(id) : null;
    }

    String uniqueName(UUID id) {
        load();
        var profile = known.get(id);
        if (profile == null || profile.name().isEmpty()) {
            throw new BridgeHttp.Failure(404);
        }
        for (var other : known.values()) {
            if (!id.equals(other.id()) && profile.name().equalsIgnoreCase(other.name())) {
                throw new BridgeHttp.Failure(409);
            }
        }
        return profile.name();
    }

    JsonObject page(JsonObject request) {
        double requestedOffset = number(request, "offset");
        if (requestedOffset < 0 || requestedOffset > Integer.MAX_VALUE || requestedOffset % PAGE_SIZE != 0) {
            throw new BridgeHttp.Failure(400);
        }
        String query = text(request, "query", 100).strip().toLowerCase(Locale.ROOT);
        load();
        if (sorted == null) {
            sorted = known.values().stream()
                    .sorted(Comparator.comparing(Profile::name, String.CASE_INSENSITIVE_ORDER)
                            .thenComparing(Profile::id))
                    .toList();
        }
        var onlineIds = new HashSet<UUID>();
        server.getOnlinePlayers().forEach(player -> onlineIds.add(player.getUniqueId()));
        if (matches == null || !lastQuery.equals(query) || !lastOnline.equals(onlineIds)) {
            matches = sorted.stream().filter(profile -> !onlineIds.contains(profile.id()) && (query.isEmpty()
                    || profile.name().toLowerCase(Locale.ROOT).contains(query) || profile.id().toString().contains(query)))
                    .toList();
            lastQuery = query;
            lastOnline = onlineIds;
        }
        int lastOffset = (Math.max(0, matches.size() - 1) / PAGE_SIZE) * PAGE_SIZE;
        int offset = Math.min((int) requestedOffset, lastOffset);
        JsonArray rows = new JsonArray();
        for (int i = offset; i < matches.size() && i - offset < PAGE_SIZE; i++) {
            var profile = matches.get(i);
            JsonObject row = new JsonObject();
            row.addProperty("uuid", profile.id().toString());
            row.addProperty("name", profile.name());
            rows.add(row);
        }
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("offset", offset);
        result.addProperty("total", matches.size());
        result.add("players", rows);
        return result;
    }
}
