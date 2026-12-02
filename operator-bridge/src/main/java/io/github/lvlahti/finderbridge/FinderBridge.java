package io.github.lvlahti.finderbridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.net.URL;
import java.time.Instant;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HexFormat;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.regex.Pattern;
import org.bukkit.BanList;
import org.bukkit.GameMode;
import org.bukkit.Location;
import org.bukkit.ban.ProfileBanList;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerQuitEvent;
import org.bukkit.inventory.EquipmentSlot;
import org.bukkit.inventory.ItemStack;
import org.bukkit.inventory.PlayerInventory;
import org.bukkit.plugin.IllegalPluginAccessException;
import org.bukkit.plugin.Plugin;
import org.bukkit.plugin.java.JavaPlugin;
import org.bukkit.profile.PlayerProfile;

public final class FinderBridge extends JavaPlugin implements Listener {
    private static final Pattern TEXTURE = Pattern.compile("/texture/([0-9a-f]{32,64})");
    private static final int SLOT_COUNT = 41;
    private static final EquipmentSlot[] ARMOR = {EquipmentSlot.FEET, EquipmentSlot.LEGS, EquipmentSlot.CHEST, EquipmentSlot.HEAD};
    private static final String[] ARMOR_NAMES = {"Feet", "Legs", "Chest", "Head"};
    private static final String BAN_SOURCE = "Minecraft Finder Bridge";
    private record Snapshot(UUID revision, ItemStack[] items) {}

    private final Map<UUID, Snapshot> inventories = new HashMap<>();
    private BridgeHttp bridge;
    private boolean inventoryRead;
    private boolean inventoryWrite;
    private boolean moderation;
    private boolean playerManagement;

    @Override
    public void onEnable() {
        saveDefaultConfig();
        String keyHash = getConfig().getString("key-sha256", "").trim();
        int port = getConfig().getInt("port", 8765);
        if (keyHash.isEmpty()) {
            getLogger().info("Bridge is off. Set key-sha256 in config.yml and restart the server.");
            return;
        }
        if (!keyHash.matches("[0-9a-fA-F]{64}") || port < 1 || port > 65535) {
            getLogger().warning("Bridge is off. Check key-sha256 and port in config.yml.");
            return;
        }
        inventoryWrite = getConfig().getBoolean("inventory-write");
        inventoryRead = inventoryWrite || getConfig().getBoolean("inventory-read");
        moderation = getConfig().getBoolean("moderation");
        playerManagement = getConfig().getBoolean("player-management");
        try {
            bridge = new BridgeHttp(port, HexFormat.of().parseHex(keyHash), new BridgeHttp.Operations(
                    () -> onServer(this::roster), inventoryRead ? uuid -> onServer(() -> inventory(uuid)) : null,
                    moderation ? () -> onServer(this::bans) : null,
                    moderation ? action -> onServer(() -> moderate(action)) : null,
                    inventoryWrite ? (id, action) -> onServer(() -> move(id, action)) : null,
                    playerManagement ? action -> onServer(() -> playerAction(action)) : null));
            if (inventoryWrite) {
                getServer().getPluginManager().registerEvents(this, this);
            }
            getLogger().info("Listening on 127.0.0.1:" + bridge.port());
        } catch (IOException error) {
            getLogger().warning("Bridge could not listen on 127.0.0.1:" + port + ". Check whether the port is available.");
        }
    }

    @Override
    public void onDisable() {
        if (bridge != null) {
            bridge.close();
        }
        inventories.clear();
    }

    @EventHandler
    public void onQuit(PlayerQuitEvent event) {
        inventories.remove(event.getPlayer().getUniqueId());
    }

    private <T> T onServer(Callable<T> action) {
        try {
            var task = getServer().getScheduler().callSyncMethod(this, action);
            try {
                return task.get(3, TimeUnit.SECONDS);
            } catch (InterruptedException interrupted) {
                task.cancel(false);
                Thread.currentThread().interrupt();
                throw new IllegalStateException(interrupted);
            } catch (TimeoutException timedOut) {
                task.cancel(false);
                throw new IllegalStateException(timedOut);
            }
        } catch (ExecutionException failed) {
            if (failed.getCause() instanceof BridgeHttp.Failure rejection) {
                throw rejection;
            }
            throw new IllegalStateException(failed);
        } catch (IllegalPluginAccessException unavailable) {
            throw new IllegalStateException(unavailable);
        }
    }

    private JsonObject roster() {
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("server", getServer().getName());
        result.addProperty("minecraft", getServer().getBukkitVersion());
        result.addProperty("maxPlayers", getServer().getMaxPlayers());
        result.addProperty("inventoryRead", inventoryRead);
        result.addProperty("inventoryWrite", inventoryWrite);
        result.addProperty("moderation", moderation);
        result.addProperty("playerManagement", playerManagement);
        if (playerManagement) {
            JsonArray worlds = new JsonArray();
            for (var world : getServer().getWorlds()) {
                JsonObject entry = new JsonObject();
                entry.addProperty("uuid", world.getUID().toString());
                entry.addProperty("name", world.getName());
                worlds.add(entry);
            }
            result.add("worlds", worlds);
        }
        JsonObject plugins = new JsonObject();
        for (String name : new String[]{"OpenInv", "AuthMe"}) {
            Plugin plugin = getServer().getPluginManager().getPlugin(name);
            if (plugin != null && plugin.isEnabled()) {
                plugins.addProperty(name, plugin.getDescription().getVersion());
            }
        }
        result.add("plugins", plugins);

        JsonArray players = new JsonArray();
        for (Player player : getServer().getOnlinePlayers()) {
            JsonObject row = new JsonObject();
            row.addProperty("name", player.getName());
            row.addProperty("uuid", player.getUniqueId().toString());
            row.addProperty("ping", player.getPing());
            row.addProperty("mode", player.getGameMode().name());
            String texture = textureId(player.getPlayerProfile().getTextures().getSkin());
            if (texture != null) {
                row.addProperty("texture", texture);
            }
            players.add(row);
        }
        result.add("players", players);
        return result;
    }

    static String textureId(URL skin) {
        if (skin == null || !skin.getHost().equalsIgnoreCase("textures.minecraft.net")
                || !(skin.getProtocol().equals("http") || skin.getProtocol().equals("https"))
                || skin.getPort() != -1 || skin.getUserInfo() != null || skin.getQuery() != null || skin.getRef() != null) {
            return null;
        }
        var path = TEXTURE.matcher(skin.getPath());
        return path.matches() ? path.group(1) : null;
    }

    private JsonObject inventory(UUID uuid) {
        Player player = getServer().getPlayer(uuid);
        if (player == null || !player.isOnline()) {
            return null;
        }
        return encodeInventory(uuid, snapshot(player));
    }

    private Snapshot snapshot(Player player) {
        PlayerInventory inventory = player.getInventory();
        ItemStack[] contents = new ItemStack[SLOT_COUNT];
        for (int i = 0; i < contents.length; i++) {
            ItemStack item = inventory.getItem(i);
            if (item != null && !item.getType().isAir() && item.getAmount() > 0) {
                contents[i] = inventoryWrite ? item.clone() : item;
            }
        }
        if (!inventoryWrite) {
            return new Snapshot(null, contents);
        }
        UUID id = player.getUniqueId();
        Snapshot current = inventories.get(id);
        if (current == null || !Arrays.equals(current.items(), contents)) {
            current = new Snapshot(UUID.randomUUID(), contents);
            inventories.put(id, current);
        }
        return current;
    }

    private JsonObject encodeInventory(UUID uuid, Snapshot current) {
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("uuid", uuid.toString());
        if (current.revision() != null) {
            result.addProperty("revision", current.revision().toString());
        }
        JsonArray slots = new JsonArray();
        for (int i = 0; i < current.items().length; i++) {
            ItemStack item = current.items()[i];
            if (item != null) {
                addItem(slots, i, item);
            }
        }
        result.add("slots", slots);
        return result;
    }

    private static void addItem(JsonArray slots, int index, ItemStack item) {
        JsonObject row = new JsonObject();
        row.addProperty("index", index);
        if (index < 36) {
            row.addProperty("section", index < 9 ? "Hotbar" : "Inventory");
            row.addProperty("slot", String.valueOf(index + 1));
        } else if (index < 40) {
            row.addProperty("section", "Armor");
            row.addProperty("slot", ARMOR_NAMES[index - 36]);
        } else {
            row.addProperty("section", "Off Hand");
            row.addProperty("slot", "Off Hand");
        }
        row.addProperty("item", item.getType().getKey().toString());
        row.addProperty("amount", item.getAmount());
        if (!item.hasItemMeta()) {
            slots.add(row);
            return;
        }
        var meta = item.getItemMeta();
        if (meta != null && meta.hasDisplayName()) {
            String name = meta.getDisplayName();
            row.addProperty("name", name.substring(0, Math.min(name.length(), 160)));
        }
        slots.add(row);
    }

    private JsonObject move(UUID id, JsonObject action) {
        int from = slot(action, "from");
        int to = slot(action, "to");
        UUID revision = BridgeHttp.uuid(text(action, "revision", 36), 400);
        if (from == to) {
            throw new BridgeHttp.Failure(400);
        }
        Player player = getServer().getPlayer(id);
        if (player == null || !player.isOnline()) {
            return null;
        }
        Snapshot current = snapshot(player);
        ItemStack source = current.items()[from];
        ItemStack destination = current.items()[to];
        if (!revision.equals(current.revision()) || source == null) {
            throw new BridgeHttp.Failure(409);
        }
        if (!fits(from, destination) || !fits(to, source)) {
            throw new BridgeHttp.Failure(422);
        }
        var inventory = player.getInventory();
        inventory.setItem(to, source.clone());
        try {
            inventory.setItem(from, destination == null ? null : destination.clone());
        } catch (RuntimeException failed) {
            inventory.setItem(to, destination == null ? null : destination.clone());
            throw failed;
        }
        player.updateInventory();
        getLogger().info("Moved inventory slots " + from + " and " + to + " for " + id + " via Finder Bridge.");
        return encodeInventory(id, snapshot(player));
    }

    private static boolean fits(int slot, ItemStack item) {
        return item == null || slot < 36 || slot == 40 || item.getType().getEquipmentSlot() == ARMOR[slot - 36];
    }

    private static int slot(JsonObject action, String key) {
        var value = action.get(key);
        if (value != null && value.isJsonPrimitive() && value.getAsJsonPrimitive().isNumber()
                && value.getAsString().matches("[0-9]{1,2}")) {
            int index = value.getAsInt();
            if (index >= 0 && index < SLOT_COUNT) {
                return index;
            }
        }
        throw new BridgeHttp.Failure(400);
    }

    private JsonObject bans() {
        ProfileBanList list = getServer().getBanList(BanList.Type.PROFILE);
        JsonArray entries = new JsonArray();
        Instant now = Instant.now();
        for (var entry : list.getEntries()) {
            Object target = entry.getBanTarget();
            var expiration = entry.getExpiration();
            if (target instanceof PlayerProfile profile && profile.getUniqueId() != null
                    && (expiration == null || expiration.toInstant().isAfter(now))) {
                JsonObject row = new JsonObject();
                row.addProperty("uuid", profile.getUniqueId().toString());
                row.addProperty("name", profile.getName());
                row.addProperty("reason", entry.getReason());
                if (expiration != null) {
                    row.addProperty("expires", expiration.toInstant().toString());
                }
                entries.add(row);
            }
        }
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.add("bans", entries);
        return result;
    }

    private JsonObject moderate(JsonObject request) {
        UUID id = BridgeHttp.uuid(text(request, "uuid", 36), 400);
        String action = text(request, "action", 5);
        String reason = request.has("reason") ? text(request, "reason", 200).strip() : "";
        if (reason.isEmpty()) {
            reason = "Removed by a server operator";
        }
        switch (action) {
            case "kick", "ban" -> {
                Player player = getServer().getPlayer(id);
                if (player == null || !player.isOnline()) {
                    return null;
                }
                if (action.equals("ban")) {
                    if (player.ban(reason, (Instant) null, BAN_SOURCE, true) == null) {
                        throw new BridgeHttp.Failure(409);
                    }
                } else {
                    player.kickPlayer(reason);
                }
            }
            case "unban" -> {
                ProfileBanList list = getServer().getBanList(BanList.Type.PROFILE);
                PlayerProfile profile = null;
                for (var entry : list.getEntries()) {
                    Object target = entry.getBanTarget();
                    if (target instanceof PlayerProfile match && id.equals(match.getUniqueId())) {
                        profile = match;
                        break;
                    }
                }
                if (profile == null || !list.isBanned(profile)) {
                    return null;
                }
                list.pardon(profile);
            }
            default -> throw new BridgeHttp.Failure(400);
        }
        getLogger().info("Finder Bridge " + action + " for " + id);
        return acknowledgement(id);
    }

    private JsonObject playerAction(JsonObject request) {
        UUID id = BridgeHttp.uuid(text(request, "uuid", 36), 400);
        String action = text(request, "action", 24);
        Player player = getServer().getPlayer(id);
        if (player == null || !player.isOnline()) {
            return null;
        }
        switch (action) {
            case "gamemode" -> {
                GameMode mode;
                try {
                    mode = GameMode.valueOf(text(request, "mode", 10));
                } catch (IllegalArgumentException invalid) {
                    throw new BridgeHttp.Failure(400);
                }
                player.setGameMode(mode);
                if (player.getGameMode() != mode) {
                    throw new BridgeHttp.Failure(409);
                }
            }
            case "teleport-player" -> {
                UUID target = BridgeHttp.uuid(text(request, "target", 36), 400);
                if (target.equals(id)) {
                    throw new BridgeHttp.Failure(400);
                }
                Player destination = getServer().getPlayer(target);
                if (destination == null || !destination.isOnline()) {
                    return null;
                }
                if (!player.teleport(destination.getLocation())) {
                    throw new BridgeHttp.Failure(409);
                }
            }
            case "teleport-coordinate" -> {
                var world = getServer().getWorld(BridgeHttp.uuid(text(request, "world", 36), 400));
                if (world == null) {
                    return null;
                }
                Location position = player.getLocation();
                Location destination = new Location(world, coordinate(request, "x"), coordinate(request, "y"),
                        coordinate(request, "z"), position.getYaw(), position.getPitch());
                if (!player.teleport(destination)) {
                    throw new BridgeHttp.Failure(409);
                }
            }
            case "heal" -> {
                if (player.isDead()) {
                    throw new BridgeHttp.Failure(409);
                }
                player.setHealth(player.getMaxHealth());
                player.setFoodLevel(20);
                player.setSaturation(20);
            }
            default -> throw new BridgeHttp.Failure(400);
        }
        getLogger().info("Finder Bridge " + action + " for " + id);
        return acknowledgement(id);
    }

    private static double coordinate(JsonObject request, String field) {
        var value = request.get(field);
        if (value != null && value.isJsonPrimitive() && value.getAsJsonPrimitive().isNumber()) {
            double coordinate = value.getAsDouble();
            if (Double.isFinite(coordinate) && Math.abs(coordinate) <= 29_999_984) {
                return coordinate;
            }
        }
        throw new BridgeHttp.Failure(400);
    }

    private static JsonObject acknowledgement(UUID id) {
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("uuid", id.toString());
        return result;
    }

    private static String text(JsonObject request, String field, int limit) {
        var value = request.get(field);
        if (value != null && value.isJsonPrimitive() && value.getAsJsonPrimitive().isString()) {
            String text = value.getAsString();
            if (text.length() <= limit && text.codePoints().noneMatch(Character::isISOControl)) {
                return text;
            }
        }
        throw new BridgeHttp.Failure(400);
    }
}
