package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.destroystokyo.paper.event.player.PlayerLaunchProjectileEvent;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.serializer.plain.PlainTextComponentSerializer;
import org.bukkit.NamespacedKey;
import org.bukkit.Registry;
import org.bukkit.entity.LivingEntity;
import org.bukkit.entity.AbstractArrow;
import org.bukkit.entity.Egg;
import org.bukkit.entity.Player;
import org.bukkit.entity.Projectile;
import org.bukkit.entity.Snowball;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.entity.EntityDamageByEntityEvent;
import org.bukkit.event.entity.EntityShootBowEvent;
import org.bukkit.event.entity.ProjectileHitEvent;
import org.bukkit.inventory.ItemStack;
import org.bukkit.persistence.PersistentDataType;
import org.bukkit.plugin.java.JavaPlugin;
import org.bukkit.potion.PotionEffect;

final class ManagedItems implements Listener {
    private static final String TTL_LABEL = "Finder TTL: ";
    private final JavaPlugin plugin;
    private final NamespacedKey hit;
    private final NamespacedKey held;
    private final NamespacedKey expires;
    private final NamespacedKey remaining;
    private final NamespacedKey uses;
    private final NamespacedKey itemId;
    private final NamespacedKey projectileData;

    ManagedItems(JavaPlugin plugin) {
        this.plugin = plugin;
        hit = new NamespacedKey(plugin, "hit_effects");
        held = new NamespacedKey(plugin, "held_effects");
        expires = new NamespacedKey(plugin, "expires_at");
        remaining = new NamespacedKey(plugin, "held_seconds_left");
        uses = new NamespacedKey(plugin, "hits_left");
        itemId = new NamespacedKey(plugin, "managed_item_id");
        projectileData = new NamespacedKey(plugin, "projectile_effects");
    }

    void configure(ItemStack item, String trigger, JsonObject effects, String ttl, int minutes, int hitLimit) {
        item.editPersistentDataContainer(data -> {
            if (effects != null && (trigger.equals("hit") || trigger.equals("held"))) {
                data.set(trigger.equals("hit") ? hit : held, PersistentDataType.STRING, effects.toString());
            }
            if (ttl.equals("wall")) {
                data.set(expires, PersistentDataType.LONG, System.currentTimeMillis() + minutes * 60_000L);
            } else if (ttl.equals("held")) {
                data.set(remaining, PersistentDataType.INTEGER, minutes * 60);
            }
            if (hitLimit > 0) {
                data.set(uses, PersistentDataType.INTEGER, hitLimit);
                data.set(itemId, PersistentDataType.STRING, UUID.randomUUID().toString());
            }
        });
        if (minutes > 0) updateLore(item, minutes);
        if (hitLimit > 0) updateLore(item, "Finder hits: ", Integer.toString(hitLimit));
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onHit(EntityDamageByEntityEvent event) {
        if (!(event.getEntity() instanceof LivingEntity target) || event.getFinalDamage() <= 0) return;
        if (event.getDamager() instanceof Player attacker) {
            var inventory = attacker.getInventory();
            ItemStack item = inventory.getItemInMainHand();
            if (secondsLeft(item) <= 0) return;
            String effects = item.getPersistentDataContainer().get(hit, PersistentDataType.STRING);
            if (spend(attacker, inventory.getHeldItemSlot(), item)) apply(target, effects, false);
        } else if (event.getDamager() instanceof Projectile projectile) {
            landProjectile(projectile, target);
        }
    }

    @EventHandler(priority = EventPriority.HIGHEST, ignoreCancelled = true)
    public void onThrow(PlayerLaunchProjectileEvent event) {
        ItemStack item = event.getItemStack();
        Projectile projectile = event.getProjectile();
        if (item.getPersistentDataContainer().has(uses) && (projectile instanceof Snowball || projectile instanceof Egg)) {
            event.setShouldConsume(false);
        }
        markProjectile(projectile, item);
    }

    @EventHandler(priority = EventPriority.HIGHEST, ignoreCancelled = true)
    public void onShoot(EntityShootBowEvent event) {
        if (!(event.getEntity() instanceof Player) || !(event.getProjectile() instanceof Projectile projectile)) return;
        ItemStack ammo = event.getConsumable();
        if (ammo != null && ammo.getPersistentDataContainer().has(uses) && projectile instanceof AbstractArrow arrow) {
            event.setConsumeItem(false);
            arrow.setPickupStatus(AbstractArrow.PickupStatus.DISALLOWED);
        }
        markProjectile(projectile, event.getBow());
        markProjectile(projectile, ammo);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onImpact(ProjectileHitEvent event) {
        if (event.getHitEntity() instanceof LivingEntity target
                && (event.getEntity() instanceof Snowball || event.getEntity() instanceof Egg)) {
            if (target instanceof Player && !target.getWorld().getPVP()) return;
            landProjectile(event.getEntity(), target);
        }
    }

    private void markProjectile(Projectile projectile, ItemStack item) {
        if (item == null || item.isEmpty() || secondsLeft(item) <= 0) return;
        var itemData = item.getPersistentDataContainer();
        String effects = itemData.get(hit, PersistentDataType.STRING);
        String source = itemData.get(itemId, PersistentDataType.STRING);
        if (effects == null && source == null) return;
        var data = projectile.getPersistentDataContainer();
        String existing = data.get(projectileData, PersistentDataType.STRING);
        var records = existing == null ? new com.google.gson.JsonArray() : JsonParser.parseString(existing).getAsJsonArray();
        JsonObject record = new JsonObject();
        record.addProperty("effects", effects);
        record.addProperty("item", source);
        record.addProperty("expires", itemData.get(expires, PersistentDataType.LONG));
        if (!records.contains(record)) records.add(record);
        data.set(projectileData, PersistentDataType.STRING, records.toString());
    }

    private void landProjectile(Projectile projectile, LivingEntity target) {
        var data = projectile.getPersistentDataContainer();
        String raw = data.get(projectileData, PersistentDataType.STRING);
        if (raw == null || !(projectile.getShooter() instanceof Player shooter)) return;
        data.remove(projectileData);
        for (var element : JsonParser.parseString(raw).getAsJsonArray()) {
            var record = element.getAsJsonObject();
            if (!record.get("expires").isJsonNull() && record.get("expires").getAsLong() <= System.currentTimeMillis()) continue;
            if (!record.get("item").isJsonNull() && !spendById(shooter, record.get("item").getAsString())) continue;
            if (!record.get("effects").isJsonNull()) apply(target, record.get("effects").getAsString(), false);
        }
    }

    private boolean spendById(Player player, String source) {
        var inventory = player.getInventory();
        for (int slot = 0; slot < inventory.getSize(); slot++) {
            ItemStack item = inventory.getItem(slot);
            if (item != null && !item.isEmpty()
                    && source.equals(item.getPersistentDataContainer().get(itemId, PersistentDataType.STRING))) {
                return secondsLeft(item) > 0 && spend(player, slot, item);
            }
        }
        return false;
    }

    private boolean spend(Player player, int slot, ItemStack item) {
        Integer count = item.getPersistentDataContainer().get(uses, PersistentDataType.INTEGER);
        if (count == null) return true;
        if (count <= 1) {
            player.getInventory().setItem(slot, null);
        } else {
            item.editPersistentDataContainer(data -> data.set(uses, PersistentDataType.INTEGER, count - 1));
            updateLore(item, "Finder hits: ", Integer.toString(count - 1));
            player.getInventory().setItem(slot, item);
        }
        return true;
    }

    void tick() {
        for (Player player : plugin.getServer().getOnlinePlayers()) {
            var inventory = player.getInventory();
            for (int slot = 0; slot < inventory.getSize(); slot++) {
                ItemStack item = inventory.getItem(slot);
                if (item == null || item.isEmpty() || !item.hasItemMeta()) continue;
                boolean inHand = slot == inventory.getHeldItemSlot() || slot == 40;
                Integer budget = item.getPersistentDataContainer().get(remaining, PersistentDataType.INTEGER);
                int seconds = secondsLeft(item);
                if (budget != null && inHand) {
                    seconds = budget - 1;
                    int updated = seconds;
                    item.editPersistentDataContainer(data -> data.set(remaining, PersistentDataType.INTEGER, updated));
                }
                if (seconds <= 0) {
                    inventory.setItem(slot, null);
                    continue;
                }
                if (seconds != Integer.MAX_VALUE) updateLore(item, (seconds + 59) / 60);
                if (inHand) apply(player, item.getPersistentDataContainer().get(held, PersistentDataType.STRING), true);
                if (budget != null && inHand || seconds != Integer.MAX_VALUE) inventory.setItem(slot, item);
            }
        }
    }

    private int secondsLeft(ItemStack item) {
        var data = item.getPersistentDataContainer();
        Long deadline = data.get(expires, PersistentDataType.LONG);
        if (deadline != null) {
            return (int) Math.clamp((deadline - System.currentTimeMillis() + 999) / 1000, 0, Integer.MAX_VALUE);
        }
        return data.getOrDefault(remaining, PersistentDataType.INTEGER, Integer.MAX_VALUE);
    }

    private static void updateLore(ItemStack item, int minutes) {
        updateLore(item, TTL_LABEL, minutes + " min");
    }

    private static void updateLore(ItemStack item, String prefix, String value) {
        String label = prefix + value;
        List<Component> lore = item.lore();
        if (lore != null && lore.contains(Component.text(label))) return;
        List<Component> updated = lore == null ? new ArrayList<>() : new ArrayList<>(lore);
        updated.removeIf(line -> PlainTextComponentSerializer.plainText().serialize(line).startsWith(prefix));
        updated.add(Component.text(label));
        item.lore(updated);
    }

    private static void apply(LivingEntity target, String raw, boolean whileHeld) {
        if (raw == null) return;
        for (var entry : JsonParser.parseString(raw).getAsJsonObject().entrySet()) {
            var type = Registry.EFFECT.get(NamespacedKey.fromString(entry.getKey()));
            if (type == null) continue;
            var spec = entry.getValue().getAsJsonObject();
            int ticks = spec.get("seconds").getAsInt() * 20;
            if (whileHeld) ticks = Math.min(ticks, 40);
            target.addPotionEffect(new PotionEffect(type, ticks, spec.get("level").getAsInt() - 1));
        }
    }
}
