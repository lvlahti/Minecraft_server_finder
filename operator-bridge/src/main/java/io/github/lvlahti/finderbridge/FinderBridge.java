package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.flag;
import static io.github.lvlahti.finderbridge.BridgeHttp.number;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonArray;
import java.util.ArrayList;
import java.util.List;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.net.URL;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.time.Instant;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.regex.Pattern;
import org.bukkit.BanList;
import org.bukkit.GameMode;
import org.bukkit.Location;
import org.bukkit.Material;
import org.bukkit.NamespacedKey;
import org.bukkit.Registry;
import org.bukkit.attribute.Attribute;
import org.bukkit.attribute.AttributeInstance;
import org.bukkit.ban.ProfileBanList;
import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.enchantments.Enchantment;
import org.bukkit.inventory.meta.PotionMeta;
import org.bukkit.potion.PotionEffect;
import io.papermc.paper.datacomponent.DataComponentTypes;
import io.papermc.paper.datacomponent.item.Consumable;
import io.papermc.paper.datacomponent.item.consumable.ConsumeEffect;
import io.papermc.paper.datacomponent.item.consumable.ItemUseAnimation;
import org.bukkit.entity.EntityType;
import org.bukkit.entity.Player;
import io.papermc.paper.registry.RegistryAccess;
import io.papermc.paper.registry.RegistryKey;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerJoinEvent;
import org.bukkit.event.player.PlayerMoveEvent;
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
    private static final int BATCH_SIZE = 8;
    private static final Set<String> MODERATION_ACTIONS = Set.of("kick", "ban");
    private static final Set<String> GAME_ACTIONS = Set.of(
            "gamemode", "teleport-player", "teleport-coordinate", "teleport-warp", "teleport-home",
            "heal", "kill", "freeze", "attribute", "attribute-reset-all", "jail", "unjail", "burn", "op", "give-item", "effects", "clear-effects");
    private record Snapshot(UUID revision, ItemStack[] items) {}

    private final Map<UUID, Snapshot> inventories = new HashMap<>();
    private final Set<UUID> frozenPlayers = new HashSet<>();
    private BridgeHttp bridge;
    private final MapTerrain mapTerrain = new MapTerrain();
    private final MapRegionIndex mapRegionIndex = new MapRegionIndex();
    private PlayerDirectory directory;
    private OpenInvAccess openInv;
    private AuthMeAccess authMe;
    private PlayerMetadata metadata;
    private EssentialsAccess essentials;
    private WorldEntities entities;
    private MobControls mobs;
    private WorldGuardControls worldGuard;
    private WorldEditControls worldEdit;
    private PluginControls pluginControls;
    private PluginConfigFiles pluginConfigFiles;
    private ServerProfile profile;
    private LoginTeleport loginTeleport;
    private PlayerStatusAccess playerStatus;
    private DimensionAccess dimensions;
    private PvpJailRules pvpRules;
    private LuckPermsAccess luckPerms;
    private boolean luckPermsAdmin;
    private boolean inventoryRead;
    private boolean inventoryWrite;
    private boolean moderation;
    private boolean playerManagement;
    private ManagedItems managedItems;
    private boolean serverSettings;
    private UpdateCheck updates;

    @Override
    public void onEnable() {
        saveDefaultConfig();
        updates = new UpdateCheck(this, "lvlahti/Minecraft_server_finder", "bridge-");
        if (getConfig().getBoolean("check-updates", true)) updates.check(null);
        int port = getConfig().getInt("port", 8765);
        if (port < 1 || port > 65535) {
            getLogger().warning("Bridge is off. Check port in config.yml.");
            return;
        }
        inventoryWrite = getConfig().getBoolean("inventory-write", true);
        inventoryRead = inventoryWrite || getConfig().getBoolean("inventory-read", true);
        moderation = getConfig().getBoolean("moderation", true);
        playerManagement = getConfig().getBoolean("player-management", true);
        serverSettings = getConfig().getBoolean("server-settings", true);
        try {
            BridgePassword password = loadPassword();
            if (password == null) {
                getLogger().info("Bridge is off. Set operator-password in config.yml and restart the server.");
                return;
            }
            var base = getDataFolder().toPath();
            directory = new PlayerDirectory(getServer(), base.resolve("offline-archives.json"));
            var plugins = getServer().getPluginManager();
            if (serverSettings) {
                if (getConfig().getBoolean("worldguard-admin", true) && plugins.isPluginEnabled("WorldGuard")) {
                    enableWorldGuard(plugins.getPlugin("WorldGuard"));
                }
                if (getConfig().getBoolean("worldedit-admin", true) && plugins.isPluginEnabled("WorldEdit")) {
                    enableWorldEdit(plugins.getPlugin("WorldEdit"));
                }
            }
            openInv = inventoryRead ? OpenInvAccess.detect(plugins.getPlugin("OpenInv")) : null;
            var authMePlugin = plugins.getPlugin("AuthMe");
            boolean authMeAdmin = getConfig().getBoolean("authme-admin", true);
            var authMeReader = AuthMeAccess.detect(authMePlugin);
            authMe = authMeAdmin ? authMeReader : null;
            var luckPermsPlugin = plugins.getPlugin("LuckPerms");
            if (luckPermsPlugin != null && luckPermsPlugin.isEnabled()) {
                try {
                    luckPerms = LuckPermsAccess.detect(luckPermsPlugin);
                } catch (LinkageError incompatible) {
                    getLogger().warning("LuckPerms API is unavailable. LuckPerms controls are disabled.");
                }
            }
            luckPermsAdmin = getConfig().getBoolean("luckperms-admin", true) && luckPerms != null;
            if (serverSettings) {
                pluginConfigFiles = new PluginConfigFiles(getServer(), authMe != null, luckPermsAdmin);
            }
            metadata = new PlayerMetadata(this, directory, authMeReader, luckPerms);
            essentials = EssentialsAccess.detect(plugins.getPlugin("Essentials"), plugins.getPlugin("EssentialsSpawn"));
            playerStatus = new PlayerStatusAccess(plugins.getPlugin("lvl_PlayerStatus"),
                    getConfig().getBoolean("player-status-audit", true));
            pluginControls = new PluginControls(getServer(), directory, authMe, essentials, serverSettings,
                    moderation ? this::moderate : null);
            if (serverSettings && essentials != null && essentials.ruleJailsAvailable()) {
                try {
                    pvpRules = new PvpJailRules(this, essentials, base.resolve("pvp-jail-rules.json"));
                } catch (IOException | RuntimeException error) {
                    getLogger().warning("PvP jail rules could not read pvp-jail-rules.json.");
                }
            }
            if (serverSettings) {
                profile = new ServerProfile(getServer(), base);
                plugins.registerEvents(profile, this);
                try {
                    loginTeleport = new LoginTeleport(this, authMePlugin, authMeReader, essentials,
                            base.resolve("login-teleport.json"));
                    loginTeleport.registerAuthentication();
                } catch (IOException | RuntimeException error) {
                    getLogger().warning("Post-login teleport could not read login-teleport.json.");
                }
                try {
                    dimensions = new DimensionAccess(getServer(), luckPerms, base.resolve("dimension-access.json"));
                    plugins.registerEvents(dimensions, this);
                } catch (IOException | RuntimeException error) {
                    getLogger().warning("Dimension controls could not read dimension-access.json.");
                }
            }
            if (serverSettings) {
                try {
                    entities = new WorldEntities(this, base.resolve("saved-entities.json"));
                    plugins.registerEvents(entities, this);
                    getServer().getScheduler().runTask(this, entities::archivePreviouslyLoadedMobs);
                    mobs = new MobControls(this, entities, base.resolve("mob-attributes.json"));
                    plugins.registerEvents(mobs, this);
                    mobs.applyLoaded();
                } catch (IOException invalid) {
                    getLogger().warning("Could not read saved Bridge entity or mob settings.");
                }
            }
            bridge = new BridgeHttp(port, password, new BridgeHttp.Operations(
                    () -> onServer(this::roster), inventoryRead ? uuid -> onServer(() -> inventory(uuid)) : null,
                    moderation ? () -> onServer(this::bans) : null,
                    moderation ? action -> onServer(() -> moderate(action)) : null,
                    inventoryWrite ? (id, action) -> onServer(() -> move(id, action)) : null,
                    playerManagement ? action -> onServer(() -> playerAction(action)) : null,
                    playerManagement ? uuid -> onServer(() -> attributes(uuid)) : null,
                    serverSettings ? () -> onServer(() -> ServerControls.read(getServer())) : null,
                    serverSettings ? action -> onServer(() -> applySettings(action)) : null,
                    query -> onServer(() -> directory.page(query, this::offlineMetadata)),
                    openInv != null ? uuid -> onServer(() -> offlineInventory(uuid)) : null,
                    inventoryWrite ? (id, action) -> onServer(() -> trash(id, action)) : null,
                    moderation || playerManagement ? action -> onServer(() -> batch(action)) : null,
                    authMe != null ? action -> onServer(() -> authMe.execute(getServer(), directory, action)) : null,
                    playerManagement ? action -> onServer(() -> archive(action)) : null,
                    essentials != null ? action -> onServer(() -> essentialsAction(action)) : null,
                    entities != null ? action -> onServer(() -> entities.execute(action)) : null,
                    action -> {
                        String name = BridgeHttp.text(action, "action", 24);
                        if (name.equals("server-health")) {
                            if (!serverSettings) throw new BridgeHttp.Failure(403);
                            var result = onServer(() -> ServerHealth.sample(getServer()));
                            Set<String> names = onServer(() -> {
                                var installed = new HashSet<String>();
                                for (var item : plugins.getPlugins()) installed.add(item.getName());
                                return installed;
                            });
                            ServerHealth.addStorage(result, getServer().getWorldContainer().toPath(),
                                    java.nio.file.Path.of("logs", "latest.log"), names);
                            return result;
                        }
                        if (name.equals("map-point") || name.equals("map-teleport")) return mapAction(action, name);
                        if (name.equals("map-image")) {
                            if (!serverSettings) throw new BridgeHttp.Failure(403);
                            var view = MapTerrain.View.read(action);
                            var world = onServer(() -> BridgeLocations.world(getServer(), action));
                            var directory = onServer(world::getWorldPath);
                            int[] candidates = mapRegionIndex.candidates(directory, view);
                            var state = onServer(() -> mapTerrain.capture(world));
                            var frame = mapTerrain.frame(state, view, candidates);
                            var wanted = mapTerrain.order(state, view, frame.missing());
                            boolean compact = action.has("viewer");
                            String viewer = compact ? BridgeHttp.text(action, "viewer", 36) : "legacy";
                            String known = action.has("known") ? BridgeHttp.text(action, "known", 12) : "";
                            onServer(() -> {
                                mapTerrain.offer(viewer, world, wanted);
                                return null;
                            });
                            try {
                                return MapTerrain.reply(frame, known, compact);
                            } catch (IOException failed) {
                                throw new IllegalStateException(failed);
                            }
                        }
                        return onServer(() -> {
                            if (name.startsWith("wg-")) {
                                if (worldGuard == null) throw new BridgeHttp.Failure(403);
                                return worldGuard.execute(action);
                            }
                            if (name.startsWith("we-")) {
                                if (worldEdit == null) throw new BridgeHttp.Failure(403);
                                return worldEdit.execute(action);
                            }
                            if (name.startsWith("mob-")) {
                                if (mobs == null) throw new BridgeHttp.Failure(403);
                                return mobs.execute(action);
                            }
                            if (name.startsWith("map-")) {
                                if (!serverSettings) throw new BridgeHttp.Failure(403);
                                var result = ServerMap.read(getServer(), essentials, action);
                                if (name.equals("map-worlds")) {
                                    result.addProperty("mapActions", playerManagement);
                                    result.addProperty("essentials", essentials != null && essentials.enabled());
                                }
                                return result;
                            }
                            if (name.equals("profile-read") || name.equals("profile-save")) {
                                if (profile == null) throw new BridgeHttp.Failure(403);
                                return profile.execute(action);
                            }
                            if (name.equals("login-teleport-read") || name.equals("login-teleport-write")) {
                                if (loginTeleport == null) throw new BridgeHttp.Failure(403);
                                return loginTeleport.execute(action);
                            }
                            if (name.equals("dimension-read") || name.equals("dimension-write")) {
                                if (dimensions == null) throw new BridgeHttp.Failure(403);
                                return dimensions.execute(action);
                            }
                            if (name.equals("pvp-rules-read") || name.equals("pvp-rules-write")) {
                                if (pvpRules == null) throw new BridgeHttp.Failure(403);
                                return pvpRules.execute(action);
                            }
                            if (Set.of("config-files", "config-read", "config-set").contains(name)) {
                                if (pluginConfigFiles == null) throw new BridgeHttp.Failure(403);
                                return pluginConfigFiles.execute(name, action);
                            }
                            return pluginControls.execute(action);
                        });
                    },
                    inventoryWrite ? (id, action) -> onServer(() -> clearInventory(id, action)) : null,
                    luckPermsAdmin ? this::luckPermsAction : null,
                    this::playerStatusAction));
            plugins.registerEvents(this, this);
            managedItems = new ManagedItems(this);
            plugins.registerEvents(managedItems, this);
            getServer().getScheduler().runTaskTimer(this, managedItems::tick, 20, 20);
            if (pvpRules != null) plugins.registerEvents(pvpRules, this);
            if (serverSettings) {
                mapTerrain.enable(this, base.resolve("map-cache"));
                getServer().getScheduler().runTaskTimer(this, mapTerrain::pump, 2, 2);
                getServer().getScheduler().runTaskTimer(this, mapTerrain::recordVisits, 20, 20);
            }
            getLogger().info("Listening on 127.0.0.1:" + bridge.port());
            if (authMeAdmin && authMePlugin != null && authMe == null) {
                getLogger().warning("AuthMe administration is unavailable. Check that AuthMeReloaded is enabled and supports the v3 API.");
            }
        } catch (IOException | IllegalArgumentException error) {
            getLogger().warning("Bridge could not start. Check operator-password, config.yml permissions, and port " + port + ".");
        }
    }

    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        if (args.length == 0 || (args.length == 1 && args[0].equalsIgnoreCase("help"))) {
            sender.sendMessage("Minecraft Finder Bridge " + getDescription().getVersion());
            sender.sendMessage("/" + label + " help — Show this help.");
            if (sender.hasPermission("finderbridge.update")) {
                sender.sendMessage("/" + label + " check-update — Check GitHub for a new Bridge version.");
            }
            return true;
        }
        if (args.length == 1 && (args[0].equalsIgnoreCase("check-update") || args[0].equalsIgnoreCase("update"))) {
            if (sender.hasPermission("finderbridge.update")) updates.check(sender);
            else sender.sendMessage("You do not have permission to check for updates.");
            return true;
        }
        return false;
    }

    private BridgePassword loadPassword() throws IOException {
        var config = getConfig();
        String newPassword = config.getString("operator-password", "").strip();
        if (newPassword.isEmpty()) {
            String previous = config.getString("operator-password-verifier", "");
            return previous.isEmpty() ? null : BridgePassword.restore(previous);
        }
        BridgePassword password = BridgePassword.create(newPassword);
        config.set("operator-password", "");
        config.set("operator-password-verifier", password.stored());
        config.set("key-sha256", null);
        var directory = getDataFolder().toPath();
        var target = directory.resolve("config.yml");
        var temporary = Files.createTempFile(directory, "config-", ".tmp");
        try {
            config.save(temporary.toFile());
            try {
                Files.move(temporary, target, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
            } catch (AtomicMoveNotSupportedException unsupported) {
                Files.move(temporary, target, StandardCopyOption.REPLACE_EXISTING);
            }
        } finally {
            Files.deleteIfExists(temporary);
        }
        return password;
    }

    @Override
    public void onDisable() {
        mapTerrain.close();
        if (bridge != null) {
            bridge.close();
        }
        inventories.clear();
        frozenPlayers.clear();
    }

    @EventHandler
    public void onJoin(PlayerJoinEvent event) {
        directory.joined(event.getPlayer());
        metadata.invalidate();
        if (loginTeleport != null) loginTeleport.queue(event.getPlayer());
    }

    @EventHandler
    public void onQuit(PlayerQuitEvent event) {
        directory.remember(event.getPlayer());
        inventories.remove(event.getPlayer().getUniqueId());
        frozenPlayers.remove(event.getPlayer().getUniqueId());
        if (loginTeleport != null) loginTeleport.quit(event.getPlayer());
    }

    @EventHandler(ignoreCancelled = true)
    public void onMove(PlayerMoveEvent event) {
        if (!frozenPlayers.contains(event.getPlayer().getUniqueId()) || event.getTo() == null) {
            return;
        }
        var from = event.getFrom();
        var to = event.getTo();
        if (from.getX() != to.getX() || from.getY() != to.getY() || from.getZ() != to.getZ()) {
            Location held = from.clone();
            held.setYaw(to.getYaw());
            held.setPitch(to.getPitch());
            event.setTo(held);
        }
    }

    private JsonObject mapAction(JsonObject request, String action) {
        boolean teleport = action.equals("map-teleport");
        if (!serverSettings || teleport && !playerManagement) throw new BridgeHttp.Failure(403);
        var ids = teleport ? MapActions.players(request) : Set.<UUID>of();
        int x = (int) Math.floor(BridgeLocations.coordinate(request, "x")) >> 4;
        int z = (int) Math.floor(BridgeLocations.coordinate(request, "z")) >> 4;
        var world = onServer(() -> BridgeLocations.world(getServer(), request));
        var pending = onServer(() -> world.getChunkAtAsync(x, z, false, false));
        try {
            if (pending.get(2500, TimeUnit.MILLISECONDS) == null) {
                throw new BridgeHttp.Failure(409, "map-chunk-unavailable");
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
            throw new BridgeHttp.Failure(503, "map-chunk-unavailable");
        } catch (ExecutionException | TimeoutException unavailable) {
            throw new BridgeHttp.Failure(503, "map-chunk-unavailable");
        }
        return onServer(() -> {
            if (getServer().getWorld(world.getUID()) != world) throw new BridgeHttp.Failure(404, "world-unavailable");
            Location point = MapActions.destination(world, request);
            if (teleport) return MapActions.teleport(getServer(), point, ids);
            var result = BridgeLocations.describe(point);
            result.addProperty("protocol", 1);
            return result;
        });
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

    private JsonObject playerStatusAction(JsonObject action) {
        String kind = BridgeHttp.text(action, "action", 16);
        if (kind.equals("live")) return onServer(() -> playerStatus.live(getServer(), directory, action));
        if (kind.equals("directory") || kind.equals("compare")) {
            if (!playerStatus.supported()) throw new BridgeHttp.Failure(404);
            var page = onServer(() -> directory.statusPage(action));
            if (kind.equals("directory")) return page;
            var query = new JsonObject();
            query.addProperty("action", "compare");
            query.addProperty("period", BridgeHttp.text(action, "period", 8));
            var metrics = action.get("metrics");
            if (metrics == null || !metrics.isJsonArray()) throw new BridgeHttp.Failure(400);
            query.add("metrics", metrics);
            var ids = new JsonArray();
            for (var player : page.getAsJsonArray("players")) ids.add(player.getAsJsonObject().get("uuid"));
            query.add("players", ids);
            var comparison = playerStatus.fetch(query);
            page.add("values", comparison.get("values"));
            page.add("disabledMetrics", comparison.get("disabledMetrics"));
            page.add("externalProviderMetrics", comparison.get("externalProviderMetrics"));
            return page;
        }
        var result = playerStatus.fetch(action);
        if (kind.equals("audit") && result.has("events") && !result.getAsJsonArray("events").isEmpty()) {
            var worldKeys = onServer(() -> {
                var keys = new HashMap<String, String>();
                for (var world : getServer().getWorlds()) keys.put(world.getUID().toString(), world.getKey().toString());
                return keys;
            });
            for (var row : result.getAsJsonArray("events")) {
                var event = row.getAsJsonObject();
                String dimension = worldKeys.get(event.get("world").getAsString());
                if (dimension != null) event.addProperty("dimension", dimension);
            }
        }
        return result;
    }

    private void enableWorldGuard(org.bukkit.plugin.Plugin plugin) {
        try {
            if (plugin instanceof com.sk89q.worldguard.bukkit.WorldGuardPlugin installed) {
                worldGuard = new WorldGuardControls(installed);
            }
        } catch (RuntimeException | LinkageError invalid) {
            getLogger().warning("WorldGuard panel unavailable: " + invalid.getClass().getSimpleName());
        }
    }

    private void enableWorldEdit(org.bukkit.plugin.Plugin plugin) {
        try {
            if (plugin instanceof com.sk89q.worldedit.bukkit.WorldEditPlugin installed) {
                worldEdit = new WorldEditControls(installed, this);
            }
        } catch (IOException | RuntimeException | LinkageError invalid) {
            getLogger().warning("WorldEdit panel unavailable: " + invalid.getClass().getSimpleName());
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
        result.addProperty("managedItems", playerManagement);
        result.addProperty("itemCustomization", playerManagement);
        result.addProperty("serverSettings", serverSettings);
        result.addProperty("offlinePlayers", true);
        result.addProperty("offlineInventory", openInv != null && openInv.enabled());
        result.addProperty("inventoryTrash", inventoryWrite);
        result.addProperty("inventoryClear", inventoryWrite);
        result.addProperty("luckPermsAdmin", luckPermsAdmin && luckPerms.enabled());
        result.addProperty("bulkActions", moderation || playerManagement);
        result.addProperty("authMeAdmin", authMe != null && authMe.enabled());
        result.addProperty("offlineArchive", playerManagement);
        result.addProperty("extendedActions", true);
        result.addProperty("essentials", essentials != null && essentials.enabled());
        result.addProperty("jailAdmin", playerManagement && essentials != null && essentials.jailAdmin());
        result.addProperty("entityControls", entities != null);
        result.addProperty("pluginControls", pluginControls.available());
        if (pluginConfigFiles != null) result.add("configPlugins", pluginConfigFiles.available());
        result.addProperty("timeLimitAdmin", pluginControls.timeLimitAvailable());
        result.addProperty("serverProfile", profile != null);
        result.addProperty("worldGuard", worldGuard != null && worldGuard.enabled());
        result.addProperty("worldEdit", worldEdit != null && worldEdit.enabled());
        result.addProperty("playerStatus", true);
        if (playerManagement || serverSettings) {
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
        for (String name : new String[]{"OpenInv", "AuthMe", "LuckPerms", "Essentials", "EssentialsSpawn", "WorldGuard", "WorldEdit", "SkinsRestorer", "lvl_CustomItems"}) {
            Plugin plugin = getServer().getPluginManager().getPlugin(name);
            if (plugin != null && plugin.isEnabled()) {
                plugins.addProperty(name, plugin.getDescription().getVersion());
            }
        }
        result.add("plugins", plugins);

        JsonArray players = new JsonArray();
        ProfileBanList profileBans = moderation ? getServer().getBanList(BanList.Type.PROFILE) : null;
        for (Player player : getServer().getOnlinePlayers()) {
            JsonObject row = new JsonObject();
            row.addProperty("name", player.getName());
            row.addProperty("uuid", player.getUniqueId().toString());
            row.addProperty("ping", player.getPing());
            row.addProperty("mode", player.getGameMode().name());
            row.addProperty("frozen", frozenPlayers.contains(player.getUniqueId()));
            row.addProperty("op", player.isOp());
            row.addProperty("jailed", essentials != null && essentials.enabled() && essentials.jailed(player.getUniqueId()));
            metadata.add(row, player);
            var profile = player.getPlayerProfile();
            if (profileBans != null) row.addProperty("banned", profileBans.isBanned(profile));
            String texture = textureId(profile.getTextures().getSkin());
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
        ItemStack[] contents = contents(player.getInventory(), inventoryWrite);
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

    private static ItemStack[] contents(PlayerInventory inventory, boolean clone) {
        ItemStack[] contents = new ItemStack[SLOT_COUNT];
        for (int i = 0; i < contents.length; i++) {
            ItemStack item = inventory.getItem(i);
            if (item != null && !item.getType().isAir() && item.getAmount() > 0) {
                contents[i] = clone ? item.clone() : item;
            }
        }
        return contents;
    }

    private JsonObject offlineInventory(UUID id) {
        var profile = directory.find(id);
        if (profile == null) {
            return null;
        }
        if (profile.isOnline()) {
            throw new BridgeHttp.Failure(409);
        }
        Player loaded = openInv.load(profile);
        if (loaded == null || !id.equals(loaded.getUniqueId())) {
            return null;
        }
        return encodeInventory(id, new Snapshot(null, contents(loaded.getInventory(), false)));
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

    private JsonObject trash(UUID id, JsonObject action) {
        int from = slot(action, "from");
        UUID revision = BridgeHttp.uuid(text(action, "revision", 36), 400);
        Player player = getServer().getPlayer(id);
        if (player == null || !player.isOnline()) {
            return null;
        }
        Snapshot current = snapshot(player);
        if (!revision.equals(current.revision()) || current.items()[from] == null) {
            throw new BridgeHttp.Failure(409);
        }
        player.getInventory().setItem(from, null);
        player.updateInventory();
        getLogger().info("Deleted inventory stack in slot " + from + " for " + id + " via Finder Bridge.");
        return encodeInventory(id, snapshot(player));
    }

    private JsonObject clearInventory(UUID id, JsonObject action) {
        UUID revision = BridgeHttp.uuid(text(action, "revision", 36), 400);
        Player player = getServer().getPlayer(id);
        if (player == null || !player.isOnline()) {
            return null;
        }
        Snapshot current = snapshot(player);
        if (!revision.equals(current.revision())) {
            throw new BridgeHttp.Failure(409);
        }
        PlayerInventory inventory = player.getInventory();
        try {
            inventory.setContents(new ItemStack[SLOT_COUNT]);
        } catch (RuntimeException error) {
            try {
                inventory.setContents(current.items());
            } catch (RuntimeException restoreFailed) {
                getLogger().warning("Could not restore a failed inventory clear for " + id);
            }
            throw new BridgeHttp.Failure(503, "inventory-clear");
        }
        player.updateInventory();
        getLogger().info("Cleared inventory for " + id + " via Finder Bridge.");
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
        String reason = moderationReason(request);
        switch (action) {
            case "kick" -> {
                Player player = getServer().getPlayer(id);
                if (player == null || !player.isOnline()) {
                    return null;
                }
                player.kickPlayer(reason);
            }
            case "ban" -> {
                var profile = directory.find(id);
                if (profile == null) {
                    return null;
                }
                Instant expires = request.has("minutes") ? Instant.now().plusSeconds(60L *
                        BridgeHttp.integer(request, "minutes", 1, Integer.MAX_VALUE)) : null;
                var ban = profile instanceof Player player && player.isOnline()
                        ? player.ban(reason, expires, BAN_SOURCE, true)
                        : profile.ban(reason, expires, BAN_SOURCE);
                if (ban == null) {
                    throw new BridgeHttp.Failure(409);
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
        String action = text(request, "action", 24);
        if (action.equals("studio-catalog")) {
            JsonObject result = new JsonObject();
            result.addProperty("protocol", 1);
            JsonObject enchants = new JsonObject();
            var material = Material.matchMaterial(text(request, "item", 120));
            if (material == null || !material.isItem() || material.isAir()) throw new BridgeHttp.Failure(422);
            var sample = new ItemStack(material);
            for (var enchant : Registry.ENCHANTMENT) {
                var entry = new JsonObject();
                entry.addProperty("max", enchant.getMaxLevel());
                entry.addProperty("compatible", enchant.canEnchantItem(sample));
                var conflicts = new JsonArray();
                for (var other : Registry.ENCHANTMENT) {
                    if (enchant != other && enchant.conflictsWith(other)) conflicts.add(other.getKey().toString());
                }
                entry.add("conflicts", conflicts);
                enchants.add(enchant.getKey().toString(), entry);
            }
            result.add("enchants", enchants);
            var attributes = new JsonArray();
            for (var attribute : Registry.ATTRIBUTE) attributes.add(attribute.getKey().getKey());
            result.add("attributes", attributes);
            return result;
        }
        if (action.equals("effect-catalog")) {
            JsonObject result = new JsonObject();
            result.addProperty("protocol", 1);
            JsonArray keys = new JsonArray();
            for (var effect : Registry.EFFECT) {
                keys.add(effect.getKey().toString());
            }
            result.add("effects", keys);
            return result;
        }
        UUID id = BridgeHttp.uuid(text(request, "uuid", 36), 400);
        Player player = getServer().getPlayer(id);
        if (player == null || !player.isOnline()) {
            return null;
        }
        if (action.equals("studio-read")) {
            var base = studioSlot(player, request);
            JsonObject result = new JsonObject();
            result.addProperty("protocol", 1);
            result.addProperty("uuid", id.toString());
            try {
                Plugin plugin = studioPlugin();
                String raw = (String)plugin.getClass().getMethod("inspect", ItemStack.class).invoke(plugin, base);
                result.add("studio", com.google.gson.JsonParser.parseString(raw));
                return result;
            } catch (ReflectiveOperationException invalid) {
                throw new BridgeHttp.Failure(422);
            }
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
                Location destination = new Location(world, BridgeLocations.coordinate(request, "x"),
                        BridgeLocations.coordinate(request, "y"), BridgeLocations.coordinate(request, "z"),
                        position.getYaw(), position.getPitch());
                if (!player.teleport(destination)) {
                    throw new BridgeHttp.Failure(409);
                }
            }
            case "teleport-warp", "teleport-home" -> {
                requireEssentials();
                Location destination = action.equals("teleport-warp") ? essentials.warp(text(request, "warp", 80))
                        : essentials.home(id, request.has("home") ? text(request, "home", 80) : "");
                if (!player.teleport(destination)) {
                    throw new BridgeHttp.Failure(409);
                }
            }
            case "jail" -> {
                requireEssentials();
                essentials.jail(getServer(), player, text(request, "jail", 80),
                        BridgeHttp.integer(request, "minutes", 1, Integer.MAX_VALUE));
            }
            case "unjail" -> {
                requireEssentials();
                essentials.unjail(getServer(), player);
            }
            case "burn" -> player.setFireTicks(20 * BridgeHttp.integer(request, "seconds", 1, Integer.MAX_VALUE / 20));
            case "heal" -> {
                if (player.isDead()) {
                    throw new BridgeHttp.Failure(409);
                }
                player.setHealth(player.getMaxHealth());
                player.setFoodLevel(20);
                player.setSaturation(20);
            }
            case "kill" -> player.setHealth(0);
            case "freeze" -> {
                if (flag(request, "value")) {
                    frozenPlayers.add(id);
                    player.setVelocity(new org.bukkit.util.Vector());
                } else {
                    frozenPlayers.remove(id);
                }
            }
            case "attribute" -> {
                NamespacedKey key = NamespacedKey.fromString(text(request, "attribute", 160));
                var attribute = key == null ? null : Registry.ATTRIBUTE.get(key);
                var instance = attribute == null ? null : player.getAttribute(attribute);
                if (instance == null) {
                    throw new BridgeHttp.Failure(404);
                }
                try {
                    double value = request.has("reset") && flag(request, "reset")
                            ? defaultAttributeValue(attribute, instance) : number(request, "value");
                    applyAttributeValue(player, attribute, instance, value);
                } catch (IllegalArgumentException invalid) {
                    throw new BridgeHttp.Failure(422);
                }
            }
            case "attribute-reset-all" -> resetAllAttributes(player);
            case "op" -> player.setOp(flag(request, "value"));
            case "give-item" -> giveItem(player, request);
            case "effects" -> {
                for (var effect : readEffects(request)) {
                    player.addPotionEffect(effect);
                }
            }
            case "clear-effects" -> {
                for (var effect : player.getActivePotionEffects()) {
                    player.removePotionEffect(effect.getType());
                }
            }
            default -> throw new BridgeHttp.Failure(400);
        }
        getLogger().info("Finder Bridge " + action + " for " + id);
        return acknowledgement(id);
    }

    private Plugin studioPlugin() {
        Plugin plugin = getServer().getPluginManager().getPlugin("lvl_CustomItems");
        if (plugin == null || !plugin.isEnabled()) throw new BridgeHttp.Failure(422);
        return plugin;
    }

    private ItemStack studioSlot(Player player, JsonObject request) {
        if (!inventoryWrite || !inventoryRead) throw new BridgeHttp.Failure(403);
        int index = slot(request, "editSlot");
        var current = snapshot(player);
        if (!current.revision().equals(BridgeHttp.uuid(text(request, "revision", 36), 400))
                || current.items()[index] == null) throw new BridgeHttp.Failure(409);
        return current.items()[index].clone();
    }

    private void giveStudio(Player player, JsonObject request) {
        Plugin plugin = studioPlugin();
        boolean editing = request.has("editSlot");
        var input = new ArrayList<JsonObject>();
        if (request.has("kit")) {
            if (editing || !request.get("kit").isJsonArray()) throw new BridgeHttp.Failure(400);
            for (var part : request.getAsJsonArray("kit")) {
                if (!part.isJsonObject() || input.size() >= 27 || part.getAsJsonObject().has("editSlot"))
                    throw new BridgeHttp.Failure(400);
                input.add(part.getAsJsonObject());
            }
        } else input.add(request);
        if (input.isEmpty()) throw new BridgeHttp.Failure(400);
        var output = new ArrayList<ItemStack>();
        try {
            var create = plugin.getClass().getMethod("create", Player.class, ItemStack.class, String.class);
            for (var part : input) {
                var type = Material.matchMaterial(text(part,"item",120));
                if (type == null || !type.isItem() || type.isAir()) throw new BridgeHttp.Failure(422);
                int count = BridgeHttp.integer(part,"amount",1,2304);
                var base = editing ? studioSlot(player,request) : new ItemStack(type);
                if (editing && (base.getType()!=type || base.getAmount()!=count)) throw new BridgeHttp.Failure(409);
                var made = (ItemStack)create.invoke(plugin,player,base,part.toString());
                int max = made.getMaxStackSize();
                if (max < 1 || editing && count>max || output.size()+(count+max-1)/max>36)
                    throw new BridgeHttp.Failure(422);
                while (count>0) {
                    var stack = made.clone();
                    stack.setAmount(Math.min(max,count));
                    output.add(stack);
                    count-=stack.getAmount();
                }
            }
        } catch (ReflectiveOperationException invalid) {
            throw new BridgeHttp.Failure(422);
        }
        var inv = player.getInventory();
        if (editing) {
            int index = slot(request,"editSlot");
            if (!fits(index, output.getFirst())) throw new BridgeHttp.Failure(422);
            inv.setItem(index,output.getFirst());
            return;
        }
        // Stage the whole kit before changing any inventory slots.
        var storage = inv.getStorageContents();
        int next = 0;
        for (var stack : output) {
            while (next < storage.length && storage[next]!=null && !storage[next].getType().isAir()) next++;
            if (next == storage.length) throw new BridgeHttp.Failure(409);
            storage[next++] = stack;
        }
        inv.setStorageContents(storage);
    }

    private void giveItem(Player player, JsonObject request) {
        if (request.has("studio") || request.has("kit")) {
            giveStudio(player, request);
            return;
        }
        NamespacedKey key = NamespacedKey.fromString(text(request, "item", 120));
        Material material = key == null ? null : Registry.MATERIAL.get(key);
        if (material == null || !material.isItem() || material.isAir()) {
            throw new BridgeHttp.Failure(422);
        }
        int amount = BridgeHttp.integer(request, "amount", 1, 2304);
        String customName = request.has("customName") ? text(request, "customName", 100) : null;
        int hitLimit = request.has("hitLimit") ? BridgeHttp.integer(request, "hitLimit", 1, 1_000_000) : 0;
        var effects = request.has("effects") ? readEffects(request) : List.<PotionEffect>of();
        String trigger = request.has("effectTrigger") ? text(request, "effectTrigger", 12) : "consume";
        String ttl = request.has("ttlMode") ? text(request, "ttlMode", 12) : "unlimited";
        if (!Set.of("consume", "hit", "held").contains(trigger)
                || !Set.of("unlimited", "wall", "held").contains(ttl)) {
            throw new BridgeHttp.Failure(400);
        }
        int minutes = ttl.equals("unlimited") ? 0 : BridgeHttp.integer(request, "ttlMinutes", 1, 525600);
        Map<Enchantment, Integer> enchants = new HashMap<>();
        if (request.has("enchantments") && !request.get("enchantments").isJsonNull()) {
            var rawEnchants = request.get("enchantments");
            if (!rawEnchants.isJsonObject() || rawEnchants.getAsJsonObject().size() > 32) {
                throw new BridgeHttp.Failure(400);
            }
            var enchantRegistry = RegistryAccess.registryAccess().getRegistry(RegistryKey.ENCHANTMENT);
            for (var entry : rawEnchants.getAsJsonObject().entrySet()) {
                NamespacedKey enchKey = NamespacedKey.fromString(entry.getKey());
                Enchantment enchantment = enchKey == null ? null : enchantRegistry.get(enchKey);
                if (enchantment == null) {
                    throw new BridgeHttp.Failure(422);
                }
                if (!entry.getValue().isJsonPrimitive() || !entry.getValue().getAsJsonPrimitive().isNumber()) {
                    throw new BridgeHttp.Failure(400);
                }
                double rawLevel = entry.getValue().getAsDouble();
                if (!Double.isFinite(rawLevel) || rawLevel < 1 || rawLevel > 32767 || rawLevel != (int) rawLevel) {
                    throw new BridgeHttp.Failure(400);
                }
                enchants.put(enchantment, (int) rawLevel);
            }
        }
        int maxStack = hitLimit > 0 ? 1 : Math.max(1, material.getMaxStackSize());
        int remaining = amount;
        while (remaining > 0) {
            int stackSize = Math.min(remaining, maxStack);
            ItemStack stack = new ItemStack(material, stackSize);
            if (customName != null) {
                stack.editMeta(meta -> meta.customName(net.kyori.adventure.text.Component.text(customName)
                        .decoration(net.kyori.adventure.text.format.TextDecoration.ITALIC, false)));
            }
            for (var entry : enchants.entrySet()) {
                stack.addUnsafeEnchantment(entry.getKey(), entry.getValue());
            }
            if (!effects.isEmpty() && trigger.equals("consume")) {
                if (stack.getItemMeta() instanceof PotionMeta potion) {
                    effects.forEach(effect -> potion.addCustomEffect(effect, true));
                    stack.setItemMeta(potion);
                } else {
                    var existing = stack.getData(DataComponentTypes.CONSUMABLE);
                    var consumable = existing == null
                            ? Consumable.consumable().consumeSeconds(1.6f).animation(ItemUseAnimation.EAT)
                            : existing.toBuilder();
                    stack.setData(DataComponentTypes.CONSUMABLE,
                            consumable.addEffect(ConsumeEffect.applyStatusEffects(effects, 1f)).build());
                }
            }
            if (hitLimit > 0 || minutes > 0 || !effects.isEmpty() && !trigger.equals("consume")) {
                managedItems.configure(stack, trigger, request.getAsJsonObject("effects"), ttl, minutes, hitLimit);
            }
            Map<Integer, ItemStack> overflow = player.getInventory().addItem(stack);
            for (ItemStack leftover : overflow.values()) {
                player.getWorld().dropItemNaturally(player.getLocation(), leftover);
            }
            remaining -= stackSize;
        }
    }

    private static List<PotionEffect> readEffects(JsonObject request) {
        var raw = request.get("effects");
        if (raw == null || !raw.isJsonObject() || raw.getAsJsonObject().isEmpty()
                || raw.getAsJsonObject().size() > 32) {
            throw new BridgeHttp.Failure(400);
        }
        List<PotionEffect> effects = new ArrayList<>();
        for (var entry : raw.getAsJsonObject().entrySet()) {
            NamespacedKey key = NamespacedKey.fromString(entry.getKey());
            var type = key == null ? null : Registry.EFFECT.get(key);
            if (type == null || !entry.getValue().isJsonObject()) {
                throw new BridgeHttp.Failure(422);
            }
            JsonObject spec = entry.getValue().getAsJsonObject();
            int seconds = BridgeHttp.integer(spec, "seconds", 1, Integer.MAX_VALUE / 20);
            int level = BridgeHttp.integer(spec, "level", 1, 256);
            effects.add(new PotionEffect(type, seconds * 20, level - 1));
        }
        return effects;
    }

    private JsonObject batch(JsonObject request) {
        if (request.has("editSlot")) throw new BridgeHttp.Failure(400);
        String action = text(request, "action", 24);
        boolean isModeration = MODERATION_ACTIONS.contains(action);
        if (!isModeration && !GAME_ACTIONS.contains(action)) {
            throw new BridgeHttp.Failure(400);
        }
        if (isModeration ? !moderation : !playerManagement) {
            throw new BridgeHttp.Failure(403);
        }
        var targets = request.get("players");
        if (targets == null || !targets.isJsonArray() || targets.getAsJsonArray().isEmpty()
                || targets.getAsJsonArray().size() > BATCH_SIZE) {
            throw new BridgeHttp.Failure(400);
        }
        Set<UUID> players = new LinkedHashSet<>();
        for (var target : targets.getAsJsonArray()) {
            if (!target.isJsonPrimitive() || !target.getAsJsonPrimitive().isString()
                    || !players.add(BridgeHttp.uuid(target.getAsString(), 400))) {
                throw new BridgeHttp.Failure(400);
            }
        }
        UUID destination = action.equals("teleport-player") ? BridgeHttp.uuid(text(request, "target", 36), 400) : null;
        var single = request.deepCopy();
        single.remove("players");
        int applied = 0;
        for (UUID player : players) {
            var current = getServer().getPlayer(player);
            if (current == null || !current.isOnline() || player.equals(destination)) {
                continue;
            }
            single.addProperty("uuid", player.toString());
            try {
                if ((isModeration ? moderate(single) : playerAction(single)) != null) {
                    applied++;
                }
            } catch (BridgeHttp.Failure rejected) {
                if (rejected.status != 404 && rejected.status != 409 && rejected.status != 422) {
                    throw rejected;
                }
            }
        }
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("applied", applied);
        result.addProperty("skipped", players.size() - applied);
        return result;
    }

    private JsonObject archive(JsonObject request) {
        var result = directory.changeArchive(request);
        metadata.invalidate();
        getLogger().info("Finder Bridge offline profile " + text(request, "action", 10)
                + " for " + result.get("uuid").getAsString());
        return result;
    }

    static String moderationReason(JsonObject request) {
        String raw = request.has("reason") ? text(request, "reason", 200).strip() : "";
        boolean section = request.has("reasonFormat") && text(request, "reasonFormat", 16).equals("section");
        String formatted = section ? raw : org.bukkit.ChatColor.translateAlternateColorCodes('&', raw);
        return org.bukkit.ChatColor.stripColor(formatted).isBlank() ? "Removed by a server operator" : formatted;
    }

    private void requireEssentials() {
        if (essentials == null || !essentials.enabled()) {
            throw new BridgeHttp.Failure(403, "essentials-disabled");
        }
    }

    private JsonObject luckPermsAction(JsonObject request) {
        if (!luckPermsAdmin || !luckPerms.enabled()) throw new BridgeHttp.Failure(403);
        String action = text(request, "action", 24);
        if (action.equals("read-settings") || action.equals("save-settings")) {
            return onServer(() -> {
                var response = new JsonObject();
                response.addProperty("protocol", 1);
                response.add("settings", PluginPreferences.luckPerms(luckPerms.plugin(),
                        action.equals("read-settings") ? null : request));
                return response;
            });
        }
        var result = luckPerms.execute(action, request);
        if (!Set.of("catalog", "read-user", "read-group", "jail-policy").contains(action)) {
            getServer().getScheduler().runTask(this, metadata::invalidate);
        }
        return result;
    }

    private JsonObject essentialsAction(JsonObject request) {
        requireEssentials();
        String action = text(request, "action", 16);
        return switch (action) {
            case "locations" -> {
                if (!serverSettings && !playerManagement) throw new BridgeHttp.Failure(403);
                yield essentials.locations();
            }
            case "homes" -> {
                if (!playerManagement) throw new BridgeHttp.Failure(403);
                UUID id = BridgeHttp.uuid(text(request, "uuid", 36), 400);
                if (directory.find(id) == null) throw new BridgeHttp.Failure(404);
                yield essentials.homes(id);
            }
            case "jailed", "jail-release", "jail-time", "jail-offline" -> {
                if (!playerManagement) throw new BridgeHttp.Failure(403);
                yield essentials.manageJail(getServer(), action, request);
            }
            case "warp-set", "jail-set", "spawn-set" -> {
                if (!serverSettings) throw new BridgeHttp.Failure(403);
                yield essentials.setLocation(getServer(), action, request);
            }
            case "warp-delete", "jail-delete" -> {
                if (!serverSettings) throw new BridgeHttp.Failure(403);
                yield essentials.deleteLocation(getServer(), action, request);
            }
            default -> throw new BridgeHttp.Failure(400);
        };
    }

    private void offlineMetadata(JsonObject row, UUID id) {
        metadata.add(row, id);
        row.addProperty("jailed", essentials != null && essentials.enabled() && essentials.jailed(id));
        if (moderation) {
            ProfileBanList list = getServer().getBanList(BanList.Type.PROFILE);
            row.addProperty("banned", list.isBanned(getServer().getOfflinePlayer(id).getPlayerProfile()));
        }
    }

    private JsonObject attributes(UUID id) {
        Player player = getServer().getPlayer(id);
        if (player == null || !player.isOnline()) {
            return null;
        }
        var result = acknowledgement(id);
        JsonArray rows = new JsonArray();
        for (var attribute : Registry.ATTRIBUTE) {
            var instance = player.getAttribute(attribute);
            if (instance != null) {
                JsonObject row = new JsonObject();
                row.addProperty("key", attribute.getKey().toString());
                row.addProperty("base", instance.getBaseValue());
                row.addProperty("effective", instance.getValue());
                row.addProperty("default", defaultAttributeValue(attribute, instance));
                rows.add(row);
            }
        }
        result.add("attributes", rows);
        return result;
    }

    private static double defaultAttributeValue(Attribute attribute, AttributeInstance instance) {
        if (EntityType.PLAYER.hasDefaultAttributes()) {
            var playerDefault = EntityType.PLAYER.getDefaultAttributes().getAttribute(attribute);
            if (playerDefault != null) {
                return playerDefault.getBaseValue();
            }
        }
        return instance.getDefaultValue();
    }

    private static void applyAttributeValue(
            Player player, Attribute attribute, AttributeInstance instance, double value) {
        instance.setBaseValue(value);
        if (attribute.equals(Attribute.MAX_HEALTH) && !player.isDead() && player.getHealth() > instance.getValue()) {
            player.setHealth(Math.max(1.0, instance.getValue()));
        }
    }

    private static void resetAllAttributes(Player player) {
        boolean rejected = false;
        for (var attribute : Registry.ATTRIBUTE) {
            var instance = player.getAttribute(attribute);
            if (instance == null) {
                continue;
            }
            try {
                double expected = defaultAttributeValue(attribute, instance);
                applyAttributeValue(player, attribute, instance, expected);
                rejected |= Double.compare(instance.getBaseValue(), expected) != 0;
            } catch (IllegalArgumentException ignored) {
                rejected = true;
            }
        }
        if (rejected) {
            throw new BridgeHttp.Failure(422);
        }
    }

    private JsonObject applySettings(JsonObject request) {
        ServerControls.apply(getServer(), request);
        getLogger().info("Finder Bridge changed server setting " + text(request, "setting", 24));
        return ServerControls.read(getServer());
    }

    private static JsonObject acknowledgement(UUID id) {
        JsonObject result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("uuid", id.toString());
        return result;
    }

}
