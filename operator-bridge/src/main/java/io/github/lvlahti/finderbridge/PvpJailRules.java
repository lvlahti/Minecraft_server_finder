package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import java.io.IOException;
import java.nio.file.Path;
import java.util.UUID;
import org.bukkit.NamespacedKey;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.EventPriority;
import org.bukkit.event.Listener;
import org.bukkit.event.entity.PlayerDeathEvent;
import org.bukkit.persistence.PersistentDataType;

final class PvpJailRules implements Listener {
    private final FinderBridge plugin;
    private final EssentialsAccess essentials;
    private final Path file;
    private final NamespacedKey kills;
    private Settings settings;
    private String revision = UUID.randomUUID().toString();

    PvpJailRules(FinderBridge plugin, EssentialsAccess essentials, Path file) throws IOException {
        this.plugin = plugin;
        this.essentials = essentials;
        this.file = file;
        kills = new NamespacedKey(plugin, "pvp-rule-kills");
        var saved = BridgeData.read(file, new JsonObject()).getAsJsonObject();
        settings = saved.isEmpty() ? new Settings(false, "", 10, false, "", 5) : Settings.parse(saved);
    }

    JsonObject execute(JsonObject request) {
        if (!essentials.ruleJailsAvailable()) throw new BridgeHttp.Failure(403);
        if (BridgeHttp.text(request, "action", 16).equals("pvp-rules-write")) {
            if (!revision.equals(BridgeHttp.text(request, "revision", 36))) {
                throw new BridgeHttp.Failure(409, "pvp-rules-changed");
            }
            Settings next = Settings.parse(request);
            if (next.timed()) essentials.validateRuleJail(next.timedJail());
            if (next.permanent()) essentials.validateRuleJail(next.permanentJail());
            try {
                BridgeData.write(file, next.json());
            } catch (IOException error) {
                throw new BridgeHttp.Failure(503, "pvp-rules-save");
            }
            settings = next;
            revision = UUID.randomUUID().toString();
        }
        var result = settings.json();
        result.addProperty("protocol", 1);
        result.addProperty("revision", revision);
        result.add("jails", essentials.ruleJails());
        return result;
    }

    @EventHandler(priority = EventPriority.MONITOR, ignoreCancelled = true)
    public void death(PlayerDeathEvent event) {
        var current = settings;
        if (!current.timed() && !current.permanent() || !essentials.ruleJailsAvailable()) return;
        Player victim = event.getEntity();
        Player killer = victim.getKiller();
        if (killer == null || killer.getUniqueId().equals(victim.getUniqueId())) return;
        var data = killer.getPersistentDataContainer();
        int count = data.getOrDefault(kills, PersistentDataType.INTEGER, 0);
        if (count < Integer.MAX_VALUE) count++;
        data.set(kills, PersistentDataType.INTEGER, count);
        Sentence sentence = current.sentence(count);
        if (sentence == null) return;
        try {
            essentials.applyRuleJail(plugin.getServer(), killer, sentence.jail(), sentence.minutes());
        } catch (BridgeHttp.Failure error) {
            plugin.getLogger().warning("A PvP jail rule could not be applied (" + error.code + ").");
        }
    }

    record Sentence(String jail, int minutes) {}

    record Settings(boolean timed, String timedJail, int minutes, boolean permanent, String permanentJail, int threshold) {
        static Settings parse(JsonObject input) {
            return new Settings(
                    BridgeHttp.flag(input, "timed"), BridgeHttp.text(input, "timedJail", 80),
                    BridgeHttp.integer(input, "minutes", 1, 525_600),
                    BridgeHttp.flag(input, "permanent"), BridgeHttp.text(input, "permanentJail", 80),
                    BridgeHttp.integer(input, "threshold", 1, Integer.MAX_VALUE));
        }

        Sentence sentence(int count) {
            if (permanent && count >= threshold) return new Sentence(permanentJail, 0);
            return timed ? new Sentence(timedJail, minutes) : null;
        }

        JsonObject json() {
            var result = new JsonObject();
            result.addProperty("timed", timed);
            result.addProperty("timedJail", timedJail);
            result.addProperty("minutes", minutes);
            result.addProperty("permanent", permanent);
            result.addProperty("permanentJail", permanentJail);
            result.addProperty("threshold", threshold);
            return result;
        }
    }
}
