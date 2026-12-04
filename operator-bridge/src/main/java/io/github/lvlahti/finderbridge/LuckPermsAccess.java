package io.github.lvlahti.finderbridge;

import java.lang.reflect.Method;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import org.bukkit.plugin.Plugin;

final class LuckPermsAccess {
    private final Object manager;
    private final Method getUser;
    private final Method loadUser;
    private final Method primaryGroup;

    private LuckPermsAccess(Plugin plugin) throws ReflectiveOperationException {
        var loader = plugin.getClass().getClassLoader();
        Class<?> provider = loader.loadClass("net.luckperms.api.LuckPermsProvider");
        Class<?> apiType = loader.loadClass("net.luckperms.api.LuckPerms");
        Class<?> managers = loader.loadClass("net.luckperms.api.model.user.UserManager");
        Class<?> users = loader.loadClass("net.luckperms.api.model.user.User");
        var api = provider.getMethod("get").invoke(null);
        manager = apiType.getMethod("getUserManager").invoke(api);
        getUser = managers.getMethod("getUser", UUID.class);
        loadUser = managers.getMethod("loadUser", UUID.class);
        primaryGroup = users.getMethod("getPrimaryGroup");
    }

    static LuckPermsAccess detect(Plugin plugin) {
        if (plugin == null || !plugin.isEnabled()) {
            return null;
        }
        try {
            return new LuckPermsAccess(plugin);
        } catch (ReflectiveOperationException | LinkageError unavailable) {
            return null;
        }
    }

    String role(UUID id) {
        try {
            Object user = getUser.invoke(manager, id);
            if (user == null && loadUser.invoke(manager, id) instanceof CompletableFuture<?> pending) {
                user = pending.get(2, TimeUnit.SECONDS);
            }
            return user == null ? null : (String) primaryGroup.invoke(user);
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        } catch (ReflectiveOperationException | java.util.concurrent.ExecutionException
                 | java.util.concurrent.TimeoutException | LinkageError unavailable) {
            // An offline role can be refreshed when the data backend becomes available.
        }
        return null;
    }
}
