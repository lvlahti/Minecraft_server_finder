package io.github.lvlahti.finderbridge;

import static io.github.lvlahti.finderbridge.BridgeHttp.flag;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.EnumMap;
import java.util.UUID;
import org.bukkit.Location;
import org.bukkit.NamespacedKey;
import org.bukkit.World;
import org.bukkit.entity.Ambient;
import org.bukkit.entity.Animals;
import org.bukkit.entity.Display;
import org.bukkit.entity.Enemy;
import org.bukkit.entity.Entity;
import org.bukkit.entity.EntityType;
import org.bukkit.entity.ExperienceOrb;
import org.bukkit.entity.Hanging;
import org.bukkit.entity.HumanEntity;
import org.bukkit.entity.Item;
import org.bukkit.entity.LivingEntity;
import org.bukkit.entity.Projectile;
import org.bukkit.entity.Vehicle;
import org.bukkit.entity.WaterMob;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.entity.EntitySpawnEvent;
import org.bukkit.event.world.EntitiesLoadEvent;
import org.bukkit.persistence.PersistentDataType;
import org.bukkit.plugin.Plugin;

/** Keeps restorable snapshots for the loaded entities taken out of a world. */
final class WorldEntities implements Listener {
    private final Plugin owner;
    private final Path file;
    private final NamespacedKey restoredId;
    private JsonObject hidden;
    private String restoring;

    WorldEntities(Plugin owner, Path file) throws IOException {
        this.owner = owner;
        this.file = file;
        restoredId = new NamespacedKey(owner, "saved_entity_uuid");
        try {
            hidden = BridgeData.read(file, new JsonObject()).getAsJsonObject();
        } catch (IllegalStateException invalid) {
            throw new IOException("Invalid entity snapshots file", invalid);
        }
    }

    JsonObject execute(JsonObject request) {
        World world = BridgeLocations.world(owner.getServer(), request);
        String action = text(request, "action", 12);
        return switch (action) {
            case "list" -> list(world);
            case "toggle" -> toggle(world, text(request, "type", 64), flag(request, "enabled"));
            default -> throw new BridgeHttp.Failure(400);
        };
    }

    private static String key(World world, EntityType type) {
        return world.getUID() + "/" + type.name();
    }

    private static boolean canManage(EntityType type) {
        var entity = type.getEntityClass();
        return entity != null && type.isSpawnable() && !HumanEntity.class.isAssignableFrom(entity);
    }

    private boolean hiddenMob(World world, Entity entity) {
        return MobControls.managed(entity.getType()) && hidden.has(key(world, entity.getType()));
    }

    private static String category(EntityType type) {
        var entity = type.getEntityClass();
        if (Enemy.class.isAssignableFrom(entity)) return "Hostile mobs";
        if (WaterMob.class.isAssignableFrom(entity)) return "Water mobs";
        if (Animals.class.isAssignableFrom(entity) || Ambient.class.isAssignableFrom(entity)) return "Animals";
        if (LivingEntity.class.isAssignableFrom(entity)) return "Other mobs";
        if (Vehicle.class.isAssignableFrom(entity)) return "Vehicles";
        if (Projectile.class.isAssignableFrom(entity)) return "Projectiles";
        if (Hanging.class.isAssignableFrom(entity) || Display.class.isAssignableFrom(entity)) return "Decorations";
        if (Item.class.isAssignableFrom(entity) || ExperienceOrb.class.isAssignableFrom(entity)) return "Drops and XP";
        return "Other entities";
    }

    JsonObject list(World world) {
        var counts = new EnumMap<EntityType, Integer>(EntityType.class);
        for (Entity entity : world.getEntities()) {
            counts.merge(entity.getType(), 1, Integer::sum);
        }
        var types = new ArrayList<EntityType>();
        for (EntityType type : EntityType.values()) {
            if (canManage(type)) types.add(type);
        }
        types.sort(Comparator.comparing(WorldEntities::category).thenComparing(EntityType::name));
        var rows = new JsonArray();
        for (EntityType type : types) {
            String key = key(world, type);
            var row = new JsonObject();
            row.addProperty("type", type.name());
            row.addProperty("category", category(type));
            row.addProperty("enabled", !hidden.has(key));
            row.addProperty("loaded", counts.getOrDefault(type, 0));
            row.addProperty("saved", hidden.has(key) ? hidden.getAsJsonArray(key).size() : 0);
            rows.add(row);
        }
        var reply = new JsonObject();
        reply.addProperty("protocol", 1);
        reply.add("entities", rows);
        return reply;
    }

    JsonObject toggle(World world, String name, boolean enable) {
        EntityType type;
        try {
            type = EntityType.valueOf(name);
        } catch (IllegalArgumentException invalid) {
            throw new BridgeHttp.Failure(400);
        }
        if (!canManage(type)) {
            throw new BridgeHttp.Failure(400);
        }
        String key = key(world, type);
        int changed = 0;
        int skipped = 0;
        if (!enable && !hidden.has(key)) {
            var archive = new JsonArray();
            var remove = new ArrayList<Entity>();
            for (Entity entity : world.getEntities()) {
                if (entity.getType() != type) continue;
                var entry = snapshot(entity);
                if (entry == null) {
                    skipped++;
                } else {
                    archive.add(entry);
                    remove.add(entity);
                }
            }
            var next = hidden.deepCopy();
            next.add(key, archive);
            save(next);
            for (var entity : remove) {
                entity.remove();
                changed++;
            }
        } else if (enable && hidden.has(key)) {
            var pending = new JsonArray();
            restoring = key;
            try {
                for (var entry : hidden.getAsJsonArray(key)) {
                    if (restore(world, type, entry.getAsJsonObject())) {
                        changed++;
                    } else {
                        pending.add(entry);
                        skipped++;
                    }
                }
                var next = hidden.deepCopy();
                if (pending.isEmpty()) next.remove(key);
                else next.add(key, pending);
                save(next);
            } finally {
                restoring = null;
            }
        }
        var reply = list(world);
        reply.addProperty("changed", changed);
        reply.addProperty("skipped", skipped);
        owner.getLogger().info("Finder Bridge entities " + name + " in " + world.getUID()
                + ": " + changed + " changed, " + skipped + " skipped");
        return reply;
    }

    private JsonObject snapshot(Entity entity) {
        if (!entity.isValid() || entity.isDead() || entity.isInsideVehicle() || !entity.getPassengers().isEmpty()) {
            return null;
        }
        String id = entity.getUniqueId().toString();
        var tags = entity.getPersistentDataContainer();
        String previous = tags.get(restoredId, PersistentDataType.STRING);
        try {
            tags.set(restoredId, PersistentDataType.STRING, id);
            var snapshot = entity.createSnapshot();
            if (snapshot == null) return null;
            var entry = BridgeLocations.describe(entity.getLocation());
            String saved = snapshot.getAsString();
            if (!entry.has("world") || saved == null || !saved.contains(id)) return null;
            entry.addProperty("uuid", id);
            entry.addProperty("snapshot", saved);
            return entry;
        } catch (RuntimeException | LinkageError unavailable) {
            return null;
        } finally {
            if (previous == null) tags.remove(restoredId);
            else tags.set(restoredId, PersistentDataType.STRING, previous);
        }
    }

    private boolean restore(World world, EntityType type, JsonObject entry) {
        try {
            UUID id = UUID.fromString(entry.get("uuid").getAsString());
            var point = new Location(world, entry.get("x").getAsDouble(), entry.get("y").getAsDouble(),
                    entry.get("z").getAsDouble(), entry.get("yaw").getAsFloat(), entry.get("pitch").getAsFloat());
            // The UUID marker protects retries after a partial write or a server restart.
            var chunk = point.getChunk();
            for (Entity entity : chunk.getEntities()) {
                if (id.equals(entity.getUniqueId()) || id.toString().equals(
                        entity.getPersistentDataContainer().get(restoredId, PersistentDataType.STRING))) {
                    return entity.getType() == type;
                }
            }
            if (owner.getServer().getEntity(id) != null) {
                return true;
            }
            var saved = owner.getServer().getEntityFactory().createEntitySnapshot(entry.get("snapshot").getAsString());
            if (saved.getEntityType() != type) {
                return false;
            }
            Entity restored = saved.createEntity(point);
            return restored != null && restored.isValid();
        } catch (RuntimeException | LinkageError unavailable) {
            return false;
        }
    }

    private void save(JsonObject next) {
        try {
            BridgeData.write(file, next);
            hidden = next;
        } catch (IOException error) {
            throw new BridgeHttp.Failure(503, "entity-save");
        }
    }

    @EventHandler(ignoreCancelled = true)
    public void spawned(EntitySpawnEvent event) {
        String key = key(event.getEntity().getWorld(), event.getEntityType());
        if (hidden.has(key) && !key.equals(restoring)) {
            event.setCancelled(true);
        }
    }

    @EventHandler
    public void loaded(EntitiesLoadEvent event) {
        if (hidden.isEmpty()) return;
        World world = event.getWorld();
        var candidates = event.getEntities().stream()
                .filter(entity -> hiddenMob(world, entity))
                .toList();
        if (candidates.isEmpty()) return;
        owner.getServer().getScheduler().runTask(owner, () -> archiveLoaded(world, candidates));
    }

    void archivePreviouslyLoadedMobs() {
        if (hidden.isEmpty()) return;
        for (var world : owner.getServer().getWorlds()) {
            var candidates = world.getLivingEntities().stream().filter(entity -> hiddenMob(world, entity)).toList();
            if (!candidates.isEmpty()) archiveLoaded(world, candidates);
        }
    }

    private void archiveLoaded(World world, java.util.List<? extends Entity> candidates) {
        var next = hidden.deepCopy();
        var remove = new ArrayList<Entity>();
        for (var entity : candidates) {
            if (entity.getWorld() != world) continue;
            String key = key(world, entity.getType());
            if (!next.has(key)) continue;
            var entry = snapshot(entity);
            if (entry == null) continue;
            var archive = next.getAsJsonArray(key);
            boolean saved = false;
            for (var old : archive) {
                if (entry.get("uuid").equals(old.getAsJsonObject().get("uuid"))) {
                    saved = true;
                    break;
                }
            }
            if (!saved) archive.add(entry);
            remove.add(entity);
        }
        if (remove.isEmpty()) return;
        try {
            save(next);
            remove.forEach(Entity::remove);
        } catch (BridgeHttp.Failure failed) {
            owner.getLogger().warning("Could not save archived mobs. Loaded entities were left in place.");
        }
    }
}
