package io.github.lvlahti.finderbridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.net.URL;
import java.util.HexFormat;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.regex.Pattern;
import org.bukkit.entity.Player;
import org.bukkit.inventory.ItemStack;
import org.bukkit.plugin.IllegalPluginAccessException;
import org.bukkit.plugin.Plugin;
import org.bukkit.plugin.java.JavaPlugin;

public final class FinderBridge extends JavaPlugin {
    private static final Pattern TEXTURE = Pattern.compile("/texture/([0-9a-f]{32,64})");
    private BridgeHttp bridge;
    private boolean inventoryRead;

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
        inventoryRead = getConfig().getBoolean("inventory-read");
        try {
            bridge = new BridgeHttp(port, HexFormat.of().parseHex(keyHash), () -> onServer(this::roster),
                    inventoryRead ? uuid -> onServer(() -> inventory(uuid)) : null);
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
        } catch (ExecutionException | IllegalPluginAccessException unavailable) {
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
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("uuid", uuid.toString());
        JsonArray slots = new JsonArray();
        var inventory = player.getInventory();
        ItemStack[] storage = inventory.getStorageContents();
        for (int i = 0; i < storage.length; i++) {
            addItem(slots, i < 9 ? "Hotbar" : "Inventory", String.valueOf(i + 1), storage[i]);
        }
        addItem(slots, "Armor", "Head", inventory.getHelmet());
        addItem(slots, "Armor", "Chest", inventory.getChestplate());
        addItem(slots, "Armor", "Legs", inventory.getLeggings());
        addItem(slots, "Armor", "Feet", inventory.getBoots());
        addItem(slots, "Off Hand", "Off Hand", inventory.getItemInOffHand());
        result.add("slots", slots);
        return result;
    }

    private static void addItem(JsonArray slots, String section, String slot, ItemStack item) {
        if (item == null || item.getType().isAir() || item.getAmount() <= 0) {
            return;
        }
        JsonObject row = new JsonObject();
        row.addProperty("section", section);
        row.addProperty("slot", slot);
        row.addProperty("item", item.getType().getKey().toString());
        row.addProperty("amount", item.getAmount());
        var meta = item.getItemMeta();
        if (meta != null && meta.hasDisplayName()) {
            String name = meta.getDisplayName();
            row.addProperty("name", name.substring(0, Math.min(name.length(), 160)));
        }
        slots.add(row);
    }
}
