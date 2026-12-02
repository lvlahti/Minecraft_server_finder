package io.github.lvlahti.finderbridge;

import java.lang.reflect.Method;
import org.bukkit.OfflinePlayer;
import org.bukkit.entity.Player;
import org.bukkit.plugin.Plugin;

/** Reads an offline snapshot through OpenInv without opening or saving a special inventory. */
final class OpenInvAccess {
    private final Plugin plugin;
    private final Method supported;
    private final Method disabled;
    private final Method loadPlayer;

    private OpenInvAccess(Plugin plugin) throws ReflectiveOperationException {
        this.plugin = plugin;
        Class<?> type = plugin.getClass().getClassLoader().loadClass("com.lishid.openinv.IOpenInv");
        if (!type.isInstance(plugin)) {
            throw new ReflectiveOperationException("OpenInv API is unavailable.");
        }
        supported = type.getMethod("isSupportedVersion");
        disabled = type.getMethod("disableOfflineAccess");
        loadPlayer = type.getMethod("loadPlayer", OfflinePlayer.class);
    }

    static OpenInvAccess detect(Plugin plugin) {
        if (plugin == null || !plugin.isEnabled()) {
            return null;
        }
        try {
            return new OpenInvAccess(plugin);
        } catch (ReflectiveOperationException | LinkageError incompatible) {
            return null;
        }
    }

    boolean enabled() {
        try {
            return plugin.isEnabled() && (boolean) supported.invoke(plugin) && !(boolean) disabled.invoke(plugin);
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            return false;
        }
    }

    Player load(OfflinePlayer profile) {
        if (!enabled()) {
            throw new BridgeHttp.Failure(403);
        }
        try {
            return (Player) loadPlayer.invoke(plugin, profile);
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            throw new BridgeHttp.Failure(503);
        }
    }
}
