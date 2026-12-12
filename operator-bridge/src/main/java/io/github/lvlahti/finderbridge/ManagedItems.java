package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import java.util.ArrayList;
import java.util.List;
import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.serializer.plain.PlainTextComponentSerializer;
import org.bukkit.NamespacedKey;
import org.bukkit.Registry;
import org.bukkit.entity.LivingEntity;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.entity.EntityDamageByEntityEvent;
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

    ManagedItems(JavaPlugin plugin) {
        this.plugin = plugin;
        hit = new NamespacedKey(plugin, "hit_effects");
        held = new NamespacedKey(plugin, "held_effects");
        expires = new NamespacedKey(plugin, "expires_at");
        remaining = new NamespacedKey(plugin, "held_seconds_left");
    }

    void configure(ItemStack item, String trigger, JsonObject effects, String ttl, int minutes) {
        item.editPersistentDataContainer(data -> {
            if (effects != null && (trigger.equals("hit") || trigger.equals("held"))) {
                data.set(trigger.equals("hit") ? hit : held, PersistentDataType.STRING, effects.toString());
            }
            if (ttl.equals("wall")) {
                data.set(expires, PersistentDataType.LONG, System.currentTimeMillis() + minutes * 60_000L);
            } else if (ttl.equals("held")) {
                data.set(remaining, PersistentDataType.INTEGER, minutes * 60);
            }
        });
        if (minutes > 0) updateLore(item, minutes);
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void onHit(EntityDamageByEntityEvent event) {
        if (event.getDamager() instanceof Player attacker && event.getEntity() instanceof LivingEntity target
                && event.getFinalDamage() > 0) {
            ItemStack item = attacker.getInventory().getItemInMainHand();
            if (secondsLeft(item) > 0) apply(target, item, hit, false);
        }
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
                if (inHand) apply(player, item, held, true);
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
        String label = TTL_LABEL + minutes + " min";
        List<Component> lore = item.lore();
        if (lore != null && lore.contains(Component.text(label))) return;
        List<Component> updated = lore == null ? new ArrayList<>() : new ArrayList<>(lore);
        updated.removeIf(line -> PlainTextComponentSerializer.plainText().serialize(line).startsWith(TTL_LABEL));
        updated.add(Component.text(label));
        item.lore(updated);
    }

    private static void apply(LivingEntity target, ItemStack item, NamespacedKey key, boolean whileHeld) {
        String raw = item.getPersistentDataContainer().get(key, PersistentDataType.STRING);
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
