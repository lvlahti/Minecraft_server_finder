package io.github.lvlahti.finderbridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.sk89q.worldedit.bukkit.BukkitAdapter;
import com.sk89q.worldedit.math.BlockVector2;
import com.sk89q.worldedit.math.BlockVector3;
import com.sk89q.worldguard.LocalPlayer;
import com.sk89q.worldguard.WorldGuard;
import com.sk89q.worldguard.bukkit.WorldGuardPlugin;
import com.sk89q.worldguard.domains.DefaultDomain;
import com.sk89q.worldguard.protection.flags.EnumFlag;
import com.sk89q.worldguard.protection.flags.Flag;
import com.sk89q.worldguard.protection.flags.FlagContext;
import com.sk89q.worldguard.protection.flags.InvalidFlagFormat;
import com.sk89q.worldguard.protection.flags.LocationFlag;
import com.sk89q.worldguard.protection.flags.RegionGroup;
import com.sk89q.worldguard.protection.flags.RegionGroupFlag;
import com.sk89q.worldguard.protection.managers.RegionManager;
import com.sk89q.worldguard.protection.managers.RemovalStrategy;
import com.sk89q.worldguard.protection.managers.storage.StorageException;
import com.sk89q.worldguard.protection.regions.GlobalProtectedRegion;
import com.sk89q.worldguard.protection.regions.ProtectedCuboidRegion;
import com.sk89q.worldguard.protection.regions.ProtectedPolygonalRegion;
import com.sk89q.worldguard.protection.regions.ProtectedRegion;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.Comparator;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import org.bukkit.OfflinePlayer;
import org.bukkit.World;

import static io.github.lvlahti.finderbridge.BridgeHttp.flag;
import static io.github.lvlahti.finderbridge.BridgeHttp.integer;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

final class WorldGuardControls {
    private final WorldGuardPlugin plugin;
    private final WorldGuard guard = WorldGuard.getInstance();

    WorldGuardControls(WorldGuardPlugin plugin) {
        this.plugin = plugin;
    }

    boolean enabled() {
        return plugin.isEnabled();
    }

    JsonObject execute(JsonObject request) {
        if (!enabled()) throw new BridgeHttp.Failure(403);
        var world = BridgeLocations.world(plugin.getServer(), request);
        var manager = guard.getPlatform().getRegionContainer().get(BukkitAdapter.adapt(world));
        if (manager == null) throw new BridgeHttp.Failure(404, "wg-world");
        String action = text(request, "action", 24);
        return switch (action) {
            case "wg-list", "wg-map" -> list(world, manager, request, action.equals("wg-map"));
            case "wg-detail" -> detail(world, require(manager, id(request, "id")), flag(request, "flags"));
            case "wg-define", "wg-redefine" -> define(world, manager, request, action.equals("wg-redefine"));
            case "wg-flags" -> flags(world, manager, request);
            case "wg-member" -> membership(world, manager, request);
            case "wg-options" -> options(world, manager, request);
            case "wg-delete" -> delete(manager, request);
            default -> throw new BridgeHttp.Failure(400);
        };
    }

    private static String id(JsonObject request, String field) {
        String value = text(request, field, 80).toLowerCase(Locale.ROOT);
        if (!ProtectedRegion.isValidId(value)) throw new BridgeHttp.Failure(400, "wg-id");
        return value;
    }

    private static ProtectedRegion require(RegionManager manager, String id) {
        if (id.equals(ProtectedRegion.GLOBAL_REGION) && !manager.hasRegion(id)) return new GlobalProtectedRegion(id);
        var region = manager.getRegion(id);
        if (region == null) throw new BridgeHttp.Failure(404, "wg-region");
        return region;
    }

    private JsonObject list(World world, RegionManager manager, JsonObject request, boolean map) {
        var reply = reply();
        var rows = new JsonArray();
        var regions = new ArrayList<>(manager.getRegions().values());
        if (map) {
            int border = WorldSelection.BORDER;
            var view = new ProtectedCuboidRegion("finder-map-view",
                    BlockVector3.at(integer(request, "minX", -border, border), world.getMinHeight(),
                            integer(request, "minZ", -border, border)),
                    BlockVector3.at(integer(request, "maxX", -border, border), world.getMaxHeight() - 1,
                            integer(request, "maxZ", -border, border)));
            var matches = manager.getApplicableRegions(view).getRegions().stream().filter(ProtectedRegion::isPhysicalArea)
                    .sorted(Comparator.comparingInt(ProtectedRegion::getPriority).reversed()
                            .thenComparing(ProtectedRegion::getId)).limit(129).toList();
            for (var region : matches.stream().limit(128).toList()) rows.add(summary(world, region, true));
            reply.addProperty("more", matches.size() > 128);
        } else {
            if (!manager.hasRegion(ProtectedRegion.GLOBAL_REGION)) regions.add(new GlobalProtectedRegion(ProtectedRegion.GLOBAL_REGION));
            String search = text(request, "search", 80).toLowerCase(Locale.ROOT);
            OfflinePlayer target = request.has("player")
                    ? plugin.getServer().getOfflinePlayer(BridgeHttp.uuid(text(request, "player", 36), 400)) : null;
            LocalPlayer subject = target == null ? null : target.isOnline()
                    ? plugin.wrapPlayer(target.getPlayer()) : plugin.wrapOfflinePlayer(target);
            var found = new ArrayList<JsonObject>();
            regions.sort(Comparator.comparing(ProtectedRegion::getId));
            int offset = integer(request, "offset", 0, Integer.MAX_VALUE);
            int total = 0;
            for (var region : regions) {
                if (!region.getId().contains(search)) continue;
                String relation = target == null ? "" : relation(region, target, subject);
                if (target != null && relation.isEmpty()) continue;
                if (total++ < offset || found.size() >= 60) continue;
                var row = summary(world, region, false);
                row.addProperty("relation", relation);
                found.add(row);
            }
            found.forEach(rows::add);
            reply.addProperty("total", total);
            reply.addProperty("offset", offset);
        }
        reply.add("regions", rows);
        return reply;
    }

    private static String relation(ProtectedRegion region, OfflinePlayer player, LocalPlayer subject) {
        for (var current = region; current != null; current = current.getParent()) {
            for (boolean owner : List.of(true, false)) {
                var domain = owner ? current.getOwners() : current.getMembers();
                boolean direct = domain.contains(player.getUniqueId())
                        || player.getName() != null && domain.contains(player.getName());
                boolean viaGroup = !direct && !domain.getGroups().isEmpty() && domain.contains(subject);
                if (direct || viaGroup) {
                    return (owner ? "Owner" : "Member") + (viaGroup ? " · Group" : "")
                            + (current == region ? "" : " · Inherited from " + current.getId());
                }
            }
        }
        return "";
    }

    private JsonObject summary(World world, ProtectedRegion region, boolean map) {
        var row = new JsonObject();
        row.addProperty("id", region.getId());
        row.addProperty("world", world.getUID().toString());
        row.addProperty("priority", region.getPriority());
        row.addProperty("type", region.getType().name());
        row.addProperty("ownerCount", region.getOwners().size());
        row.addProperty("memberCount", region.getMembers().size());
        var min = region.getMinimumPoint();
        var max = region.getMaximumPoint();
        if (region.isPhysicalArea()) {
            row.addProperty("minY", min.y());
            row.addProperty("maxY", max.y());
            if (map) {
                var points = region instanceof ProtectedCuboidRegion
                        ? List.of(BlockVector2.at(min.x(), min.z()), BlockVector2.at(max.x() + 1, min.z()),
                                BlockVector2.at(max.x() + 1, max.z() + 1), BlockVector2.at(min.x(), max.z() + 1))
                        : region.getPoints();
                row.add("points", WorldSelection.pointArray(points.stream().limit(96).toList()));
                var flags = new JsonObject();
                for (String name : List.of("pvp", "build", "entry", "tnt")) {
                    var value = guard.getFlagRegistry().get(name);
                    if (value != null) {
                        var own = region.getFlag(value);
                        if (own != null) flags.addProperty(name, own.toString().toLowerCase(Locale.ROOT));
                    }
                }
                row.add("quickFlags", flags);
            }
        }
        row.add("owners", domain(region.getOwners(), map ? 3 : 8));
        row.add("members", domain(region.getMembers(), map ? 6 : 8));
        if (region.getParent() != null) row.addProperty("parent", region.getParent().getId());
        return row;
    }

    private JsonArray domain(DefaultDomain domain, int limit) {
        var rows = new JsonArray();
        domain.getPlayers().stream().sorted().limit(limit).forEach(name -> contact(rows, "name", name, name));
        domain.getGroups().stream().sorted().limit(Math.max(0, limit - rows.size()))
                .forEach(name -> contact(rows, "group", name, name));
        domain.getUniqueIds().stream().sorted().limit(Math.max(0, limit - rows.size())).forEach(uuid -> {
            var player = plugin.getServer().getOfflinePlayer(uuid);
            contact(rows, "uuid", uuid.toString(), player.getName() == null ? uuid.toString() : player.getName());
        });
        return rows;
    }

    private static void contact(JsonArray rows, String kind, String key, String label) {
        var item = new JsonObject();
        item.addProperty("kind", kind);
        item.addProperty("key", key);
        item.addProperty("label", label);
        rows.add(item);
    }

    private JsonObject detail(World world, ProtectedRegion region, boolean includeFlags) {
        var reply = reply();
        var row = summary(world, region, true);
        row.add("owners", domain(region.getOwners(), 1000));
        row.add("members", domain(region.getMembers(), 1000));
        if (region instanceof ProtectedCuboidRegion) {
            row.add("selection", WorldSelection.pointArray(List.of(region.getMinimumPoint().toBlockVector2(),
                    region.getMaximumPoint().toBlockVector2())));
        } else if (region instanceof ProtectedPolygonalRegion) {
            row.add("selection", WorldSelection.pointArray(region.getPoints()));
        }
        reply.add("region", row);
        if (includeFlags) {
            var rows = new JsonArray();
            guard.getFlagRegistry().getAll().stream().filter(item -> !(item instanceof RegionGroupFlag))
                    .sorted(Comparator.comparing(Flag::getName)).forEach(item -> rows.add(describeFlag(region, item)));
            reply.add("flags", rows);
        }
        return reply;
    }

    private static <T> String format(Flag<T> flag, T value) {
        if (value instanceof Collection<?> items) {
            return String.join(", ", items.stream().map(Object::toString).sorted().toList());
        }
        if (value instanceof com.sk89q.worldedit.util.Location point) {
            return "%s,%s,%s,%s,%s".formatted(point.getX(), point.getY(), point.getZ(), point.getYaw(), point.getPitch());
        }
        return String.valueOf(flag.marshal(value));
    }

    private static <T> JsonObject describeFlag(ProtectedRegion region, Flag<T> flag) {
        var row = new JsonObject();
        row.addProperty("name", flag.getName());
        var value = region.getFlag(flag);
        if (value != null) row.addProperty("value", format(flag, value));
        for (var parent = region.getParent(); parent != null; parent = parent.getParent()) {
            var inherited = parent.getFlag(flag);
            if (inherited != null) {
                row.addProperty("inherited", format(flag, inherited));
                row.addProperty("parent", parent.getId());
                break;
            }
        }
        if (flag.getDefault() != null) row.addProperty("default", format(flag, flag.getDefault()));
        if (flag instanceof EnumFlag<?> option) {
            var values = new JsonArray();
            for (var item : option.getEnumClass().getEnumConstants()) values.add(item.name().toLowerCase(Locale.ROOT));
            row.add("choices", values);
        } else if (flag.getClass().getSimpleName().equals("StateFlag")) {
            var values = new JsonArray();
            values.add("allow");
            values.add("deny");
            row.add("choices", values);
        }
        if (flag.getRegionGroupFlag() != null) {
            row.addProperty("groupSupported", true);
            var group = region.getFlag(flag.getRegionGroupFlag());
            if (group != null) row.addProperty("group", group.name().toLowerCase(Locale.ROOT).replace("_", ""));
        }
        return row;
    }

    private JsonObject define(World world, RegionManager manager, JsonObject request, boolean replace) {
        String id = id(request, "id");
        if (id.equals(ProtectedRegion.GLOBAL_REGION) || manager.hasRegion(id) != replace) {
            throw new BridgeHttp.Failure(409, "wg-conflict");
        }
        var selection = WorldSelection.read(request, world);
        var points = selection.points();
        ProtectedRegion region = points.size() == 2
                ? new ProtectedCuboidRegion(id, points.getFirst().toBlockVector3(selection.low()),
                        points.getLast().toBlockVector3(selection.high()))
                : new ProtectedPolygonalRegion(id, points, selection.low(), selection.high());
        if (replace) {
            var old = require(manager, id);
            region.copyFrom(old);
            for (var child : manager.getRegions().values()) {
                if (child.getParent() == old) updateParent(child, region);
            }
        }
        manager.addRegion(region);
        save(manager);
        return detail(world, region, false);
    }

    private JsonObject flags(World world, RegionManager manager, JsonObject request) {
        if (!(request.get("ids") instanceof JsonArray ids) || ids.size() < 1 || ids.size() > 40) {
            throw new BridgeHttp.Failure(400);
        }
        var field = guard.getFlagRegistry().get(text(request, "flag", 100));
        if (field == null || field instanceof RegionGroupFlag) throw new BridgeHttp.Failure(400);
        boolean unset = flag(request, "unset");
        String input = unset ? "" : text(request, "value", 1200);
        String groupName = request.has("group") ? text(request, "group", 24) : "";
        RegionGroup group = null;
        if (!groupName.isEmpty()) {
            var groupFlag = field.getRegionGroupFlag();
            if (groupFlag == null || (group = groupFlag.detectValue(groupName)) == null) {
                throw new BridgeHttp.Failure(400, "wg-flag-value");
            }
        }
        var targets = new ArrayList<ProtectedRegion>();
        var values = new ArrayList<Object>();
        var seen = new HashSet<String>();
        for (var item : ids) {
            if (!item.isJsonPrimitive() || !item.getAsJsonPrimitive().isString()
                    || !ProtectedRegion.isValidId(item.getAsString()) || !seen.add(item.getAsString())) {
                throw new BridgeHttp.Failure(400);
            }
            var region = require(manager, item.getAsString());
            targets.add(region);
            values.add(unset ? null : parseFlag(world, region, field, input));
        }
        for (int index = 0; index < targets.size(); index++) {
            var region = targets.get(index);
            applyFlag(region, field, values.get(index));
            if (field.getRegionGroupFlag() != null && (unset || request.has("group"))) {
                region.setFlag(field.getRegionGroupFlag(), unset ? null : group);
            }
            if (!manager.hasRegion(region.getId())) manager.addRegion(region);
        }
        save(manager);
        var reply = reply();
        reply.addProperty("changed", targets.size());
        return reply;
    }

    private <T> T parseFlag(World world, ProtectedRegion region, Flag<T> field, String input) {
        try {
            if (field instanceof LocationFlag && !input.equalsIgnoreCase("none")) {
                String[] parts = input.split(",");
                if (parts.length != 3 && parts.length != 5) throw new BridgeHttp.Failure(400, "wg-flag-value");
                double[] coordinates = Arrays.stream(parts).map(String::strip).mapToDouble(Double::parseDouble).toArray();
                for (double coordinate : coordinates) if (!Double.isFinite(coordinate)) throw new NumberFormatException();
                if (!world.getWorldBorder().isInside(new org.bukkit.Location(world, coordinates[0], coordinates[1], coordinates[2]))
                        || coordinates[1] < world.getMinHeight() || coordinates[1] >= world.getMaxHeight()) throw new NumberFormatException();
                return field.unmarshal(Map.of("world", world.getName(), "x", coordinates[0], "y", coordinates[1],
                        "z", coordinates[2], "yaw", parts.length == 5 ? coordinates[3] : 0,
                        "pitch", parts.length == 5 ? coordinates[4] : 0));
            }
            return field.parseInput(FlagContext.create().setInput(input)
                    .setSender(plugin.wrapCommandSender(plugin.getServer().getConsoleSender()))
                    .setObject("region", region).build());
        } catch (InvalidFlagFormat | IllegalArgumentException error) {
            throw new BridgeHttp.Failure(400, "wg-flag-value");
        }
    }

    @SuppressWarnings("unchecked")
    private static <T> void applyFlag(ProtectedRegion region, Flag<T> flag, Object value) {
        region.setFlag(flag, (T) value);
    }

    private JsonObject membership(World world, RegionManager manager, JsonObject request) {
        var region = require(manager, id(request, "id"));
        var domain = flag(request, "owner") ? region.getOwners() : region.getMembers();
        boolean add = flag(request, "add");
        String key = text(request, "key", 64);
        switch (text(request, "kind", 12)) {
            case "uuid" -> {
                UUID uuid = BridgeHttp.uuid(key, 400);
                if (add) domain.addPlayer(uuid);
                else domain.removePlayer(uuid);
            }
            case "name" -> {
                if (!key.matches("[A-Za-z0-9_]{1,16}")) throw new BridgeHttp.Failure(400, "wg-member");
                var known = plugin.getServer().getOfflinePlayerIfCached(key);
                if (add && known != null) domain.addPlayer(known.getUniqueId());
                else if (add) domain.addPlayer(key);
                else domain.removePlayer(key);
            }
            case "group" -> {
                if (!key.matches("[A-Za-z0-9_.-]{1,64}")) throw new BridgeHttp.Failure(400, "wg-member");
                if (add) domain.addGroup(key);
                else domain.removeGroup(key);
            }
            default -> throw new BridgeHttp.Failure(400);
        }
        if (!manager.hasRegion(region.getId())) manager.addRegion(region);
        save(manager);
        return detail(world, region, false);
    }

    private JsonObject options(World world, RegionManager manager, JsonObject request) {
        var region = require(manager, id(request, "id"));
        int priority = integer(request, "priority", Integer.MIN_VALUE, Integer.MAX_VALUE);
        String parent = text(request, "parent", 80);
        if (!parent.isEmpty() && !manager.hasRegion(parent)) throw new BridgeHttp.Failure(404, "wg-region");
        updateParent(region, parent.isEmpty() ? null : require(manager, parent));
        region.setPriority(priority);
        if (!manager.hasRegion(region.getId())) manager.addRegion(region);
        save(manager);
        return detail(world, region, false);
    }

    private static void updateParent(ProtectedRegion child, ProtectedRegion parent) {
        try {
            child.setParent(parent);
        } catch (ProtectedRegion.CircularInheritanceException failure) {
            throw new BridgeHttp.Failure(409, "wg-parent");
        }
    }

    private JsonObject delete(RegionManager manager, JsonObject request) {
        String id = id(request, "id");
        if (!manager.hasRegion(id)) throw new BridgeHttp.Failure(404, "wg-region");
        manager.removeRegion(id, RemovalStrategy.UNSET_PARENT_IN_CHILDREN);
        save(manager);
        return reply();
    }

    private static void save(RegionManager manager) {
        try {
            manager.saveChanges();
        } catch (StorageException failure) {
            throw new BridgeHttp.Failure(503, "wg-save");
        }
    }

    static JsonObject reply() {
        var reply = new JsonObject();
        reply.addProperty("protocol", 1);
        return reply;
    }
}
