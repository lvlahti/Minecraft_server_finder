package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.number;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.nio.file.Path;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.function.BiConsumer;
import org.bukkit.OfflinePlayer;
import org.bukkit.Server;

/** Known profiles, accessed on the server thread. */
final class PlayerDirectory {
    private static final int PAGE_SIZE = 40;
    private record Profile(UUID id, String name) {}

    private final Server server;
    private final Path archiveFile;
    private Set<UUID> archived = Set.of();
    private final Map<String, Set<UUID>> names = new HashMap<>();
    private Map<UUID, Profile> known;
    private List<Profile> sorted;
    private List<Profile> matches;
    private Set<UUID> lastOnline = Set.of();
    private String lastQuery = "";
    private boolean lastArchived;
    private String lastScope = "";

    PlayerDirectory(Server server) {
        this.server = server;
        archiveFile = null;
    }

    PlayerDirectory(Server server, Path archiveFile) throws IOException {
        this.server = server;
        this.archiveFile = archiveFile;
        try {
            var saved = BridgeData.read(archiveFile, new JsonArray()).getAsJsonArray();
            var records = new HashSet<UUID>();
            for (var id : saved) {
                records.add(UUID.fromString(id.getAsString()));
            }
            archived = Set.copyOf(records);
        } catch (IllegalArgumentException | IllegalStateException invalid) {
            throw new IOException("Invalid archived profiles file", invalid);
        }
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
            Profile previous = known.put(profile.id(), profile);
            if (!profile.equals(previous)) {
                if (previous != null) {
                    String key = previous.name().toLowerCase(Locale.ROOT);
                    var ids = names.get(key);
                    ids.remove(previous.id());
                    if (ids.isEmpty()) names.remove(key);
                }
                names.computeIfAbsent(profile.name().toLowerCase(Locale.ROOT), key -> new HashSet<>()).add(profile.id());
                sorted = null;
                matches = null;
            }
        }
    }

    void joined(OfflinePlayer player) {
        remember(player);
        if (archived.contains(player.getUniqueId())) {
            try {
                setArchived(player.getUniqueId(), false);
            } catch (BridgeHttp.Failure error) {
                server.getLogger().warning("Could not restore a rejoined profile to Finder's offline directory.");
            }
        }
    }

    private boolean isArchived(UUID id) {
        if (!archived.contains(id)) {
            return false;
        }
        var active = server.getPlayer(id);
        return active == null || !active.isOnline();
    }

    JsonObject changeArchive(JsonObject request) {
        UUID id = BridgeHttp.uuid(text(request, "uuid", 36), 400);
        String action = text(request, "action", 10);
        boolean hide = switch (action) {
            case "archive" -> true;
            case "restore" -> false;
            default -> throw new BridgeHttp.Failure(400);
        };
        load();
        var profile = known.get(id);
        if (profile == null || !profile.name().equals(text(request, "name", 32))) {
            throw new BridgeHttp.Failure(404);
        }
        var online = server.getPlayer(id);
        if (hide && online != null && online.isOnline()) {
            throw new BridgeHttp.Failure(409, "profile-online");
        }
        setArchived(id, hide);
        var result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("uuid", id.toString());
        result.addProperty("archived", hide);
        return result;
    }

    private void setArchived(UUID id, boolean hide) {
        var next = new HashSet<>(archived);
        if (!(hide ? next.add(id) : next.remove(id))) {
            return;
        }
        if (archiveFile != null) {
            var ids = new JsonArray();
            next.stream().sorted().forEach(entry -> ids.add(entry.toString()));
            try {
                BridgeData.write(archiveFile, ids);
            } catch (IOException error) {
                throw new BridgeHttp.Failure(503, "profile-save");
            }
        }
        archived = Set.copyOf(next);
        matches = null;
    }

    OfflinePlayer find(UUID id) {
        var online = server.getPlayer(id);
        if (online != null && online.isOnline()) {
            return online;
        }
        load();
        return known.containsKey(id) && !isArchived(id) ? server.getOfflinePlayer(id) : null;
    }

    String uniqueName(UUID id) {
        load();
        var profile = known.get(id);
        if (profile == null || profile.name().isEmpty() || isArchived(id)) {
            throw new BridgeHttp.Failure(404);
        }
        if (!id.equals(uniqueId(profile.name()))) {
            throw new BridgeHttp.Failure(409, "ambiguous-profile");
        }
        return profile.name();
    }

    UUID uniqueId(String name) {
        load();
        UUID match = null;
        for (UUID id : names.getOrDefault(name.toLowerCase(Locale.ROOT), Set.of())) {
            if (!isArchived(id)) {
                if (match != null) {
                    return null;
                }
                match = id;
            }
        }
        return match;
    }

    JsonObject page(JsonObject request) {
        return page(request, (row, id) -> {});
    }

    JsonObject page(JsonObject request, BiConsumer<JsonObject, UUID> addMetadata) {
        return page(request, addMetadata, "offline", false);
    }

    JsonObject statusPage(JsonObject request) {
        String scope = text(request, "scope", 7);
        if (!Set.of("all", "online", "offline").contains(scope)) throw new BridgeHttp.Failure(400);
        return page(request, (row, id) -> {}, scope, true);
    }

    private JsonObject page(JsonObject request, BiConsumer<JsonObject, UUID> addMetadata, String scope, boolean statusPage) {
        double requestedOffset = number(request, "offset");
        if (requestedOffset < 0 || requestedOffset > Integer.MAX_VALUE || requestedOffset % PAGE_SIZE != 0) {
            throw new BridgeHttp.Failure(400);
        }
        String query = text(request, "query", 100).strip().toLowerCase(Locale.ROOT);
        boolean showArchived = !statusPage && request.has("archived") && BridgeHttp.flag(request, "archived");
        load();
        if (sorted == null) {
            sorted = known.values().stream()
                    .sorted(Comparator.comparing(Profile::name, String.CASE_INSENSITIVE_ORDER)
                            .thenComparing(Profile::id))
                    .toList();
        }
        var onlineIds = new HashSet<UUID>();
        server.getOnlinePlayers().forEach(player -> onlineIds.add(player.getUniqueId()));
        if (matches == null || !lastQuery.equals(query) || lastArchived != showArchived || !lastScope.equals(scope)
                || !lastOnline.equals(onlineIds)) {
            matches = sorted.stream().filter(profile -> switch (scope) {
                case "online" -> onlineIds.contains(profile.id());
                case "offline" -> !onlineIds.contains(profile.id());
                default -> true;
            }).filter(profile -> (onlineIds.contains(profile.id()) || archived.contains(profile.id()) == showArchived)
                    && (query.isEmpty()
                    || profile.name().toLowerCase(Locale.ROOT).contains(query) || profile.id().toString().contains(query)))
                    .toList();
            lastQuery = query;
            lastScope = scope;
            lastOnline = onlineIds;
            lastArchived = showArchived;
        }
        int lastOffset = (Math.max(0, matches.size() - 1) / PAGE_SIZE) * PAGE_SIZE;
        int offset = Math.min((int) requestedOffset, lastOffset);
        JsonArray rows = new JsonArray();
        for (int i = offset; i < matches.size() && i - offset < PAGE_SIZE; i++) {
            var profile = matches.get(i);
            JsonObject row = new JsonObject();
            row.addProperty("uuid", profile.id().toString());
            row.addProperty("name", profile.name());
            if (statusPage) {
                row.addProperty("online", onlineIds.contains(profile.id()));
            } else if (!showArchived) {
                addMetadata.accept(row, profile.id());
            }
            rows.add(row);
        }
        JsonObject result = new JsonObject();
        result.addProperty("protocol", statusPage ? 2 : 1);
        result.addProperty("offset", offset);
        result.addProperty("total", matches.size());
        result.add("players", rows);
        return result;
    }
}
