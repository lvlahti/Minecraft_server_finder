package io.github.lvlahti.finderbridge;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.google.gson.JsonObject;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

final class BridgeHttpTest {
    private static final String KEY = "a".repeat(43);
    private static final UUID PLAYER = UUID.fromString("5d652f5c-7dc5-4617-8874-c268b94db709");
    private final HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();

    @Test
    void rejectsMissingAndWrongKeysBeforeLookingUpPlayers() throws Exception {
        var reads = new AtomicInteger();
        try (var server = new BridgeHttp(0, BridgeHttp.digest(KEY), () -> {
            reads.incrementAndGet();
            return roster();
        }, null)) {
            assertEquals(401, request(server, "GET", "/v1/players", null).statusCode());
            assertEquals(401, request(server, "GET", "/v1/players", "b".repeat(43)).statusCode());
            assertEquals(0, reads.get());

            var reply = request(server, "GET", "/v1/players", KEY);
            assertEquals(200, reply.statusCode());
            assertEquals(roster().toString(), reply.body());
            assertEquals("no-store", reply.headers().firstValue("Cache-Control").orElseThrow());
            assertFalse(reply.body().contains(KEY));
            assertEquals(1, reads.get());
        }
    }

    @Test
    void inventoryIsReadOnlyAndSelectsAnExactPlayer() throws Exception {
        var reads = new AtomicInteger();
        try (var server = new BridgeHttp(0, BridgeHttp.digest(KEY), BridgeHttpTest::roster, id -> {
            reads.incrementAndGet();
            if (!PLAYER.equals(id)) {
                return null;
            }
            var inventory = new JsonObject();
            inventory.addProperty("uuid", id.toString());
            return inventory;
        })) {
            String path = "/v1/inventory/" + PLAYER;
            assertEquals(405, request(server, "POST", path, KEY).statusCode());
            assertEquals(404, request(server, "GET", path + "?other=1", KEY).statusCode());
            assertEquals(404, request(server, "GET", "/v1/inventory/not-a-uuid", KEY).statusCode());
            assertEquals(0, reads.get());

            var reply = request(server, "GET", path, KEY);
            assertEquals(200, reply.statusCode());
            assertTrue(reply.body().contains(PLAYER.toString()));
            assertEquals(404, request(server, "GET", "/v1/inventory/" + UUID.randomUUID(), KEY).statusCode());
            assertEquals(2, reads.get());
        }
    }

    @Test
    void operatorCanDisableInventoryWithoutDisablingRoster() throws Exception {
        try (var server = new BridgeHttp(0, BridgeHttp.digest(KEY), BridgeHttpTest::roster, null)) {
            assertEquals(403, request(server, "GET", "/v1/inventory/" + PLAYER, KEY).statusCode());
            assertEquals(403, request(server, "GET", "/v1/bans", KEY).statusCode());
            assertEquals(403, request(server, "POST", "/v1/moderation", KEY, "{}").statusCode());
            assertEquals(403, request(server, "POST", "/v1/player-action", KEY, "{}").statusCode());
            assertEquals(403, request(server, "POST", "/v1/inventory/" + PLAYER + "/move", KEY, "{}").statusCode());
            assertEquals(200, request(server, "GET", "/v1/players", KEY).statusCode());
        }
    }

    @Test
    void writesRequireAnAuthenticatedJsonPostToAnEnabledRoute() throws Exception {
        var writes = new AtomicInteger();
        var operations = new BridgeHttp.Operations(BridgeHttpTest::roster, null, BridgeHttpTest::roster,
                body -> {
                    assertEquals(PLAYER.toString(), body.get("uuid").getAsString());
                    writes.incrementAndGet();
                    return roster();
                }, (id, body) -> {
                    assertEquals(PLAYER, id);
                    assertEquals(1, body.get("to").getAsInt());
                    throw new BridgeHttp.Failure(409);
                }, body -> {
                    assertEquals("gamemode", body.get("action").getAsString());
                    return roster();
                });
        try (var server = new BridgeHttp(0, BridgeHttp.digest(KEY), operations)) {
            String action = "{\"action\":\"ban\",\"uuid\":\"" + PLAYER + "\"}";
            assertEquals(401, request(server, "POST", "/v1/moderation", null, action).statusCode());
            assertEquals(405, request(server, "GET", "/v1/moderation", KEY).statusCode());
            assertEquals(400, request(server, "POST", "/v1/moderation", KEY, "[{}]").statusCode());
            assertEquals(400, request(server, "POST", "/v1/moderation", KEY, " ".repeat(4097)).statusCode());
            assertEquals(0, writes.get());
            assertEquals(200, request(server, "POST", "/v1/moderation", KEY, action).statusCode());
            assertEquals(1, writes.get());
            assertEquals(200, request(server, "GET", "/v1/bans", KEY).statusCode());
            assertEquals(409, request(server, "POST", "/v1/inventory/" + PLAYER + "/move", KEY, "{\"to\":1}").statusCode());
            assertEquals(200, request(server, "POST", "/v1/player-action", KEY, "{\"action\":\"gamemode\"}").statusCode());
        }
    }

    @Test
    void skinIdAcceptsOnlyTheMinecraftTextureHost() throws Exception {
        String hash = "a".repeat(64);
        assertEquals(hash, FinderBridge.textureId(URI.create("http://textures.minecraft.net/texture/" + hash).toURL()));
        assertNull(FinderBridge.textureId(URI.create("https://example.test/texture/" + hash).toURL()));
        assertNull(FinderBridge.textureId(URI.create("https://textures.minecraft.net:443/texture/" + hash).toURL()));
        assertNull(FinderBridge.textureId(URI.create("https://textures.minecraft.net/texture/" + hash + "?x").toURL()));
    }

    private static JsonObject roster() {
        var result = new JsonObject();
        result.addProperty("protocol", 1);
        return result;
    }

    private HttpResponse<String> request(BridgeHttp server, String method, String path, String key) throws Exception {
        return request(server, method, path, key, null);
    }

    private HttpResponse<String> request(BridgeHttp server, String method, String path, String key,
                                         String body) throws Exception {
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + server.port() + path))
                .timeout(Duration.ofSeconds(4));
        if (body == null) {
            request.method(method, HttpRequest.BodyPublishers.noBody());
        } else {
            request.method(method, HttpRequest.BodyPublishers.ofString(body)).header("Content-Type", "application/json");
        }
        if (key != null) {
            request.header("Authorization", "Bearer " + key);
        }
        return client.send(request.build(), HttpResponse.BodyHandlers.ofString());
    }
}
