package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParseException;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.function.BiFunction;
import java.util.function.Function;
import java.util.function.Supplier;
import java.util.regex.Pattern;

final class BridgeHttp implements AutoCloseable {
    private static final Pattern AUTH = Pattern.compile("Bearer ([A-Za-z0-9_-]{43})");
    private static final String INVENTORY_PATH = "/v1/inventory/";
    private static final int MAX_BODY_BYTES = 4096;

    record Operations(Supplier<JsonObject> roster, Function<UUID, JsonObject> inventory,
                      Supplier<JsonObject> bans, Function<JsonObject, JsonObject> moderate,
                      BiFunction<UUID, JsonObject, JsonObject> move,
                      Function<JsonObject, JsonObject> playerAction) {}

    static final class Failure extends RuntimeException {
        final int status;

        Failure(int status) {
            this.status = status;
        }
    }

    private final HttpServer server;
    private final ThreadPoolExecutor workers;
    private final byte[] keyHash;
    private final Operations operations;

    BridgeHttp(int port, byte[] keyHash, Supplier<JsonObject> roster,
               Function<UUID, JsonObject> inventory) throws IOException {
        this(port, keyHash, new Operations(roster, inventory, null, null, null, null));
    }

    BridgeHttp(int port, byte[] keyHash, Operations operations) throws IOException {
        this.keyHash = keyHash.clone();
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
        var candidate = AUTH.matcher(values.getFirst());
        return candidate.matches() && MessageDigest.isEqual(keyHash, digest(candidate.group(1)));
    }

    static byte[] digest(String key) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(key.getBytes(StandardCharsets.US_ASCII));
        } catch (NoSuchAlgorithmException impossible) {
            throw new AssertionError(impossible);
        }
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
                respond(request, failure.status, null);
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
            return allowed(operations.playerAction()).apply(body(request));
        }
        if (path.startsWith(INVENTORY_PATH)) {
            String target = path.substring(INVENTORY_PATH.length());
            if (target.endsWith("/move")) {
                requireMethod(request, "POST");
                UUID id = uuid(target.substring(0, target.length() - "/move".length()), 404);
                return allowed(operations.move()).apply(id, body(request));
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

    private static JsonObject body(HttpExchange request) throws IOException {
        var headers = request.getRequestHeaders();
        String length = headers.getFirst("Content-Length");
        String type = headers.getFirst("Content-Type");
        if (length == null || !length.matches("[0-9]{1,4}") || type == null
                || !type.split(";", 2)[0].trim().equalsIgnoreCase("application/json")
                || headers.containsKey("Transfer-Encoding") || headers.containsKey("Content-Encoding")) {
            throw new Failure(400);
        }
        int size = Integer.parseInt(length);
        if (size < 2 || size > MAX_BODY_BYTES) {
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
