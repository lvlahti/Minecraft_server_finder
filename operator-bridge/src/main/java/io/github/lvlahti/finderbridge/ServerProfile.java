package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.Base64;
import java.util.UUID;
import javax.imageio.ImageIO;
import org.bukkit.Server;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.server.ServerListPingEvent;
import org.bukkit.util.CachedServerIcon;

final class ServerProfile implements Listener {
    private static final int PNG_LIMIT = 65536;
    private static final long PNG_SIGNATURE = 0x89504e470d0a1a0aL;
    private final Server server;
    private final Path file;
    private volatile Profile override;
    private record Profile(String motd, String png, CachedServerIcon icon, String revision) {}

    ServerProfile(Server server, Path directory) {
        this.server = server;
        file = directory.resolve("server-profile.json");
        try {
            if (!Files.exists(file)) return;
            if (Files.size(file) > 224 * 1024) throw new IOException("Server profile is too large");
            var data = JsonParser.parseString(Files.readString(file)).getAsJsonObject();
            override = profile(data.get("motd").getAsString(), data.get("icon").getAsString());
        } catch (Exception failed) {
            server.getLogger().warning("Finder Bridge could not load server-profile.json. The server defaults can be edited in the panel.");
        }
    }

    private Profile profile(String motd, String png) throws Exception {
        if (motd.length() > 512 || motd.lines().count() > 2 || motd.chars().anyMatch(c -> c < 32 && c != '\n')) {
            throw new IllegalArgumentException("Use up to two lines for the server description.");
        }
        CachedServerIcon icon = null;
        if (!png.isEmpty()) {
            if (png.length() > 4 * ((PNG_LIMIT + 2) / 3)) throw new IllegalArgumentException("The icon is too large.");
            byte[] raw = Base64.getDecoder().decode(png);
            validatePngHeader(raw);
            var image = ImageIO.read(new ByteArrayInputStream(raw));
            if (image == null || image.getWidth() != 64 || image.getHeight() != 64) {
                throw new IllegalArgumentException("Choose a valid 64 × 64 PNG.");
            }
            icon = server.loadServerIcon(image);
        }
        return new Profile(motd, png, icon, UUID.randomUUID().toString());
    }

    static void validatePngHeader(byte[] raw) {
        if (raw.length < 33 || raw.length > PNG_LIMIT) throw new IllegalArgumentException("Choose a valid 64 × 64 PNG.");
        var header = ByteBuffer.wrap(raw);
        if (header.getLong() != PNG_SIGNATURE || header.getInt() != 13 || header.getInt() != 0x49484452
                || header.getInt() != 64 || header.getInt() != 64) {
            throw new IllegalArgumentException("Choose a valid 64 × 64 PNG.");
        }
    }

    @EventHandler(priority = EventPriority.HIGHEST)
    public void ping(ServerListPingEvent event) {
        Profile profile = override;
        if (profile == null) return;
        event.setMotd(profile.motd());
        event.setServerIcon(profile.icon());
    }

    JsonObject execute(JsonObject request) {
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        try {
            Profile profile = override;
            if (request.get("action").getAsString().equals("profile-save")) {
                String revision = profile == null ? "" : profile.revision();
                if (!revision.equals(request.get("revision").getAsString())) {
                    throw new IllegalArgumentException("The profile changed. Close the editor and reopen it.");
                }
                profile = profile(request.get("motd").getAsString(), request.get("icon").getAsString());
                var data = new JsonObject();
                data.addProperty("motd", profile.motd());
                data.addProperty("icon", profile.png());
                Path temporary = Files.createTempFile(file.getParent(), "server-profile-", ".tmp");
                try {
                    Files.writeString(temporary, data.toString());
                    Files.move(temporary, file, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
                } finally {
                    Files.deleteIfExists(temporary);
                }
                override = profile;
            }
            result.addProperty("motd", profile == null ? server.getMotd() : profile.motd());
            result.addProperty("icon", profile == null ? originalIcon() : profile.png());
            result.addProperty("revision", profile == null ? "" : profile.revision());
        } catch (IllegalArgumentException invalid) {
            result.addProperty("error", invalid.getMessage());
        } catch (Exception failed) {
            result.addProperty("error", "Could not read or save the server profile.");
        }
        return result;
    }

    private String originalIcon() {
        Path path = Path.of("server-icon.png");
        try {
            if (!Files.isRegularFile(path) || Files.size(path) > PNG_LIMIT) return "";
            byte[] bytes = Files.readAllBytes(path);
            validatePngHeader(bytes);
            return Base64.getEncoder().encodeToString(bytes);
        } catch (IOException | IllegalArgumentException ignored) {
            return "";
        }
    }
}
