package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.util.List;
import java.util.Locale;
import java.util.UUID;
import java.util.function.Function;
import org.bukkit.Server;

final class PluginControls {
    private static final int PAGE = 40;
    private final Server server;
    private final PlayerDirectory directory;
    private final AuthMeAccess authMe;
    private final EssentialsAccess essentials;
    private final boolean settings;
    private final Function<JsonObject, JsonObject> ban;

    PluginControls(Server server, PlayerDirectory directory, AuthMeAccess authMe, EssentialsAccess essentials,
                   boolean settings, Function<JsonObject, JsonObject> ban) {
        this.server = server;
        this.directory = directory;
        this.authMe = authMe;
        this.essentials = essentials;
        this.settings = settings;
        this.ban = ban;
    }

    boolean available() {
        return authAvailable() || essentialsAvailable() || timeLimitAvailable();
    }

    boolean timeLimitAvailable() { return settings && TimeLimitAccess.available(server); }

    private boolean authAvailable() {
        return authMe != null && authMe.enabled();
    }

    private boolean essentialsAvailable() {
        return settings && essentials != null && essentials.enabled();
    }

    JsonObject execute(JsonObject request) {
        String action = text(request, "action", 24);
        return switch (action) {
            case "overview" -> overview();
            case "timelimit-read", "timelimit-save", "timelimit-balance" -> {
                if (!timeLimitAvailable()) throw new BridgeHttp.Failure(403);
                yield TimeLimitAccess.execute(server, request);
            }
            case "authme-settings" -> {
                requireAuthMe();
                yield packet("authMe", PluginPreferences.authMe(authMe.plugin(), request));
            }
            case "essentials-settings" -> {
                if (!essentialsAvailable()) throw new BridgeHttp.Failure(403);
                yield packet("essentials", PluginPreferences.essentials(essentials.plugin(), request));
            }
            case "authme-accounts" -> accounts(request);
            case "unregister-account", "ban-account" -> accountAction(action, request);
            default -> throw new BridgeHttp.Failure(400);
        };
    }

    private static JsonObject response() {
        var result = new JsonObject();
        result.addProperty("protocol", 1);
        return result;
    }

    private static JsonObject packet(String field, JsonObject value) {
        var result = response();
        result.add(field, value);
        return result;
    }

    private JsonObject overview() {
        var result = response();
        if (authAvailable()) {
            result.addProperty("authMeAccounts", true);
            try {
                result.add("authMe", PluginPreferences.authMe(authMe.plugin(), null));
            } catch (BridgeHttp.Failure unavailable) {
                result.addProperty("authMeConfigUnavailable", true);
            }
        }
        if (essentialsAvailable()) {
            result.add("essentials", PluginPreferences.essentials(essentials.plugin(), null));
        }
        return result;
    }

    private void requireAuthMe() {
        if (!authAvailable()) {
            throw new BridgeHttp.Failure(403);
        }
    }

    private JsonObject accounts(JsonObject request) {
        requireAuthMe();
        String query = text(request, "query", 100).strip().toLowerCase(Locale.ROOT);
        int start = BridgeHttp.integer(request, "offset", 0, Integer.MAX_VALUE);
        if (start % PAGE != 0) throw new BridgeHttp.Failure(400);
        List<String> names = authMe.accounts().stream().distinct()
                .filter(name -> name.toLowerCase(Locale.ROOT).contains(query)).sorted(String.CASE_INSENSITIVE_ORDER).toList();
        int offset = Math.min(start, Math.max(0, (names.size() - 1) / PAGE) * PAGE);
        var entries = new JsonArray();
        for (int index = offset; index < Math.min(names.size(), offset + (long) PAGE); index++) {
            String name = names.get(index);
            var row = new JsonObject();
            row.addProperty("name", name);
            UUID id = directory.uniqueId(name);
            if (id != null) row.addProperty("uuid", id.toString());
            entries.add(row);
        }
        var result = response();
        result.addProperty("offset", offset);
        result.addProperty("total", names.size());
        result.add("accounts", entries);
        return result;
    }

    private JsonObject accountAction(String action, JsonObject request) {
        requireAuthMe();
        String name = text(request, "name", 64);
        if (action.equals("unregister-account")) {
            authMe.unregisterAccount(server, name);
            var result = response();
            result.addProperty("submitted", true);
            return result;
        }
        if (ban == null) throw new BridgeHttp.Failure(403);
        UUID expected = BridgeHttp.uuid(text(request, "uuid", 36), 400);
        UUID id = directory.uniqueId(name);
        if (!expected.equals(id) || authMe.accounts().stream().noneMatch(name::equalsIgnoreCase)) {
            throw new BridgeHttp.Failure(409, "profile-changed");
        }
        var options = request.deepCopy();
        options.addProperty("action", "ban");
        return ban.apply(options);
    }
}
