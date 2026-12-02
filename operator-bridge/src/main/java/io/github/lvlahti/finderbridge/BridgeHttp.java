package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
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
import java.util.function.Function;
import java.util.function.Supplier;
import java.util.regex.Pattern;

final class BridgeHttp implements AutoCloseable {
    private static final Pattern AUTH = Pattern.compile("Bearer ([A-Za-z0-9_-]{43})");
    private static final String INVENTORY_PATH = "/v1/inventory/";
    private final HttpServer server;
    private final ThreadPoolExecutor workers;
    private final byte[] keyHash;
    private final Supplier<JsonObject> roster;
    private final Function<UUID, JsonObject> inventory;

    BridgeHttp(int port, byte[] keyHash, Supplier<JsonObject> roster,
               Function<UUID, JsonObject> inventory) throws IOException {
        this.keyHash = keyHash.clone();
        this.roster = roster;
        this.inventory = inventory;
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
            if (!request.getRequestMethod().equals("GET")) {
                request.getResponseHeaders().set("Allow", "GET");
                respond(request, 405, null);
                return;
            }
            var uri = request.getRequestURI();
            if (uri.getRawQuery() != null) {
                respond(request, 404, null);
                return;
            }
            JsonObject response;
            String path = uri.getRawPath();
            try {
                if (path.equals("/v1/players")) {
                    response = roster.get();
                } else if (path.startsWith(INVENTORY_PATH) && path.length() == INVENTORY_PATH.length() + 36) {
                    String id = path.substring(INVENTORY_PATH.length());
                    UUID uuid = UUID.fromString(id);
                    if (!uuid.toString().equals(id)) {
                        respond(request, 404, null);
                        return;
                    }
                    if (inventory == null) {
                        respond(request, 403, null);
                        return;
                    }
                    response = inventory.apply(uuid);
                } else {
                    respond(request, 404, null);
                    return;
                }
            } catch (IllegalArgumentException invalidId) {
                respond(request, 404, null);
                return;
            } catch (IllegalStateException serverUnavailable) {
                respond(request, 503, null);
                return;
            }
            respond(request, response == null ? 404 : 200, response);
        }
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
