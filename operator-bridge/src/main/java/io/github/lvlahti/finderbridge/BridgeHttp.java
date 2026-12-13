package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.function.BiFunction;
import java.util.function.Function;
import java.util.function.Supplier;

final class BridgeHttp implements AutoCloseable {
    private static final String INVENTORY_PATH = "/v1/inventory/";
    private static final String OFFLINE_INVENTORY_PATH = "/v1/offline-inventory/";
    private static final String ATTRIBUTE_PATH = "/v1/attributes/";
    private static final int MAX_BODY_BYTES = 4096;

    record Operations(Supplier<JsonObject> roster, Function<UUID, JsonObject> inventory,
                      Supplier<JsonObject> bans, Function<JsonObject, JsonObject> moderate,
                      BiFunction<UUID, JsonObject, JsonObject> move,
                      Function<JsonObject, JsonObject> playerAction,
                      Function<UUID, JsonObject> attributes,
                      Supplier<JsonObject> serverSettings, Function<JsonObject, JsonObject> serverAction,
                      Function<JsonObject, JsonObject> offline, Function<UUID, JsonObject> offlineInventory,
                      BiFunction<UUID, JsonObject, JsonObject> trash, Function<JsonObject, JsonObject> batch,
                      Function<JsonObject, JsonObject> authMe, Function<JsonObject, JsonObject> offlineArchive,
                      Function<JsonObject, JsonObject> essentials, Function<JsonObject, JsonObject> entities,
                      Function<JsonObject, JsonObject> plugins, BiFunction<UUID, JsonObject, JsonObject> clearInventory,
                      Function<JsonObject, JsonObject> luckPerms, Function<JsonObject, JsonObject> playerStatus) {
        Operations(Supplier<JsonObject> roster, Function<UUID, JsonObject> inventory,
                   Supplier<JsonObject> bans, Function<JsonObject, JsonObject> moderate,
                   BiFunction<UUID, JsonObject, JsonObject> move, Function<JsonObject, JsonObject> playerAction,
                   Function<UUID, JsonObject> attributes, Supplier<JsonObject> serverSettings,
                   Function<JsonObject, JsonObject> serverAction, Function<JsonObject, JsonObject> offline,
                   Function<UUID, JsonObject> offlineInventory, BiFunction<UUID, JsonObject, JsonObject> trash,
                   Function<JsonObject, JsonObject> batch, Function<JsonObject, JsonObject> authMe) {
            this(roster, inventory, bans, moderate, move, playerAction, attributes, serverSettings, serverAction,
                    offline, offlineInventory, trash, batch, authMe, null, null, null, null, null, null, null);
        }
    }

    static final class Failure extends RuntimeException {
        final int status;
        final String code;

        Failure(int status) {
            this(status, null);
        }

        Failure(int status, String code) {
            this.status = status;
            this.code = code;
        }
    }

    private final HttpServer server;
    private final ThreadPoolExecutor workers;
    private final BridgePassword password;
    private final Operations operations;

    BridgeHttp(int port, BridgePassword password, Supplier<JsonObject> roster,
               Function<UUID, JsonObject> inventory) throws IOException {
        this(port, password, new Operations(roster, inventory, null, null, null, null, null,
                null, null, null, null, null, null, null));
    }

    BridgeHttp(int port, BridgePassword password, Operations operations) throws IOException {
        this.password = password;
        this.operations = operations;
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 8);
        workers = new ThreadPoolExecutor(2, 2, 0, TimeUnit.SECONDS, new ArrayBlockingQueue<>(8));
        server.setExecutor(workers);
        server.createContext("/", this::handle);
        server.start();
    }

    int port() {
        return server.getAddress().getPort();
    }

    private boolean authorized(HttpExchange exchange) {
        List<String> values = exchange.getRequestHeaders().get("Authorization");
        if (values == null || values.size() != 1) {
            return false;
        }
        return password.authorizes(values.getFirst());
    }

    private void handle(HttpExchange request) throws IOException {
        try (request) {
            if (!authorized(request)) {
                respond(request, 401, null);
                return;
            }
            try {
                JsonObject response = route(request);
                respond(request, response == null ? 404 : 200, response);
            } catch (Failure failure) {
                JsonObject detail = null;
                if (failure.code != null) {
                    detail = new JsonObject();
                    detail.addProperty("error", failure.code);
                }
                respond(request, failure.status, detail);
            } catch (IllegalStateException serverUnavailable) {
                respond(request, 503, null);
            }
        }
    }

    private JsonObject route(HttpExchange request) throws IOException {
        var uri = request.getRequestURI();
        String path = uri.getRawPath();
        if (uri.getRawQuery() != null || path == null) {
            throw new Failure(404);
        }
        if (path.equals("/v1/players")) {
            requireMethod(request, "GET");
            return operations.roster().get();
        }
        if (path.equals("/v1/bans")) {
            requireMethod(request, "GET");
            return allowed(operations.bans()).get();
        }
        if (path.equals("/v1/moderation")) {
            requireMethod(request, "POST");
            return allowed(operations.moderate()).apply(body(request));
        }
        if (path.equals("/v1/player-action")) {
            requireMethod(request, "POST");
            return allowed(operations.playerAction()).apply(itemBody(request));
        }
        if (path.equals("/v1/player-batch")) {
            requireMethod(request, "POST");
            return allowed(operations.batch()).apply(itemBody(request));
        }
        if (path.equals("/v1/offline")) {
            requireMethod(request, "POST");
            return allowed(operations.offline()).apply(body(request));
        }
        if (path.equals("/v1/authme")) {
            requireMethod(request, "POST");
            return allowed(operations.authMe()).apply(body(request));
        }
        if (path.equals("/v1/timelimit")) {
            requireMethod(request, "POST");
            var payload = body(request, 224 * 1024);
            if (!java.util.Set.of("timelimit-read", "timelimit-save", "timelimit-balance").contains(text(payload, "action", 24))) {
                throw new Failure(400);
            }
            return allowed(operations.plugins()).apply(payload);
        }
        if (path.equals("/v1/server-profile")) {
            requireMethod(request, "POST");
            var payload = body(request, 96 * 1024);
            if (!java.util.Set.of("profile-read", "profile-save").contains(text(payload, "action", 24))) {
                throw new Failure(400);
            }
            return allowed(operations.plugins()).apply(payload);
        }
        if (path.equals("/v1/server-health") || path.equals("/v1/login-teleport") || path.equals("/v1/dimensions")
                || path.equals("/v1/pvp-rules") || path.equals("/v1/server-map") || path.equals("/v1/mobs")
                || path.equals("/v1/worldguard") || path.equals("/v1/worldedit")) {
            requireMethod(request, "POST");
            var payload = body(request);
            String action = text(payload, "action", 24);
            boolean matching = switch (path) {
                case "/v1/server-health" -> action.equals("server-health");
                case "/v1/dimensions" -> action.equals("dimension-read") || action.equals("dimension-write");
                case "/v1/server-map" -> java.util.Set.of("map-worlds", "map-markers", "map-terrain", "map-image", "map-point", "map-teleport").contains(action);
                case "/v1/pvp-rules" -> action.equals("pvp-rules-read") || action.equals("pvp-rules-write");
                case "/v1/mobs" -> java.util.Set.of("mob-list", "mob-toggle", "mob-natural", "mob-attributes",
                        "mob-attribute-set", "mob-attribute-reset", "mob-world-rule").contains(action);
                case "/v1/worldguard" -> java.util.Set.of("wg-list", "wg-map", "wg-detail", "wg-flags",
                        "wg-define", "wg-redefine", "wg-member", "wg-options", "wg-delete").contains(action);
                case "/v1/worldedit" -> java.util.Set.of("we-settings", "we-save-settings", "we-preview", "we-apply",
                        "we-undo", "we-redo", "we-transform", "we-schematics", "we-load", "we-save", "we-delete").contains(action);
                default -> action.equals("login-teleport-read") || action.equals("login-teleport-write");
            };
            if (!matching) throw new Failure(400);
            return allowed(operations.plugins()).apply(payload);
        }
        if (path.equals("/v1/player-status")) {
            requireMethod(request, "POST");
            return allowed(operations.playerStatus()).apply(body(request));
        }
        if (path.equals("/v1/offline-archive") || path.equals("/v1/essentials")
                || path.equals("/v1/world-entities") || path.equals("/v1/plugins") || path.equals("/v1/luckperms")) {
            requireMethod(request, "POST");
            var operation = switch (path) {
                case "/v1/offline-archive" -> operations.offlineArchive();
                case "/v1/essentials" -> operations.essentials();
                case "/v1/world-entities" -> operations.entities();
                case "/v1/luckperms" -> operations.luckPerms();
                default -> operations.plugins();
            };
            return allowed(operation).apply(body(request));
        }
        if (path.equals("/v1/settings")) {
            if (request.getRequestMethod().equals("GET")) {
                return allowed(operations.serverSettings()).get();
            }
            requireMethod(request, "POST");
            return allowed(operations.serverAction()).apply(body(request));
        }
        if (path.startsWith(ATTRIBUTE_PATH)) {
            requireMethod(request, "GET");
            UUID id = uuid(path.substring(ATTRIBUTE_PATH.length()), 404);
            return allowed(operations.attributes()).apply(id);
        }
        if (path.startsWith(OFFLINE_INVENTORY_PATH)) {
            requireMethod(request, "GET");
            UUID id = uuid(path.substring(OFFLINE_INVENTORY_PATH.length()), 404);
            return allowed(operations.offlineInventory()).apply(id);
        }
        if (path.startsWith(INVENTORY_PATH)) {
            String target = path.substring(INVENTORY_PATH.length());
            String[] parts = target.split("/", -1);
            if (parts.length == 2 && (parts[1].equals("move") || parts[1].equals("trash") || parts[1].equals("clear"))) {
                requireMethod(request, "POST");
                UUID id = uuid(parts[0], 404);
                var operation = switch (parts[1]) {
                    case "move" -> operations.move();
                    case "clear" -> operations.clearInventory();
                    default -> operations.trash();
                };
                return allowed(operation).apply(id, body(request));
            }
            requireMethod(request, "GET");
            return allowed(operations.inventory()).apply(uuid(target, 404));
        }
        throw new Failure(404);
    }

    static UUID uuid(String value, int errorStatus) {
        if (value.length() == 36) {
            try {
                UUID id = UUID.fromString(value);
                if (id.toString().equals(value)) {
                    return id;
                }
            } catch (IllegalArgumentException invalid) {
                throw new Failure(errorStatus);
            }
        }
        throw new Failure(errorStatus);
    }

    static String text(JsonObject request, String field, int limit) {
        var value = request.get(field);
        if (value != null && value.isJsonPrimitive() && value.getAsJsonPrimitive().isString()) {
            String text = value.getAsString();
            if (text.length() <= limit && text.codePoints().noneMatch(Character::isISOControl)) {
                return text;
            }
        }
        throw new Failure(400);
    }

    static boolean flag(JsonObject request, String field) {
        var value = request.get(field);
        if (value != null && value.isJsonPrimitive() && value.getAsJsonPrimitive().isBoolean()) {
            return value.getAsBoolean();
        }
        throw new Failure(400);
    }

    static double number(JsonObject request, String field) {
        var value = request.get(field);
        if (value != null && value.isJsonPrimitive() && value.getAsJsonPrimitive().isNumber()) {
            double result = value.getAsDouble();
            if (Double.isFinite(result)) {
                return result;
            }
        }
        throw new Failure(400);
    }

    static int integer(JsonObject request, String field, int minimum, int maximum) {
        double value = number(request, field);
        if (value < minimum || value > maximum || value != (int) value) {
            throw new Failure(400);
        }
        return (int) value;
    }

    private static <T> T allowed(T operation) {
        if (operation == null) {
            throw new Failure(403);
        }
        return operation;
    }

    private static void requireMethod(HttpExchange request, String method) {
        if (!method.equals(request.getRequestMethod())) {
            request.getResponseHeaders().set("Allow", method);
            throw new Failure(405);
        }
    }

    private static JsonObject itemBody(HttpExchange request) throws IOException {
        var data = body(request, 64 * 1024);
        if (!"give-item".equals(text(data,"action",24)) && data.toString().length()>MAX_BODY_BYTES)
            throw new Failure(413);
        return data;
    }

    private static JsonObject body(HttpExchange request) throws IOException {
        return body(request, MAX_BODY_BYTES);
    }

    private static JsonObject body(HttpExchange request, int limit) throws IOException {
        var headers = request.getRequestHeaders();
        String length = headers.getFirst("Content-Length");
        String type = headers.getFirst("Content-Type");
        if (length == null || !length.matches("[0-9]{1,6}") || type == null
                || !type.split(";", 2)[0].trim().equalsIgnoreCase("application/json")
                || headers.containsKey("Transfer-Encoding") || headers.containsKey("Content-Encoding")) {
            throw new Failure(400);
        }
        int size = Integer.parseInt(length);
        if (size < 2 || size > limit) {
            throw new Failure(400);
        }
        try {
            byte[] raw = request.getRequestBody().readNBytes(size);
            if (raw.length != size) {
                throw new Failure(400);
            }
            var payload = JsonParser.parseString(new String(raw, StandardCharsets.UTF_8));
            if (payload.isJsonObject()) {
                return payload.getAsJsonObject();
            }
        } catch (JsonParseException invalid) {
            throw new Failure(400);
        }
        throw new Failure(400);
    }

    private static void respond(HttpExchange request, int status, JsonObject payload) throws IOException {
        var headers = request.getResponseHeaders();
        headers.set("Cache-Control", "no-store");
        headers.set("Connection", "close");
        if (payload == null) {
            request.sendResponseHeaders(status, -1);
            return;
        }
        byte[] body = payload.toString().getBytes(StandardCharsets.UTF_8);
        headers.set("Content-Type", "application/json; charset=utf-8");
        headers.set("X-Content-Type-Options", "nosniff");
        request.sendResponseHeaders(status, body.length);
        request.getResponseBody().write(body);
    }

    @Override
    public void close() {
        server.stop(0);
        workers.shutdownNow();
    }
}
