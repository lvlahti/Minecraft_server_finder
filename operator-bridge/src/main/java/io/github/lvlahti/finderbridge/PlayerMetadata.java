package io.github.lvlahti.finderbridge;

import com.google.gson.JsonObject;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Semaphore;
import java.util.concurrent.TimeUnit;
import org.bukkit.OfflinePlayer;
import org.bukkit.Statistic;
import org.bukkit.plugin.Plugin;

/** Read Bukkit statistics on the server thread and account data off it. */
final class PlayerMetadata {
    private static final int CACHE_SIZE = 2048;
    private static final long FRESHNESS = TimeUnit.SECONDS.toNanos(20);
    private static final Statistic PLAY_TIME = playTimeStatistic();

    private record Account(Instant login, String role) {}
    private record Details(long expires, int ticks, CompletableFuture<Account> account) {}

    private final Plugin owner;
    private final PlayerDirectory directory;
    private final AuthMeAccess authMe;
    private final LuckPermsAccess luckPerms;
    private final Semaphore readers = new Semaphore(24);
    private final LinkedHashMap<String, Details> cache = new LinkedHashMap<>(32, 0.75f, true);

    PlayerMetadata(Plugin owner, PlayerDirectory directory, AuthMeAccess authMe, LuckPermsAccess luckPerms) {
        this.owner = owner;
        this.directory = directory;
        this.authMe = authMe;
        this.luckPerms = luckPerms;
    }

    private static Statistic playTimeStatistic() {
        for (String name : new String[]{"PLAY_ONE_TICK", "PLAY_ONE_MINUTE"}) {
            try {
                return Statistic.valueOf(name);
            } catch (IllegalArgumentException ignored) {
                // Bukkit has used both names for this tick count.
            }
        }
        return null;
    }

    void invalidate() {
        cache.clear();
    }

    void add(JsonObject row, UUID id) {
        var player = directory.find(id);
        if (player != null) {
            add(row, player);
        }
    }

    void add(JsonObject row, OfflinePlayer player) {
        UUID id = player.getUniqueId();
        String name = player.getName();
        TimeLimitAccess.addBalance(owner.getServer(), row, id, name);
        if (name == null || name.isBlank()) {
            return;
        }
        String key = name.toLowerCase(Locale.ROOT);
        Details details = cache.get(key);
        long now = System.nanoTime();
        if (details == null || (details.account().isDone() && now - details.expires() >= 0)) {
            details = load(player, now);
            cache.put(key, details);
            if (cache.size() > CACHE_SIZE) {
                cache.pollFirstEntry();
            }
        }
        if (details.ticks() >= 0) {
            row.addProperty("playTicks", details.ticks());
        }
        Account account = details.account().getNow(null);
        if (account != null) {
            if (account.login() != null) {
                row.addProperty("lastLogin", account.login().toString());
            }
            if (account.role() != null) {
                row.addProperty("role", account.role());
            }
        }
    }

    private Details load(OfflinePlayer player, long now) {
        int ticks = -1;
        if (PLAY_TIME != null) {
            try {
                ticks = player.getStatistic(PLAY_TIME);
            } catch (IllegalArgumentException | UnsupportedOperationException unavailable) {
                // This profile has no readable statistics.
            }
        }
        UUID id = player.getUniqueId();
        String name = null;
        if (authMe != null) {
            try {
                name = directory.uniqueName(id);
            } catch (BridgeHttp.Failure ambiguous) {
                // AuthMe's name-based timestamp must correspond to one profile.
            }
        }
        if ((name == null && luckPerms == null) || !readers.tryAcquire()) {
            return new Details(now + TimeUnit.SECONDS.toNanos(2), ticks, CompletableFuture.completedFuture(null));
        }
        String authName = name;
        var account = new CompletableFuture<Account>();
        try {
            owner.getServer().getScheduler().runTaskAsynchronously(owner, () -> {
                try {
                    Instant lastLogin = authName == null ? null : authMe.lastLogin(authName);
                    account.complete(new Account(lastLogin, luckPerms == null ? null : luckPerms.role(id)));
                } catch (RuntimeException | LinkageError unavailable) {
                    account.complete(null);
                } finally {
                    readers.release();
                }
            });
        } catch (RuntimeException unavailable) {
            readers.release();
            account.complete(null);
        }
        return new Details(now + FRESHNESS, ticks, account);
    }
}
