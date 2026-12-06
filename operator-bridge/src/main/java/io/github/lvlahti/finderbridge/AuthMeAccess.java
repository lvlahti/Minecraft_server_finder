package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonObject;
import java.lang.reflect.Method;
import java.time.Instant;
import java.util.Date;
import java.util.List;
import java.util.UUID;
import org.bukkit.Server;
import org.bukkit.entity.Player;
import org.bukkit.plugin.Plugin;

/** Optional adapter for the public AuthMeReloaded v3 API. */
final class AuthMeAccess {
    private final Plugin plugin;
    private final Object api;
    private final Method registered;
    private final Method authenticated;
    private final Method changePassword;
    private final Method unregisterOnline;
    private final Method unregisterOffline;
    private final Method logout;
    private final Method lastLogin;
    private final Method registeredNames;

    private AuthMeAccess(Plugin plugin) throws ReflectiveOperationException {
        this.plugin = plugin;
        Class<?> type = plugin.getClass().getClassLoader().loadClass("fr.xephi.authme.api.v3.AuthMeApi");
        api = type.getMethod("getInstance").invoke(null);
        registered = type.getMethod("isRegistered", String.class);
        authenticated = type.getMethod("isAuthenticated", Player.class);
        changePassword = type.getMethod("changePassword", String.class, String.class);
        unregisterOnline = type.getMethod("forceUnregister", Player.class);
        unregisterOffline = type.getMethod("forceUnregister", String.class);
        logout = type.getMethod("forceLogout", Player.class);
        lastLogin = loginMethod(type);
        registeredNames = type.getMethod("getRegisteredNames");
    }

    private static Method loginMethod(Class<?> type) {
        for (String name : new String[]{"getLastLoginTime", "getLastLogin"}) {
            try {
                return type.getMethod(name, String.class);
            } catch (NoSuchMethodException unavailable) {
                // Older releases expose the Date method.
            }
        }
        return null;
    }

    static AuthMeAccess detect(Plugin plugin) {
        if (plugin == null || !plugin.isEnabled()) {
            return null;
        }
        try {
            var access = new AuthMeAccess(plugin);
            return access.api == null ? null : access;
        } catch (ReflectiveOperationException | LinkageError incompatible) {
            return null;
        }
    }

    boolean enabled() {
        return plugin.isEnabled();
    }

    boolean isAuthenticated(Player player) {
        try {
            return Boolean.TRUE.equals(authenticated.invoke(api, player));
        } catch (ReflectiveOperationException | RuntimeException unavailable) {
            return false;
        }
    }

    Plugin plugin() {
        return plugin;
    }

    List<String> accounts() {
        try {
            if (registeredNames.invoke(api) instanceof List<?> names) {
                return names.stream().filter(String.class::isInstance).map(String.class::cast).toList();
            }
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            throw new BridgeHttp.Failure(503, "authme-api");
        }
        throw new BridgeHttp.Failure(503, "authme-api");
    }

    void unregisterAccount(Server server, String name) {
        try {
            if (!(boolean) registered.invoke(api, name)) {
                throw new BridgeHttp.Failure(404);
            }
            Player player = server.getPlayer(name);
            if (player != null) {
                if (!name.equalsIgnoreCase(player.getName())) {
                    throw new BridgeHttp.Failure(409, "profile-changed");
                }
                unregisterOnline.invoke(api, player);
            } else {
                unregisterOffline.invoke(api, name);
            }
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            throw new BridgeHttp.Failure(503, "authme-api");
        }
    }

    Instant lastLogin(String name) {
        if (!enabled() || lastLogin == null || name == null) {
            return null;
        }
        try {
            return switch (lastLogin.invoke(api, name)) {
                case Instant instant -> instant;
                case Date date -> date.toInstant();
                case null, default -> null;
            };
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            return null;
        }
    }

    JsonObject execute(Server server, PlayerDirectory directory, JsonObject request) {
        if (!enabled()) {
            throw new BridgeHttp.Failure(403);
        }
        UUID id = BridgeHttp.uuid(text(request, "uuid", 36), 400);
        String expectedName = text(request, "name", 32);
        String action = text(request, "action", 16);
        if (!action.equals("status") && !action.equals("set-password") && !action.equals("unregister")
                && !action.equals("logout")) {
            throw new BridgeHttp.Failure(400);
        }
        String name = directory.uniqueName(id);
        var profile = directory.find(id);
        Player online = server.getPlayer(id);
        // AuthMe keys accounts by name, while Finder selects a precise server profile by UUID.
        if (!name.equalsIgnoreCase(expectedName) || profile == null || !id.equals(profile.getUniqueId())
                || !name.equalsIgnoreCase(profile.getName())) {
            throw new BridgeHttp.Failure(409, "profile-changed");
        }
        try {
            boolean exists = (boolean) registered.invoke(api, name);
            JsonObject result = new JsonObject();
            result.addProperty("protocol", 1);
            result.addProperty("uuid", id.toString());
            if (action.equals("status")) {
                result.addProperty("registered", exists);
                result.addProperty("online", online != null);
                result.addProperty("loggedIn", online != null && (boolean) authenticated.invoke(api, online));
                return result;
            }
            if (!exists) {
                throw new BridgeHttp.Failure(404);
            }
            switch (action) {
                case "set-password" -> {
                    String password = text(request, "password", 128);
                    if (password.isBlank()) {
                        throw new BridgeHttp.Failure(400);
                    }
                    changePassword.invoke(api, name, password);
                }
                case "unregister" -> {
                    if (online != null) {
                        unregisterOnline.invoke(api, online);
                    } else {
                        // Some AuthMe releases use Bukkit's prefix lookup for a name-based unregister.
                        if (server.getPlayer(name) != null) {
                            throw new BridgeHttp.Failure(409, "profile-online");
                        }
                        unregisterOffline.invoke(api, name);
                    }
                }
                case "logout" -> {
                    if (online == null || !(boolean) authenticated.invoke(api, online)) {
                        throw new BridgeHttp.Failure(409, "login-changed");
                    }
                    logout.invoke(api, online);
                }
                default -> throw new BridgeHttp.Failure(400);
            }
            result.addProperty("submitted", true);
            return result;
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            throw new BridgeHttp.Failure(503);
        }
    }
}
