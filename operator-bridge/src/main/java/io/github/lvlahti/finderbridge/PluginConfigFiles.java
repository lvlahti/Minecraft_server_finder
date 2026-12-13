package io.github.lvlahti.finderbridge;

import com.google.gson.Gson;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;
import com.google.gson.JsonPrimitive;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;
import org.bukkit.Server;
import org.bukkit.configuration.InvalidConfigurationException;
import org.bukkit.configuration.file.YamlConfiguration;
import org.bukkit.plugin.Plugin;

/** Structured edits of existing YAML preferences, scoped to installed plugins. */
final class PluginConfigFiles {
    private static final int MAX_FILE_BYTES = 512 * 1024;
    private static final int MAX_VALUE_BYTES = 2048;
    private static final int MAX_FIELDS = 2000;
    private static final Gson JSON = new Gson();
    private static final Set<String> FILES = Set.of("config.yml", "config.yaml", "settings.yml", "settings.yaml",
            "messages.yml", "messages.yaml", "commands.yml");
    private static final Pattern WORLD_CONFIG = Pattern.compile("worlds/[a-zA-Z0-9_.-]{1,100}/config\\.yml");
    private static final Pattern PRIVATE_KEY = Pattern.compile(
            "(?:password|passwd|passphrase|secret|token|apikey|privatekey|credential|databaseurl|connectionstring|authorization)");
    private final Server server;
    private final boolean authMe;
    private final boolean luckPerms;

    PluginConfigFiles(Server server, boolean authMe, boolean luckPerms) {
        this.server = server;
        this.authMe = authMe;
        this.luckPerms = luckPerms;
    }

    JsonArray available() {
        JsonArray result = new JsonArray();
        for (Plugin plugin : server.getPluginManager().getPlugins()) {
            if (eligible(plugin) && FILES.stream().anyMatch(name -> file(plugin, name) != null)) {
                result.add(plugin.getName());
            }
        }
        return result;
    }

    private boolean eligible(Plugin plugin) {
        if (plugin == null || !plugin.isEnabled()) return false;
        return switch (plugin.getName().toLowerCase(Locale.ROOT)) {
            case "minecraftfinderbridge" -> false;
            case "authme" -> authMe;
            case "luckperms" -> luckPerms;
            default -> true;
        };
    }

    JsonObject execute(String action, JsonObject request) {
        Plugin plugin = server.getPluginManager().getPlugin(BridgeHttp.text(request, "plugin", 100));
        if (!eligible(plugin)) throw new BridgeHttp.Failure(403);
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        try {
            if (action.equals("config-files")) {
                var files = new ArrayList<>(FILES.stream().sorted().filter(name -> file(plugin, name) != null).toList());
                if (plugin.getName().equalsIgnoreCase("WorldGuard")) {
                    Path worlds = plugin.getDataFolder().toPath().resolve("worlds");
                    if (Files.isDirectory(worlds, LinkOption.NOFOLLOW_LINKS)) {
                        try (var entries = Files.list(worlds)) {
                            entries.map(path -> "worlds/" + path.getFileName() + "/config.yml")
                                    .filter(name -> file(plugin, name) != null).sorted().limit(128).forEach(files::add);
                        }
                    }
                }
                result.add("files", JSON.toJsonTree(files));
                return result;
            }
            Path path = file(plugin, BridgeHttp.text(request, "file", 145));
            if (path == null) throw new BridgeHttp.Failure(404, "plugin-config");
            byte[] bytes = read(path);
            String revision = digest(bytes);
            var yaml = parse(bytes);
            if (action.equals("config-set")) {
                if (!revision.equals(BridgeHttp.text(request, "revision", 64))) {
                    throw new BridgeHttp.Failure(409, "plugin-config-changed");
                }
                String key = BridgeHttp.text(request, "key", 512);
                Object current = yaml.get(key);
                if (!editable(key, current)) throw new BridgeHttp.Failure(403);
                JsonElement supplied = request.get("value");
                Object updated = checkedValue(current, supplied);
                if (!editable(key, updated)) throw new BridgeHttp.Failure(422, "plugin-config");
                yaml.set(key, updated);
                String saved = yaml.saveToString();
                byte[] encoded = saved.getBytes(java.nio.charset.StandardCharsets.UTF_8);
                if (encoded.length > MAX_FILE_BYTES) throw new BridgeHttp.Failure(422, "plugin-config");
                parse(encoded);
                if (!digest(read(path)).equals(revision)) throw new BridgeHttp.Failure(409, "plugin-config-changed");
                BridgeData.writeText(path, saved);
                revision = digest(encoded);
            }
            JsonArray fields = new JsonArray();
            for (var entry : yaml.getValues(true).entrySet()) {
                String key = entry.getKey();
                Object value = entry.getValue();
                if (!editable(key, value) || !value.equals(yaml.get(key))) continue;
                JsonObject row = new JsonObject();
                row.addProperty("key", key);
                row.add("value", JSON.toJsonTree(value));
                String help = helpFor(yaml, key);
                if (!help.isEmpty()) row.addProperty("help", help);
                fields.add(row);
                if (fields.size() == MAX_FIELDS) break;
            }
            result.addProperty("revision", revision);
            result.add("fields", fields);
            return result;
        } catch (IOException | InvalidConfigurationException | IllegalArgumentException invalid) {
            throw new BridgeHttp.Failure(422, "plugin-config");
        }
    }

    private static Path file(Plugin plugin, String name) {
        boolean world = plugin.getName().equalsIgnoreCase("WorldGuard") && WORLD_CONFIG.matcher(name).matches();
        if (!world && !FILES.contains(name)) return null;
        Path root = plugin.getDataFolder().toPath().toAbsolutePath().normalize();
        if (!Files.isDirectory(root, LinkOption.NOFOLLOW_LINKS)) return null;
        Path candidate = root.resolve(name).normalize();
        if (!candidate.startsWith(root)) return null;
        for (Path part = candidate; !part.equals(root); part = part.getParent()) {
            if (Files.isSymbolicLink(part)) return null;
        }
        return Files.isRegularFile(candidate, LinkOption.NOFOLLOW_LINKS) ? candidate : null;
    }

    private static byte[] read(Path path) throws IOException {
        try (var stream = Files.newInputStream(path, LinkOption.NOFOLLOW_LINKS)) {
            byte[] contents = stream.readNBytes(MAX_FILE_BYTES + 1);
            if (contents.length > MAX_FILE_BYTES) throw new IOException("Configuration too large");
            return contents;
        }
    }

    private static YamlConfiguration parse(byte[] bytes) throws InvalidConfigurationException {
        var yaml = new YamlConfiguration();
        yaml.options().parseComments(true);
        yaml.loadFromString(new String(bytes, java.nio.charset.StandardCharsets.UTF_8));
        return yaml;
    }

    private static String digest(byte[] bytes) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException unavailable) {
            throw new IllegalStateException(unavailable);
        }
    }

    static String helpFor(YamlConfiguration yaml, String key) {
        var lines = new ArrayList<>(yaml.getComments(key));
        lines.addAll(yaml.getInlineComments(key));
        StringBuilder help = new StringBuilder();
        for (String line : lines) {
            if (line == null || line.isBlank() || !scalar(line)
                    || line.matches("(?is).*(?:password|passwd|secret|token|api[-_ ]?key)\\s*[:=]\\s*\\S+.*")) continue;
            if (!help.isEmpty()) help.append('\n');
            help.append(line.strip());
            if (help.length() > 700) return help.substring(0, 700).stripTrailing() + "…";
        }
        return help.toString();
    }

    static boolean editable(String key, Object value) {
        String normalize = key.toLowerCase(Locale.ROOT).replaceAll("[^a-z0-9.]", "");
        if (key.length() > 512 || PRIVATE_KEY.matcher(normalize).find()) return false;
        if (value instanceof List<?> list) {
            if (list.size() > 100 || list.stream().anyMatch(item -> !scalar(item))) return false;
        } else if (!scalar(value)) return false;
        return JSON.toJson(value).getBytes(java.nio.charset.StandardCharsets.UTF_8).length <= MAX_VALUE_BYTES;
    }

    private static boolean scalar(Object value) {
        if (value instanceof String text) {
            return !text.matches("(?is).*://[^/\\s]+@.*")
                    && !text.matches("(?is).*[?&](?:token|password|secret|api[-_]?key)=[^&]+.*");
        }
        return value instanceof Boolean || value instanceof Integer || value instanceof Long
                || value instanceof Double number && Double.isFinite(number);
    }

    static Object checkedValue(Object current, JsonElement value) {
        if (value == null) throw new BridgeHttp.Failure(400);
        if (current instanceof List<?> oldList) {
            if (!value.isJsonArray() || value.getAsJsonArray().size() > 100) throw new BridgeHttp.Failure(400);
            var list = new ArrayList<>();
            for (var item : value.getAsJsonArray()) {
                if (!item.isJsonPrimitive()) throw new BridgeHttp.Failure(400);
                JsonPrimitive p = item.getAsJsonPrimitive();
                Object decoded = p.isString() ? p.getAsString() : p.isBoolean() ? p.getAsBoolean() : decodedNumber(p);
                if (!oldList.isEmpty() && oldList.stream().noneMatch(example -> example instanceof Number
                        ? decoded instanceof Number : example.getClass().equals(decoded.getClass()))) {
                    throw new BridgeHttp.Failure(400);
                }
                list.add(decoded);
            }
            return list;
        }
        if (value.isJsonPrimitive()) {
            var p = value.getAsJsonPrimitive();
            if (current instanceof String && p.isString()) return p.getAsString();
            if (current instanceof Boolean && p.isBoolean()) return p.getAsBoolean();
            if (p.isNumber()) {
                try {
                    if (current instanceof Integer) return p.getAsBigDecimal().intValueExact();
                    if (current instanceof Long) return p.getAsBigDecimal().longValueExact();
                    if (current instanceof Double && Double.isFinite(p.getAsDouble())) return p.getAsDouble();
                } catch (ArithmeticException invalid) {
                    throw new BridgeHttp.Failure(400);
                }
            }
        }
        throw new BridgeHttp.Failure(400);
    }

    private static Number decodedNumber(JsonPrimitive p) {
        try {
            long number = p.getAsBigDecimal().longValueExact();
            if (number >= Integer.MIN_VALUE && number <= Integer.MAX_VALUE) return (int) number;
            return number;
        } catch (ArithmeticException invalid) {
            if (!Double.isFinite(p.getAsDouble())) throw new BridgeHttp.Failure(400);
            return p.getAsDouble();
        }
    }
}
