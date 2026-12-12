package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.lang.reflect.Method;
import java.util.Comparator;
import java.util.List;
import java.util.UUID;
import java.util.regex.Pattern;
import org.bukkit.Location;
import org.bukkit.Server;
import org.bukkit.command.PluginCommand;
import org.bukkit.entity.Player;
import org.bukkit.plugin.Plugin;

/** An optional integration with the server's own EssentialsX data and commands. */
final class EssentialsAccess {
    private static final Pattern POINT_NAME = Pattern.compile("[\\p{L}\\p{N}_-]{1,64}");
    private record Points(Method getter, Method names, Method location, Method save, boolean reload) {}

    private final Plugin plugin;
    private final Points warps;
    private final Points jails;
    private final Method userById;
    private final Method matchUser;
    private final Method getCommand;
    private final Method userBase;
    private final Method isJailed;
    private final Method homeNames;
    private final Method homeLocation;
    private final SpawnAccess spawn;
    private final JailAdmin jailAdmin;
    private final JailRules jailRules;

    private record JailAdmin(Method list, Method location, Method timeout, Method time) {
        static JailAdmin detect(Class<?> api, Class<?> user) {
            try {
                return new JailAdmin(api.getMethod("getJailedPlayers"), user.getMethod("getJail"),
                        user.getMethod("getJailTimeout"), user.getMethod("getFormattedJailTime"));
            } catch (ReflectiveOperationException | LinkageError unavailable) {
                return null;
            }
        }
    }

    private record JailRules(Method setJail, Method setTimeout, Method setOnlineTime) {
        static JailRules detect(Class<?> user) {
            try {
                return new JailRules(user.getMethod("setJail", String.class),
                        user.getMethod("setJailTimeout", long.class), user.getMethod("setOnlineJailedTime", long.class));
            } catch (ReflectiveOperationException | LinkageError unavailable) {
                return null;
            }
        }
    }

    private record SpawnAccess(Plugin plugin, Method read, Method write) {
        static SpawnAccess detect(Plugin plugin) {
            if (plugin == null || !plugin.isEnabled()) {
                return null;
            }
            try {
                var type = plugin.getClass();
                return new SpawnAccess(plugin, type.getMethod("getSpawn", String.class),
                        type.getMethod("setSpawn", Location.class, String.class));
            } catch (ReflectiveOperationException | LinkageError unavailable) {
                return null;
            }
        }
    }

    private EssentialsAccess(Plugin plugin, Plugin spawnPlugin) throws ReflectiveOperationException {
        this.plugin = plugin;
        Class<?> api = plugin.getClass().getClassLoader().loadClass("com.earth2me.essentials.IEssentials");
        userById = api.getMethod("getUser", UUID.class);
        Class<?> user = userById.getReturnType();
        matchUser = api.getMethod("matchUser", Server.class, user, String.class, Boolean.class, boolean.class);
        getCommand = api.getMethod("getPluginCommand", String.class);
        userBase = user.getMethod("getBase");
        isJailed = user.getMethod("isJailed");
        homeNames = user.getMethod("getHomes");
        homeLocation = user.getMethod("getHome", String.class);
        warps = points(api.getMethod("getWarps"), "getWarp", "setWarp", false);
        jails = points(api.getMethod("getJails"), "getJail", "setJail", true);
        spawn = SpawnAccess.detect(spawnPlugin);
        jailAdmin = JailAdmin.detect(api, user);
        jailRules = JailRules.detect(user);
    }

    private static Points points(Method getter, String get, String set, boolean reload) throws ReflectiveOperationException {
        Class<?> service = getter.getReturnType();
        return new Points(getter, service.getMethod("getList"), service.getMethod(get, String.class),
                service.getMethod(set, String.class, Location.class),
                reload);
    }

    static EssentialsAccess detect(Plugin plugin, Plugin spawnPlugin) {
        if (plugin == null || !plugin.isEnabled()) {
            return null;
        }
        try {
            return new EssentialsAccess(plugin, spawnPlugin);
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            return null;
        }
    }

    boolean enabled() {
        return plugin.isEnabled();
    }

    Plugin plugin() {
        return plugin;
    }

    boolean spawnEnabled() {
        return spawn != null && spawn.plugin().isEnabled();
    }

    boolean jailAdmin() {
        return enabled() && jailAdmin != null;
    }

    boolean jailed(UUID id) {
        var account = call(userById, plugin, id);
        return account != null && Boolean.TRUE.equals(call(isJailed, account));
    }

    JsonObject mapLocations() {
        var result = new JsonObject();
        result.add("warps", points(warps));
        result.add("jails", points(jails));
        return result;
    }

    JsonObject locations() {
        JsonObject result = mapLocations();
        result.addProperty("protocol", 1);
        result.addProperty("deleteWarps", command("delwarp") != null);
        result.addProperty("deleteJails", command("deljail") != null);
        result.addProperty("spawnControl", spawnEnabled());
        if (spawnEnabled()) {
            result.add("spawn", BridgeLocations.describe(location(spawn.read(), spawn.plugin(), "default")));
        }
        return result;
    }

    JsonObject setLocation(Server server, String action, JsonObject request) {
        Location point = BridgeLocations.read(server, request);
        if (action.equals("spawn-set")) {
            if (!spawnEnabled()) {
                throw new BridgeHttp.Failure(403, "essentials-spawn");
            }
            call(spawn.write(), spawn.plugin(), point, "default");
        } else {
            String name = text(request, "name", 64).strip();
            if (!POINT_NAME.matcher(name).matches()) {
                throw new BridgeHttp.Failure(400, "location-name");
            }
            Points points = action.equals("warp-set") ? warps : jails;
            Object service = call(points.getter(), plugin);
            if (names(points.names(), service).stream().anyMatch(name::equalsIgnoreCase)) {
                throw new BridgeHttp.Failure(409, "location-exists");
            }
            if (points.reload()) {
                saveJail(points, service, name, point);
            } else {
                call(points.save(), service, name, point);
            }
        }
        return locations();
    }

    private static void saveJail(Points points, Object service, String name, Location location) {
        try {
            var reload = service.getClass().getMethod("reloadConfig");
            try {
                var begin = service.getClass().getMethod("startTransaction");
                var end = service.getClass().getMethod("stopTransaction", boolean.class);
                call(begin, service);
                try {
                    call(points.save(), service, name, location);
                } finally {
                    call(end, service, true);
                }
            } catch (NoSuchMethodException legacy) {
                call(points.save(), service, name, location);
            }
            call(reload, service);
        } catch (NoSuchMethodException unavailable) {
            throw new BridgeHttp.Failure(503, "essentials-api");
        }
    }

    JsonObject deleteLocation(Server server, String action, JsonObject request) {
        boolean warp = action.equals("warp-delete");
        Points points = warp ? warps : jails;
        String name = text(request, "name", 80);
        Object service = call(points.getter(), plugin);
        if (!names(points.names(), service).contains(name)) {
            throw new BridgeHttp.Failure(404, "location-missing");
        }
        String label = warp ? "delwarp" : "deljail";
        PluginCommand command = command(label);
        if (command == null) {
            throw new BridgeHttp.Failure(403, "location-delete-unavailable");
        }
        // Use the plugin's command so listeners such as WarpModifyEvent can reject a deletion.
        if (!command.execute(server.getConsoleSender(), label, new String[]{name})
                || names(points.names(), service).contains(name)) {
            throw new BridgeHttp.Failure(409, "location-delete-rejected");
        }
        return locations();
    }

    private JsonArray points(Points points) {
        Object service = call(points.getter(), plugin);
        return list(names(points.names(), service), points.location(), service);
    }

    private static JsonArray list(List<String> names, Method read, Object target) {
        var rows = new JsonArray();
        for (String name : names.stream().sorted(String.CASE_INSENSITIVE_ORDER).toList()) {
            var row = BridgeLocations.describe(location(read, target, name));
            row.addProperty("name", name);
            rows.add(row);
        }
        return rows;
    }

    JsonObject homes(UUID id) {
        Object user = user(id);
        var reply = new JsonObject();
        reply.addProperty("protocol", 1);
        reply.addProperty("uuid", id.toString());
        reply.add("homes", list(names(homeNames, user), homeLocation, user));
        return reply;
    }

    Location warp(String name) {
        return requiredLocation(warps.location(), call(warps.getter(), plugin), name, "warp-unavailable");
    }

    Location home(UUID id, String selected) {
        Object user = user(id);
        List<String> homes = names(homeNames, user);
        if (selected.isEmpty()) {
            selected = homes.stream().filter("home"::equalsIgnoreCase).findFirst()
                    .orElseGet(() -> homes.stream().min(Comparator.naturalOrder()).orElse(""));
        }
        String match = null;
        for (String name : homes) {
            if (name.equalsIgnoreCase(selected)) {
                match = name;
                break;
            }
        }
        if (match == null) {
            throw new BridgeHttp.Failure(404, "home-unavailable");
        }
        return requiredLocation(homeLocation, user, match, "home-unavailable");
    }

    void jail(Server server, Player player, String jail, int minutes) {
        requiredLocation(jails.location(), call(jails.getter(), plugin), jail, "jail-unavailable");
        Object selected = user(player.getUniqueId());
        if (Boolean.TRUE.equals(call(isJailed, selected))) {
            throw new BridgeHttp.Failure(409, "already-jailed");
        }
        jailCommand(server, player, player.getName(), jail, minutes + "m");
    }

    void unjail(Server server, Player player) {
        Object account = user(player.getUniqueId());
        if (!Boolean.TRUE.equals(call(isJailed, account))) {
            throw new BridgeHttp.Failure(409, "jail-changed");
        }
        jailCommand(server, player, player.getName());
        if (Boolean.TRUE.equals(call(isJailed, account))) {
            throw new BridgeHttp.Failure(409, "jail-changed");
        }
    }

    boolean ruleJailsAvailable() {
        return jailAdmin() && jailRules != null && command("togglejail") != null;
    }

    JsonArray ruleJails() {
        return points(jails);
    }

    void validateRuleJail(String jail) {
        requiredLocation(jails.location(), call(jails.getter(), plugin), jail, "jail-unavailable");
    }

    void applyRuleJail(Server server, Player player, String jail, int minutes) {
        Location destination = requiredLocation(jails.location(), call(jails.getter(), plugin), jail, "jail-unavailable");
        Object account = user(player.getUniqueId());
        if (!Boolean.TRUE.equals(call(isJailed, account))) {
            if (minutes > 0) jailCommand(server, player, player.getName(), jail, minutes + "m");
            else jailCommand(server, player, player.getName(), jail);
            return;
        }
        if (minutes > 0 || ((Number) call(jailAdmin.timeout(), account)).longValue() <= 0) return;
        // Essentials redirects a jailed player's teleports to their recorded jail.
        String previous = (String) call(jailAdmin.location(), account);
        call(jailRules.setJail(), account, jail);
        player.teleportAsync(destination, org.bukkit.event.player.PlayerTeleportEvent.TeleportCause.PLUGIN)
                .whenComplete((success, error) -> {
                    if (!Boolean.TRUE.equals(call(isJailed, account)) || !jail.equals(call(jailAdmin.location(), account))) return;
                    if (error == null && Boolean.TRUE.equals(success)) {
                        call(jailRules.setTimeout(), account, 0L);
                        call(jailRules.setOnlineTime(), account, 0L);
                    } else {
                        call(jailRules.setJail(), account, previous);
                    }
                });
    }

    JsonObject manageJail(Server server, String action, JsonObject request) {
        if (jailAdmin == null) throw new BridgeHttp.Failure(403);
        if (!action.equals("jailed")) {
            UUID id = BridgeHttp.uuid(text(request, "uuid", 36), 400);
            String name = server.getOfflinePlayer(id).getName();
            if (name == null) throw new BridgeHttp.Failure(404);
            Object account = user(id);
            String expected = text(request, "jail", 80);
            boolean alreadyJailed = Boolean.TRUE.equals(call(isJailed, account));
            if (action.equals("jail-offline")) {
                if (alreadyJailed) throw new BridgeHttp.Failure(409, "already-jailed");
                requiredLocation(jails.location(), call(jails.getter(), plugin), expected, "jail-unavailable");
                int minutes = BridgeHttp.integer(request, "minutes", 1, Integer.MAX_VALUE);
                jailCommand(server, id, name, name, expected, minutes + "m");
                if (!Boolean.TRUE.equals(call(isJailed, account))) throw new BridgeHttp.Failure(409, "jail-changed");
            } else if (!alreadyJailed || !expected.equals(call(jailAdmin.location(), account))) {
                throw new BridgeHttp.Failure(409, "jail-changed");
            } else if (action.equals("jail-release")) {
                jailCommand(server, id, name, name);
                if (Boolean.TRUE.equals(call(isJailed, account))) throw new BridgeHttp.Failure(409, "jail-changed");
            } else {
                int minutes = BridgeHttp.integer(request, "minutes", 1, Integer.MAX_VALUE);
                jailCommand(server, id, name, name, expected, minutes + "m");
            }
        }
        if (!(call(jailAdmin.list(), plugin) instanceof java.util.Collection<?> players)) {
            throw new BridgeHttp.Failure(503, "essentials-api");
        }
        var rows = new JsonArray();
        for (Object entry : players) {
            if (!(entry instanceof Player player) || !player.isOnline()) continue;
            Object account = user(player.getUniqueId());
            Object location = call(jailAdmin.location(), account);
            if (!(location instanceof String jail) || jail.isEmpty()) continue;
            var row = new JsonObject();
            row.addProperty("name", player.getName());
            row.addProperty("uuid", player.getUniqueId().toString());
            row.addProperty("jail", jail);
            long timeout = ((Number) call(jailAdmin.timeout(), account)).longValue();
            row.addProperty("remaining", timeout > 0 ? (String) call(jailAdmin.time(), account) : "Permanent");
            rows.add(row);
        }
        var response = new JsonObject();
        response.addProperty("protocol", 1);
        response.add("jailed", rows);
        return response;
    }

    private void jailCommand(Server server, Player player, String... arguments) {
        jailCommand(server, player.getUniqueId(), player.getName(), arguments);
    }

    private void jailCommand(Server server, UUID id, String name, String... arguments) {
        // Verify Essentials' own selector before using its command with separate arguments.
        Object matched = call(matchUser, plugin, server, null, name, Boolean.TRUE, true);
        if (!matches(matched, id)) {
            throw new BridgeHttp.Failure(409, "profile-changed");
        }
        var command = command("togglejail");
        if (command == null || !command.execute(server.getConsoleSender(), "togglejail", arguments)) {
            throw new BridgeHttp.Failure(503, "jail-command");
        }
    }

    private PluginCommand command(String label) {
        var command = (PluginCommand) call(getCommand, plugin, label);
        return command != null && command.getPlugin() == plugin ? command : null;
    }

    private Object user(UUID id) {
        Object user = call(userById, plugin, id);
        if (!matches(user, id)) {
            throw new BridgeHttp.Failure(404, "essentials-profile");
        }
        return user;
    }

    private boolean matches(Object user, UUID id) {
        return user != null && call(userBase, user) instanceof Player base && id.equals(base.getUniqueId());
    }

    private static List<String> names(Method method, Object target) {
        if (!(call(method, target) instanceof java.util.Collection<?> entries)) {
            throw new BridgeHttp.Failure(503, "essentials-api");
        }
        return entries.stream().filter(String.class::isInstance).map(String.class::cast).toList();
    }

    private static Location requiredLocation(Method method, Object target, String name, String error) {
        Location point = location(method, target, name);
        if (point == null || !point.isWorldLoaded() || point.getWorld() == null) {
            throw new BridgeHttp.Failure(404, error);
        }
        return point;
    }

    private static Location location(Method method, Object target, String name) {
        try {
            return (Location) method.invoke(target, name);
        } catch (java.lang.reflect.InvocationTargetException unavailablePoint) {
            return null;
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            throw new BridgeHttp.Failure(503, "essentials-api");
        }
    }

    private static Object call(Method method, Object target, Object... args) {
        try {
            return method.invoke(target, args);
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            throw new BridgeHttp.Failure(503, "essentials-api");
        }
    }
}
