package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.flag;
import static io.github.lvlahti.finderbridge.BridgeHttp.integer;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import net.luckperms.api.LuckPerms;
import net.luckperms.api.LuckPermsProvider;
import net.luckperms.api.context.Context;
import net.luckperms.api.model.PermissionHolder;
import net.luckperms.api.model.data.DataMutateResult;
import net.luckperms.api.model.group.Group;
import net.luckperms.api.model.user.User;
import net.luckperms.api.node.Node;
import net.luckperms.api.node.types.DisplayNameNode;
import net.luckperms.api.node.types.InheritanceNode;
import net.luckperms.api.node.types.WeightNode;
import net.luckperms.api.track.Track;
import org.bukkit.plugin.Plugin;
import org.bukkit.entity.Player;

/** Typed LuckPerms operations. Storage futures run outside the Minecraft server thread. */
final class LuckPermsAccess {
    private static final int PAGE = 40;
    private static final Comparator<Context> CONTEXT_ORDER = Comparator.comparing(Context::getKey).thenComparing(Context::getValue);
    private final Plugin plugin;
    private final LuckPerms api;

    private LuckPermsAccess(Plugin plugin, LuckPerms api) {
        this.plugin = plugin;
        this.api = api;
    }

    static LuckPermsAccess detect(Plugin plugin) {
        if (plugin == null || !plugin.isEnabled()) return null;
        try {
            return new LuckPermsAccess(plugin, LuckPermsProvider.get());
        } catch (IllegalStateException | LinkageError unavailable) {
            return null;
        }
    }

    boolean enabled() {
        return plugin.isEnabled();
    }

    Set<String> activeGroups(Player player) {
        if (!enabled()) return Set.of();
        try {
            var adapter = api.getPlayerAdapter(Player.class);
            return adapter.getUser(player).getInheritedGroups(adapter.getQueryOptions(player)).stream()
                    .map(Group::getName).collect(java.util.stream.Collectors.toUnmodifiableSet());
        } catch (IllegalStateException unavailable) {
            return Set.of();
        }
    }

    Set<String> groupNames() {
        if (!enabled()) return Set.of();
        return api.getGroupManager().getLoadedGroups().stream()
                .map(Group::getName).collect(java.util.stream.Collectors.toUnmodifiableSet());
    }

    Plugin plugin() {
        return plugin;
    }

    String role(UUID id) {
        if (!enabled()) return null;
        try {
            var manager = api.getUserManager();
            var loaded = manager.getUser(id);
            if (loaded != null) return loaded.getPrimaryGroup();
            User user = await(manager.loadUser(id));
            try {
                return user.getPrimaryGroup();
            } finally {
                manager.cleanupUser(user);
            }
        } catch (RuntimeException | LinkageError unavailable) {
            return null;
        }
    }

    synchronized JsonObject execute(String action, JsonObject request) {
        if (!enabled()) throw new BridgeHttp.Failure(403);
        return switch (action) {
            case "catalog" -> catalog();
            case "read-group" -> describe(group(key(request, "name")), request);
            case "read-user", "set-primary" -> withUser(action, request);
            case "set-node", "remove-node" -> {
                String target = text(request, "target", 5);
                if ("group".equals(target)) {
                    Group group = group(key(request, "name"));
                    writeNode(group, action, request);
                    await(api.getGroupManager().saveGroup(group));
                    yield describe(group, request);
                }
                if (!"user".equals(target)) throw new BridgeHttp.Failure(400);
                yield withUser(action, request);
            }
            case "group-create", "group-delete", "group-meta" -> changeGroup(action, request);
            case "track-create", "track-delete", "track-step" -> changeTrack(action, request);
            case "jail-policy", "jail-rule" -> jailPolicy(action, request);
            default -> throw new BridgeHttp.Failure(400);
        };
    }

    private static JsonObject response() {
        var response = new JsonObject();
        response.addProperty("protocol", 1);
        return response;
    }

    private JsonObject catalog() {
        var reply = response();
        var groups = new JsonArray();
        api.getGroupManager().getLoadedGroups().stream().sorted(Comparator.comparing(Group::getName))
                .forEach(entry -> groups.add(groupInfo(entry)));
        reply.add("groups", groups);
        var tracks = new JsonArray();
        api.getTrackManager().getLoadedTracks().stream().sorted(Comparator.comparing(Track::getName)).forEach(track -> {
            var row = new JsonObject();
            row.addProperty("name", track.getName());
            var sequence = new JsonArray();
            track.getGroups().forEach(sequence::add);
            row.add("groups", sequence);
            tracks.add(row);
        });
        reply.add("tracks", tracks);
        return reply;
    }

    private static JsonObject groupInfo(Group group) {
        var row = new JsonObject();
        row.addProperty("name", group.getName());
        row.addProperty("displayName", group.getDisplayName());
        if (group.getWeight().isPresent()) row.addProperty("weight", group.getWeight().getAsInt());
        return row;
    }

    private JsonObject withUser(String action, JsonObject request) {
        var manager = api.getUserManager();
        UUID id;
        if (request.has("uuid")) {
            id = BridgeHttp.uuid(text(request, "uuid", 36), 400);
        } else {
            id = await(manager.lookupUniqueId(text(request, "name", 32)));
            if (id == null) throw new BridgeHttp.Failure(404, "luckperms-user");
        }
        User cached = manager.getUser(id);
        User user = cached != null ? cached : await(manager.loadUser(id));
        try {
            if (action.equals("set-primary")) {
                String expected = text(request, "expected", 64);
                replaceRole(user, expected, group(key(request, "group")));
                await(manager.saveUser(user));
            } else if (action.equals("set-node") || action.equals("remove-node")) {
                writeNode(user, action, request);
                await(manager.saveUser(user));
            }
            return describe(user, request);
        } finally {
            if (cached == null) manager.cleanupUser(user);
        }
    }

    private static void replaceRole(User user, String expected, Group target) {
        String current = user.getPrimaryGroup();
        if (!current.equals(expected)) throw new BridgeHttp.Failure(409, "luckperms-stale-role");
        if (current.equals(target.getName())) return;
        var data = user.data();
        var before = data.toCollection().stream()
                .filter(InheritanceNode.class::isInstance).map(InheritanceNode.class::cast)
                .filter(node -> node.getGroupName().equals(current) && node.getValue()
                        && node.getContexts().isEmpty() && !node.hasExpiry())
                .findFirst().orElse(null);
        var after = InheritanceNode.builder(target).build();
        boolean added = data.add(after).wasSuccessful();
        boolean removed = before != null && data.remove(before).wasSuccessful();
        boolean applied = false;
        boolean changed = false;
        try {
            var result = user.setPrimaryGroup(target.getName());
            changed = result == DataMutateResult.SUCCESS;
            applied = (changed || result == DataMutateResult.FAIL_ALREADY_HAS)
                    && user.getPrimaryGroup().equals(target.getName());
        } catch (IllegalStateException unavailable) {
            // Restore membership when the plugin refuses to set the primary group.
        } finally {
            if (!applied) {
                if (removed) data.add(before);
                if (added) data.remove(after);
                if (changed) user.setPrimaryGroup(current);
            }
        }
        if (!applied) throw new BridgeHttp.Failure(409, "luckperms-primary-policy");
    }

    private JsonObject changeGroup(String action, JsonObject request) {
        String name = key(request, "name");
        var manager = api.getGroupManager();
        if (action.equals("group-create")) {
            if (manager.getGroup(name) != null) throw new BridgeHttp.Failure(409, "luckperms-exists");
            await(manager.createAndLoadGroup(name));
        } else if (action.equals("group-delete")) {
            if (name.equals("default")) throw new BridgeHttp.Failure(409, "luckperms-default");
            await(manager.deleteGroup(group(name)));
        } else {
            Group group = group(name);
            Node weight = request.has("weight")
                    ? WeightNode.builder(integer(request, "weight", Integer.MIN_VALUE, Integer.MAX_VALUE)).build() : null;
            String display = text(request, "display", 128).strip();
            Node displayName = display.isEmpty() ? null : DisplayNameNode.builder(display).build();
            group.data().clear(node -> node.getContexts().isEmpty() && !node.hasExpiry()
                    && (node instanceof DisplayNameNode || node instanceof WeightNode));
            if (displayName != null) group.data().add(displayName);
            if (weight != null) group.data().add(weight);
            await(manager.saveGroup(group));
        }
        return catalog();
    }

    private JsonObject changeTrack(String action, JsonObject request) {
        String name = key(request, "name");
        var manager = api.getTrackManager();
        Track track = manager.getTrack(name);
        if (action.equals("track-create")) {
            if (track != null) throw new BridgeHttp.Failure(409, "luckperms-exists");
            await(manager.createAndLoadTrack(name));
            return catalog();
        }
        if (track == null) throw new BridgeHttp.Failure(404, "luckperms-target");
        if (action.equals("track-delete")) {
            await(manager.deleteTrack(track));
        } else {
            String step = text(request, "step", 10);
            String nameInTrack = key(request, "group");
            List<String> order = track.getGroups();
            int index = order.indexOf(nameInTrack);
            switch (step) {
                case "append" -> {
                    if (!track.appendGroup(group(nameInTrack)).wasSuccessful()) {
                        throw new BridgeHttp.Failure(409, "luckperms-exists");
                    }
                }
                case "remove" -> {
                    if (!track.removeGroup(nameInTrack).wasSuccessful()) throw new BridgeHttp.Failure(404, "luckperms-target");
                }
                case "up", "down" -> {
                    int destination = step.equals("up") ? index - 1 : index + 1;
                    if (index < 0 || destination < 0 || destination >= order.size()) throw new BridgeHttp.Failure(400);
                    Group moved = group(nameInTrack);
                    track.removeGroup(moved);
                    track.insertGroup(moved, destination);
                }
                default -> throw new BridgeHttp.Failure(400);
            }
            await(manager.saveTrack(track));
        }
        return catalog();
    }

    private JsonObject jailPolicy(String action, JsonObject request) {
        Group group = group(key(request, "name"));
        if (action.equals("jail-rule")) {
            String permission = text(request, "key", 128).toLowerCase(Locale.ROOT);
            String mode = text(request, "mode", 8);
            if (!jailPermission(permission) || !List.of("inherit", "allow", "deny").contains(mode)) {
                throw new BridgeHttp.Failure(400);
            }
            group.data().clear(node -> node.getKey().equals(permission) && node.getContexts().isEmpty() && !node.hasExpiry());
            if (!mode.equals("inherit")) group.data().add(Node.builder(permission).value(mode.equals("allow")).build());
            await(api.getGroupManager().saveGroup(group));
        }
        var response = response();
        var rules = new JsonObject();
        group.data().toCollection().stream().filter(node -> node.getContexts().isEmpty() && !node.hasExpiry())
                .filter(node -> jailPermission(node.getKey())).forEach(node -> rules.addProperty(node.getKey(), node.getValue()));
        response.add("rules", rules);
        return response;
    }

    private static boolean jailPermission(String key) {
        return List.of("essentials.jail.exempt", "essentials.jail.notify", "essentials.jail.allow-break",
                       "essentials.jail.allow-place", "essentials.jail.allow-interact",
                       "essentials.jail.allow-block-damage", "essentials.togglejail.offline").contains(key)
                || key.matches("essentials\\.jail\\.allow\\.[a-z0-9_:-]+");
    }

    private static JsonObject describe(PermissionHolder holder, JsonObject request) {
        var reply = response();
        if (holder instanceof User user) {
            reply.addProperty("uuid", user.getUniqueId().toString());
            reply.addProperty("name", user.getUsername() == null ? user.getUniqueId().toString() : user.getUsername());
            reply.addProperty("primary", user.getPrimaryGroup());
        } else {
            reply.add("group", groupInfo((Group) holder));
        }
        int start = request.has("offset") ? integer(request, "offset", 0, Integer.MAX_VALUE) : 0;
        if (start % PAGE != 0) throw new BridgeHttp.Failure(400);
        String query = request.has("filter") ? text(request, "filter", 100).toLowerCase(Locale.ROOT) : "";
        List<Node> nodes = holder.data().toCollection().stream()
                .filter(node -> node.getKey().toLowerCase(Locale.ROOT).contains(query))
                .sorted(Comparator.comparing(Node::getKey).thenComparing(node -> node.getContexts().toString()))
                .toList();
        int offset = Math.min(start, Math.max(0, (nodes.size() - 1) / PAGE) * PAGE);
        var selected = new JsonArray();
        nodes.subList(offset, Math.min(offset + PAGE, nodes.size())).forEach(node -> selected.add(nodeInfo(node)));
        reply.addProperty("offset", offset);
        reply.addProperty("total", nodes.size());
        reply.add("nodes", selected);
        return reply;
    }

    private static JsonObject nodeInfo(Node node) {
        var result = new JsonObject();
        result.addProperty("key", node.getKey());
        result.addProperty("value", node.getValue());
        result.addProperty("type", node.getType().name());
        if (node.hasExpiry()) result.addProperty("expires", node.getExpiry().toString());
        var contexts = new JsonArray();
        node.getContexts().toSet().stream().sorted(CONTEXT_ORDER).forEach(context -> {
            var pair = new JsonObject();
            pair.addProperty("key", context.getKey());
            pair.addProperty("value", context.getValue());
            contexts.add(pair);
        });
        result.add("contexts", contexts);
        result.addProperty("id", UUID.nameUUIDFromBytes(result.toString().getBytes(StandardCharsets.UTF_8)).toString());
        return result;
    }

    private void writeNode(PermissionHolder holder, String action, JsonObject request) {
        Node previous = null;
        if (action.equals("remove-node") || request.has("nodeId")) {
            String id = text(request, "nodeId", 36);
            previous = holder.data().toCollection().stream()
                    .filter(node -> nodeInfo(node).get("id").getAsString().equals(id)).findFirst().orElse(null);
            if (previous == null) throw new BridgeHttp.Failure(409, "luckperms-stale-node");
        }
        if (action.equals("remove-node")) {
            if (!holder.data().remove(previous).wasSuccessful()) throw new BridgeHttp.Failure(409, "luckperms-stale-node");
            return;
        }
        Node newNode = buildNode(request, previous);
        if (newNode instanceof InheritanceNode inherit && newNode.getValue()) {
            Group parent = group(inherit.getGroupName());
            if (holder instanceof Group child && reaches(parent, child.getName(), new java.util.HashSet<>())) {
                throw new BridgeHttp.Failure(409, "luckperms-cycle");
            }
        }
        if (previous != null && !holder.data().remove(previous).wasSuccessful()) {
            throw new BridgeHttp.Failure(409, "luckperms-stale-node");
        }
        if (!holder.data().add(newNode).wasSuccessful()) {
            if (previous != null) holder.data().add(previous);
            throw new BridgeHttp.Failure(409, "luckperms-exists");
        }
    }

    private boolean reaches(Group group, String target, java.util.Set<String> visited) {
        var pending = new java.util.ArrayDeque<Group>();
        pending.add(group);
        while (!pending.isEmpty()) {
            Group current = pending.removeFirst();
            if (current.getName().equals(target)) return true;
            if (!visited.add(current.getName())) continue;
            for (Node node : current.data().toCollection()) {
                if (node instanceof InheritanceNode parent && parent.getValue() && !parent.hasExpired()) {
                    Group linked = api.getGroupManager().getGroup(parent.getGroupName());
                    if (linked != null) pending.add(linked);
                }
            }
        }
        return false;
    }

    private static Node buildNode(JsonObject request, Node previous) {
        try {
            var builder = Node.builder(text(request, "key", 240).strip()).value(flag(request, "value"));
            var contexts = request.get("contexts");
            if (contexts != null) {
                if (!contexts.isJsonArray() || contexts.getAsJsonArray().size() > 12) throw new BridgeHttp.Failure(400);
                for (var entry : contexts.getAsJsonArray()) {
                    if (!entry.isJsonObject()) throw new BridgeHttp.Failure(400);
                    builder.withContext(text(entry.getAsJsonObject(), "key", 48), text(entry.getAsJsonObject(), "value", 128));
                }
            }
            if (request.has("minutes")) {
                builder.expiry(Instant.now().plusSeconds(60L * integer(request, "minutes", 1, Integer.MAX_VALUE)));
            } else if (request.has("keepExpiry") && flag(request, "keepExpiry") && previous != null && previous.hasExpiry()) {
                if (previous.hasExpired()) throw new BridgeHttp.Failure(409, "luckperms-stale-node");
                builder.expiry(previous.getExpiry());
            }
            return builder.build();
        } catch (IllegalArgumentException invalid) {
            throw new BridgeHttp.Failure(400, "luckperms-node");
        }
    }

    private Group group(String name) {
        Group group = api.getGroupManager().getGroup(name);
        if (group == null) throw new BridgeHttp.Failure(404, "luckperms-target");
        return group;
    }

    private static String key(JsonObject request, String field) {
        String key = text(request, field, 64).strip().toLowerCase(Locale.ROOT);
        if (!key.matches("[-a-z0-9_.]{1,64}")) throw new BridgeHttp.Failure(400, "luckperms-name");
        return key;
    }

    private static <T> T await(CompletableFuture<T> future) {
        try {
            return future.get(3, TimeUnit.SECONDS);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new BridgeHttp.Failure(503, "luckperms-storage");
        } catch (ExecutionException | TimeoutException unavailable) {
            throw new BridgeHttp.Failure(503, "luckperms-storage");
        }
    }
}
