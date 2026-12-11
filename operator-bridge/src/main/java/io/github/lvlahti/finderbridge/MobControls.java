package io.github.lvlahti.finderbridge;

import com.destroystokyo.paper.event.entity.EntityAddToWorldEvent;
import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import java.io.IOException;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Comparator;
import org.bukkit.GameRule;
import org.bukkit.GameRules;
import org.bukkit.NamespacedKey;
import org.bukkit.Registry;
import org.bukkit.World;
import org.bukkit.attribute.Attribute;
import org.bukkit.entity.EntityType;
import org.bukkit.entity.LivingEntity;
import org.bukkit.entity.HumanEntity;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.persistence.PersistentDataType;
import org.bukkit.plugin.Plugin;

import static io.github.lvlahti.finderbridge.BridgeHttp.flag;
import static io.github.lvlahti.finderbridge.BridgeHttp.number;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

final class MobControls implements Listener {
    private final Plugin owner;
    private final WorldEntities entities;
    private final Path file;
    private final NamespacedKey originals;
    private JsonObject rules;

    MobControls(Plugin owner, WorldEntities entities, Path file) throws IOException {
        this.owner = owner;
        this.entities = entities;
        this.file = file;
        originals = new NamespacedKey(owner, "original_mob_attributes");
        var stored = BridgeData.read(file, new JsonObject());
        if (!stored.isJsonObject()) throw new IOException("Invalid mob attributes");
        rules = stored.getAsJsonObject();
    }

    static boolean managed(EntityType type) {
        var kind = type.getEntityClass();
        return type.isSpawnable() && kind != null && LivingEntity.class.isAssignableFrom(kind)
                && !HumanEntity.class.isAssignableFrom(kind) && type != EntityType.ARMOR_STAND;
    }

    private static String ruleKey(World world, EntityType type) {
        return world.getUID() + "/" + type.getKey();
    }

    private static JsonObject attributes(JsonObject data, String key) {
        return data.has(key) && data.get(key).isJsonObject() ? data.getAsJsonObject(key) : new JsonObject();
    }

    JsonObject execute(JsonObject request) {
        var world = BridgeLocations.world(owner.getServer(), request);
        String action = text(request, "action", 24);
        if (action.equals("mob-list")) return list(world, null);
        if (action.equals("mob-natural") || action.equals("mob-world-rule")) {
            GameRule<Boolean> rule = action.equals("mob-natural") ? GameRules.SPAWN_MOBS
                    : switch (text(request, "rule", 20)) {
                        case "loot" -> GameRules.MOB_DROPS;
                        case "griefing" -> GameRules.MOB_GRIEFING;
                        default -> throw new BridgeHttp.Failure(400);
                    };
            if (!world.setGameRule(rule, flag(request, "enabled"))) {
                throw new BridgeHttp.Failure(409);
            }
            return list(world, null);
        }
        var key = NamespacedKey.fromString(text(request, "type", 100));
        var type = key == null ? null : Registry.ENTITY_TYPE.get(key);
        if (type == null || !managed(type)) throw new BridgeHttp.Failure(400);
        return switch (action) {
            case "mob-toggle" -> list(world, entities.toggle(world, type.name(), flag(request, "enabled")));
            case "mob-attributes" -> describe(world, type);
            case "mob-attribute-set", "mob-attribute-reset" -> edit(world, type, action, request);
            default -> throw new BridgeHttp.Failure(400);
        };
    }

    private JsonObject list(World world, JsonObject change) {
        var reply = change != null ? change : entities.list(world);
        var sorted = new ArrayList<JsonObject>();
        for (var element : reply.getAsJsonArray("entities")) {
            var row = element.getAsJsonObject();
            var type = EntityType.valueOf(row.get("type").getAsString());
            if (!managed(type)) continue;
            row.addProperty("type", type.getKey().toString());
            row.addProperty("category", type.getSpawnCategory().name());
            row.addProperty("overrides", attributes(rules, ruleKey(world, type)).size());
            sorted.add(row);
        }
        sorted.sort(Comparator.comparing((JsonObject row) -> row.get("category").getAsString())
                .thenComparing(row -> row.get("type").getAsString()));
        var rows = new JsonArray();
        for (var row : sorted) rows.add(row);
        reply.remove("entities");
        reply.add("mobs", rows);
        reply.addProperty("natural", Boolean.TRUE.equals(world.getGameRuleValue(GameRules.SPAWN_MOBS)));
        reply.addProperty("loot", Boolean.TRUE.equals(world.getGameRuleValue(GameRules.MOB_DROPS)));
        reply.addProperty("griefing", Boolean.TRUE.equals(world.getGameRuleValue(GameRules.MOB_GRIEFING)));
        return reply;
    }

    private JsonObject describe(World world, EntityType type) {
        var reply = new JsonObject();
        reply.addProperty("protocol", 1);
        var rows = new JsonArray();
        var overrides = attributes(rules, ruleKey(world, type));
        if (type.hasDefaultAttributes()) {
            var defaults = type.getDefaultAttributes();
            for (var attribute : Registry.ATTRIBUTE) {
                var instance = defaults.getAttribute(attribute);
                if (instance == null) continue;
                var row = new JsonObject();
                String id = attribute.getKey().toString();
                row.addProperty("id", id);
                row.addProperty("default", instance.getBaseValue());
                if (overrides.has(id)) row.add("override", overrides.get(id));
                rows.add(row);
            }
        }
        reply.add("attributes", rows);
        return reply;
    }

    private JsonObject edit(World world, EntityType type, String action, JsonObject request) {
        var key = NamespacedKey.fromString(text(request, "attribute", 100));
        var attribute = key == null ? null : Registry.ATTRIBUTE.get(key);
        if (attribute == null || !type.hasDefaultAttributes()
                || type.getDefaultAttributes().getAttribute(attribute) == null) throw new BridgeHttp.Failure(400);
        var next = rules.deepCopy();
        String mob = ruleKey(world, type);
        var overrides = attributes(next, mob);
        if (action.equals("mob-attribute-reset")) {
            overrides.remove(key.toString());
        } else {
            double value = number(request, "value");
            if (Math.abs(value) > 1_000_000 || (attribute.equals(Attribute.MAX_HEALTH) && value < 1)
                    || (attribute.equals(Attribute.SCALE) && (value < 0.0625 || value > 16))) {
                throw new BridgeHttp.Failure(400, "mob-value");
            }
            overrides.addProperty(key.toString(), value);
        }
        if (overrides.isEmpty()) next.remove(mob);
        else next.add(mob, overrides);
        try {
            BridgeData.write(file, next);
        } catch (IOException failure) {
            throw new BridgeHttp.Failure(503, "mob-save");
        }
        rules = next;
        world.getLivingEntities().stream().filter(entity -> entity.getType() == type).forEach(this::apply);
        return describe(world, type);
    }

    void applyLoaded() {
        for (var world : owner.getServer().getWorlds()) world.getLivingEntities().forEach(this::apply);
    }

    @EventHandler
    public void added(EntityAddToWorldEvent event) {
        if (event.getEntity() instanceof LivingEntity living) apply(living);
    }

    private void apply(LivingEntity entity) {
        if (!managed(entity.getType()) || entity.isDead()) return;
        var overrides = attributes(rules, ruleKey(entity.getWorld(), entity.getType()));
        var data = entity.getPersistentDataContainer();
        var previous = data.get(originals, PersistentDataType.TAG_CONTAINER);
        if (previous == null && overrides.isEmpty()) return;
        if (previous == null) previous = data.getAdapterContext().newPersistentDataContainer();
        var keys = new java.util.HashSet<>(previous.getKeys());
        for (var id : overrides.keySet()) {
            var key = NamespacedKey.fromString(id);
            if (key != null) keys.add(key);
        }
        for (var key : keys) {
            var attribute = Registry.ATTRIBUTE.get(key);
            var instance = attribute == null ? null : entity.getAttribute(attribute);
            if (instance == null) continue;
            String id = key.toString();
            if (overrides.has(id)) {
                if (!previous.has(key)) previous.set(key, PersistentDataType.DOUBLE, instance.getBaseValue());
                instance.setBaseValue(overrides.get(id).getAsDouble());
            } else {
                Double base = previous.get(key, PersistentDataType.DOUBLE);
                if (base != null) instance.setBaseValue(base);
                previous.remove(key);
            }
        }
        if (previous.isEmpty()) data.remove(originals);
        else data.set(originals, PersistentDataType.TAG_CONTAINER, previous);
        var health = entity.getAttribute(Attribute.MAX_HEALTH);
        if (health != null && entity.getHealth() > health.getValue()) entity.setHealth(health.getValue());
    }
}
