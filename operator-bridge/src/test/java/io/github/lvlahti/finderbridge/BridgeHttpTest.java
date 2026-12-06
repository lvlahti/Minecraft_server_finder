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
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Base64;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.Test;

final class BridgeHttpTest {
    private static final String SECRET = "fixture password:نمونه";
    private static final BridgePassword PASSWORD = BridgePassword.create(SECRET);
    private static final UUID PLAYER = UUID.fromString("5d652f5c-7dc5-4617-8874-c268b94db709");
    private final HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();

    @Test
    void timeLimitRequiresCredentialsAndDoesNotRouteOtherPluginCommands() throws Exception {
        try (var server = new BridgeHttp(0, PASSWORD, BridgeHttpTest::roster, null)) {
            String read = "{\"action\":\"timelimit-read\",\"file\":\"schedule.yml\"}";
            assertEquals(401, request(server, "POST", "/v1/timelimit", null, read).statusCode());
            assertEquals(405, request(server, "GET", "/v1/timelimit", SECRET).statusCode());
            assertEquals(400, request(server, "POST", "/v1/timelimit", SECRET,
                    "{\"action\":\"authme-settings\"}").statusCode());
            assertEquals(403, request(server, "POST", "/v1/timelimit", SECRET, read).statusCode());
        }
    }

    @Test
    void rejectsMissingAndWrongKeysBeforeLookingUpPlayers() throws Exception {
        var reads = new AtomicInteger();
        try (var server = new BridgeHttp(0, PASSWORD, () -> {
            reads.incrementAndGet();
            return roster();
        }, null)) {
            assertEquals(401, request(server, "GET", "/v1/players", null).statusCode());
            assertEquals(401, request(server, "GET", "/v1/players", "wrong fixture password").statusCode());
            assertEquals(0, reads.get());

            var reply = request(server, "GET", "/v1/players", SECRET);
            assertEquals(200, reply.statusCode());
            assertEquals(roster().toString(), reply.body());
            assertEquals("no-store", reply.headers().firstValue("Cache-Control").orElseThrow());
            assertFalse(reply.body().contains(SECRET));
            assertEquals(1, reads.get());
        }
    }

    @Test
    void inventoryIsReadOnlyAndSelectsAnExactPlayer() throws Exception {
        var reads = new AtomicInteger();
        try (var server = new BridgeHttp(0, PASSWORD, BridgeHttpTest::roster, id -> {
            reads.incrementAndGet();
            if (!PLAYER.equals(id)) {
                return null;
            }
            var inventory = new JsonObject();
            inventory.addProperty("uuid", id.toString());
            return inventory;
        })) {
            String path = "/v1/inventory/" + PLAYER;
            assertEquals(405, request(server, "POST", path, SECRET).statusCode());
            assertEquals(404, request(server, "GET", path + "?other=1", SECRET).statusCode());
            assertEquals(404, request(server, "GET", "/v1/inventory/not-a-uuid", SECRET).statusCode());
            assertEquals(0, reads.get());

            var reply = request(server, "GET", path, SECRET);
            assertEquals(200, reply.statusCode());
            assertTrue(reply.body().contains(PLAYER.toString()));
            assertEquals(404, request(server, "GET", "/v1/inventory/" + UUID.randomUUID(), SECRET).statusCode());
            assertEquals(2, reads.get());
        }
    }

    @Test
    void operatorCanDisableInventoryWithoutDisablingRoster() throws Exception {
        try (var server = new BridgeHttp(0, PASSWORD, BridgeHttpTest::roster, null)) {
            assertEquals(403, request(server, "GET", "/v1/inventory/" + PLAYER, SECRET).statusCode());
            assertEquals(403, request(server, "GET", "/v1/bans", SECRET).statusCode());
            assertEquals(403, request(server, "POST", "/v1/moderation", SECRET, "{}").statusCode());
            assertEquals(403, request(server, "POST", "/v1/player-action", SECRET, "{}").statusCode());
            assertEquals(403, request(server, "GET", "/v1/settings", SECRET).statusCode());
            assertEquals(403, request(server, "GET", "/v1/attributes/" + PLAYER, SECRET).statusCode());
            assertEquals(403, request(server, "POST", "/v1/inventory/" + PLAYER + "/move", SECRET, "{}").statusCode());
            assertEquals(403, request(server, "POST", "/v1/inventory/" + PLAYER + "/trash", SECRET, "{}").statusCode());
            assertEquals(403, request(server, "POST", "/v1/player-batch", SECRET, "{}").statusCode());
            assertEquals(403, request(server, "POST", "/v1/authme", SECRET, "{}").statusCode());
            assertEquals(200, request(server, "GET", "/v1/players", SECRET).statusCode());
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
                }, id -> {
                    assertEquals(PLAYER, id);
                    return roster();
                }, BridgeHttpTest::roster, body -> {
                    assertEquals("freeze-ticks", body.get("setting").getAsString());
                    assertTrue(BridgeHttp.flag(body, "value"));
                    return roster();
                }, null, null, null, null, null);
        try (var server = new BridgeHttp(0, PASSWORD, operations)) {
            String action = "{\"action\":\"ban\",\"uuid\":\"" + PLAYER + "\"}";
            assertEquals(401, request(server, "POST", "/v1/moderation", null, action).statusCode());
            assertEquals(405, request(server, "GET", "/v1/moderation", SECRET).statusCode());
            assertEquals(400, request(server, "POST", "/v1/moderation", SECRET, "[{}]").statusCode());
            assertEquals(400, request(server, "POST", "/v1/moderation", SECRET, " ".repeat(4097)).statusCode());
            assertEquals(0, writes.get());
            assertEquals(200, request(server, "POST", "/v1/moderation", SECRET, action).statusCode());
            assertEquals(1, writes.get());
            assertEquals(200, request(server, "GET", "/v1/bans", SECRET).statusCode());
            assertEquals(409, request(server, "POST", "/v1/inventory/" + PLAYER + "/move", SECRET, "{\"to\":1}").statusCode());
            assertEquals(200, request(server, "POST", "/v1/player-action", SECRET, "{\"action\":\"gamemode\"}").statusCode());
            assertEquals(200, request(server, "GET", "/v1/attributes/" + PLAYER, SECRET).statusCode());
            assertEquals(401, request(server, "POST", "/v1/settings", null, "{\"setting\":\"freeze-ticks\",\"value\":true}").statusCode());
            assertEquals(200, request(server, "POST", "/v1/settings", SECRET, "{\"setting\":\"freeze-ticks\",\"value\":true}").statusCode());
        }
    }

    @Test
    void directoryTrashAndAccountRoutesRequireAuthenticatedExactRequests() throws Exception {
        var writes = new AtomicInteger();
        var operations = new BridgeHttp.Operations(BridgeHttpTest::roster, null, null, null, null, null, null,
                null, null, body -> {
                    assertEquals(40, BridgeHttp.number(body, "offset"));
                    return roster();
                }, id -> PLAYER.equals(id) ? roster() : null, (id, body) -> {
                    assertEquals(PLAYER, id);
                    assertEquals(2, BridgeHttp.number(body, "from"));
                    throw new BridgeHttp.Failure(409);
                }, body -> {
                    assertEquals("heal", BridgeHttp.text(body, "action", 24));
                    writes.incrementAndGet();
                    return roster();
                }, body -> {
                    assertEquals("set-password", BridgeHttp.text(body, "action", 16));
                    writes.incrementAndGet();
                    return roster();
                });
        String trash = "/v1/inventory/" + PLAYER + "/trash";
        String account = "{\"action\":\"set-password\",\"password\":\"fixture-player-secret\"}";
        try (var server = new BridgeHttp(0, PASSWORD, operations)) {
            assertEquals(401, request(server, "POST", "/v1/authme", null, account).statusCode());
            assertEquals(401, request(server, "POST", "/v1/player-batch", null, "{}").statusCode());
            assertEquals(401, request(server, "GET", "/v1/offline-inventory/" + PLAYER, null).statusCode());
            assertEquals(0, writes.get());
            assertEquals(405, request(server, "GET", trash, SECRET).statusCode());
            assertEquals(404, request(server, "POST", "/v1/inventory/invalid/trash", SECRET, "{}").statusCode());
            assertEquals(409, request(server, "POST", trash, SECRET, "{\"from\":2}").statusCode());
            assertEquals(200, request(server, "POST", "/v1/offline", SECRET, "{\"offset\":40}").statusCode());
            assertEquals(200, request(server, "GET", "/v1/offline-inventory/" + PLAYER, SECRET).statusCode());
            assertEquals(200, request(server, "POST", "/v1/player-batch", SECRET, "{\"action\":\"heal\"}").statusCode());
            var reply = request(server, "POST", "/v1/authme", SECRET, account);
            assertEquals(200, reply.statusCode());
            assertFalse(reply.body().contains("fixture-player-secret"));
            assertEquals(2, writes.get());
        }
    }

    @Test
    void restoresOnlyTheSaltedVerifierAndAcceptsTheOriginalPassword() {
        String stored = PASSWORD.stored();
        assertFalse(stored.contains(SECRET));
        BridgePassword loaded = BridgePassword.restore(stored);
        assertTrue(loaded.authorizes(authorization(SECRET)));
        assertFalse(loaded.authorizes(authorization("wrong fixture password")));
        assertFalse(loaded.authorizes("Basic %"));
    }

    @Test
    void moderationReasonsAcceptLegacyColorsAndStylesButKeepLiteralAmpersands() {
        var request = new JsonObject();
        request.addProperty("reason", "&A&lWarning&r &cRed §nUnderline & literal");
        assertEquals("§a§lWarning§r §cRed §nUnderline & literal", FinderBridge.moderationReason(request));
        request.addProperty("reason", "&a&l&r");
        assertEquals("Removed by a server operator", FinderBridge.moderationReason(request));
        request.addProperty("reason", "plain & literal");
        assertEquals("plain & literal", FinderBridge.moderationReason(request));
        request.addProperty("reason", "§cR&D");
        request.addProperty("reasonFormat", "section");
        assertEquals("§cR&D", FinderBridge.moderationReason(request));
    }

    @Test
    void newOperatorRoutesVerifyPasswordAndReturnOnlyKnownErrors() throws Exception {
        var actions = new AtomicInteger();
        var operations = new BridgeHttp.Operations(BridgeHttpTest::roster, null, null, null, null, null, null,
                null, null, null, null, null, null, null, body -> {
                    throw new BridgeHttp.Failure(409, "profile-online");
                }, body -> {
                    actions.incrementAndGet();
                    return roster();
                }, body -> {
                    actions.incrementAndGet();
                    return roster();
                }, body -> {
                    actions.incrementAndGet();
                    return roster();
                }, (id, body) -> {
                    assertEquals(PLAYER, id);
                    assertEquals(PLAYER.toString(), BridgeHttp.text(body, "revision", 36));
                    actions.incrementAndGet();
                    return roster();
                }, body -> {
                    actions.incrementAndGet();
                    return roster();
                }, new PlayerStatusAccess(null, false)::fetch);
        try (var server = new BridgeHttp(0, PASSWORD, operations)) {
            String clear = "/v1/inventory/" + PLAYER + "/clear";
            for (String route : new String[]{"/v1/offline-archive", "/v1/essentials", "/v1/world-entities",
                    "/v1/plugins", "/v1/luckperms", "/v1/player-status", clear}) {
                assertEquals(401, request(server, "POST", route, null, "{}").statusCode());
                assertEquals(405, request(server, "GET", route, SECRET).statusCode());
            }
            assertEquals(0, actions.get());
            assertEquals(403, request(server, "POST", "/v1/player-status", SECRET, "{\"action\":\"audit\"}").statusCode());
            assertEquals(200, request(server, "POST", "/v1/player-status", SECRET, "{\"action\":\"capabilities\"}").statusCode());
            var conflict = request(server, "POST", "/v1/offline-archive", SECRET, "{}");
            assertEquals(409, conflict.statusCode());
            assertEquals("{\"error\":\"profile-online\"}", conflict.body());
            for (String route : new String[]{"/v1/essentials", "/v1/world-entities", "/v1/plugins", "/v1/luckperms"}) {
                assertEquals(200, request(server, "POST", route, SECRET, "{}").statusCode());
            }
            assertEquals(200, request(server, "POST", clear, SECRET, "{\"revision\":\"" + PLAYER + "\"}").statusCode());
            assertEquals(5, actions.get());
        }
    }

    @Test
    void packagedConfigEnablesControlsAndRequiresAnOperatorPassword() throws Exception {
        try (var input = BridgeHttpTest.class.getResourceAsStream("/config.yml")) {
            String config = new String(input.readAllBytes(), StandardCharsets.UTF_8);
            assertTrue(config.contains("operator-password: ''"));
            for (String permission : new String[]{
                    "inventory-read", "inventory-write", "moderation", "player-management", "server-settings",
                    "authme-admin", "luckperms-admin"}) {
                assertTrue(config.contains(permission + ": true"));
            }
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

    private HttpResponse<String> request(BridgeHttp server, String method, String path, String password) throws Exception {
        return request(server, method, path, password, null);
    }

    private HttpResponse<String> request(BridgeHttp server, String method, String path, String password,
                                         String body) throws Exception {
        var request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + server.port() + path))
                .timeout(Duration.ofSeconds(4));
        if (body == null) {
            request.method(method, HttpRequest.BodyPublishers.noBody());
        } else {
            request.method(method, HttpRequest.BodyPublishers.ofString(body)).header("Content-Type", "application/json");
        }
        if (password != null) {
            request.header("Authorization", authorization(password));
        }
        return client.send(request.build(), HttpResponse.BodyHandlers.ofString());
    }

    private static String authorization(String password) {
        return "Basic " + Base64.getEncoder().encodeToString(("finder:" + password).getBytes(StandardCharsets.UTF_8));
    }
}
