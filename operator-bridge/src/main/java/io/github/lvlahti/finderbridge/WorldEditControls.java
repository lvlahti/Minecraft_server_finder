package io.github.lvlahti.finderbridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.sk89q.worldedit.EditSession;
import com.sk89q.worldedit.WorldEdit;
import com.sk89q.worldedit.WorldEditException;
import com.sk89q.worldedit.bukkit.BukkitAdapter;
import com.sk89q.worldedit.bukkit.WorldEditPlugin;
import com.sk89q.worldedit.extension.input.ParserContext;
import com.sk89q.worldedit.function.mask.Mask;
import com.sk89q.worldedit.function.operation.ForwardExtentCopy;
import com.sk89q.worldedit.function.operation.Operations;
import com.sk89q.worldedit.function.pattern.Pattern;
import com.sk89q.worldedit.extent.clipboard.BlockArrayClipboard;
import com.sk89q.worldedit.extent.clipboard.io.BuiltInClipboardFormat;
import com.sk89q.worldedit.math.BlockVector3;
import com.sk89q.worldedit.math.transform.AffineTransform;
import com.sk89q.worldedit.regions.CuboidRegion;
import com.sk89q.worldedit.regions.Region;
import com.sk89q.worldedit.session.ClipboardHolder;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.util.ArrayDeque;
import java.util.Deque;
import java.util.LinkedHashMap;
import java.util.Set;
import java.util.UUID;
import org.bukkit.World;
import org.bukkit.plugin.Plugin;

import static io.github.lvlahti.finderbridge.BridgeHttp.flag;
import static io.github.lvlahti.finderbridge.BridgeHttp.integer;
import static io.github.lvlahti.finderbridge.BridgeHttp.text;

final class WorldEditControls {
    private static final int MAX_BLOCKS = 100_000;
    private static final long MAX_SCHEM_BYTES = 8L * 1024 * 1024;
    private static final Set<String> EDITS = Set.of("set", "replace", "walls", "outline", "stack", "move",
            "copy", "cut", "paste");
    private final WorldEditPlugin plugin;
    private final WorldEdit edit = WorldEdit.getInstance();
    private final Path settings;
    private final LinkedHashMap<UUID, Session> sessions = new LinkedHashMap<>(8, .75f, true);
    private int blockLimit;
    private int historySize;

    private static final class Session {
        ClipboardHolder clipboard;
        final Deque<EditSession> undo = new ArrayDeque<>();
        final Deque<EditSession> redo = new ArrayDeque<>();
    }

    WorldEditControls(WorldEditPlugin plugin, Plugin bridge) throws IOException {
        this.plugin = plugin;
        settings = bridge.getDataFolder().toPath().resolve("worldedit-panel.json");
        var configuration = BridgeData.read(settings, new JsonObject());
        try {
            var data = configuration.getAsJsonObject();
            blockLimit = data.has("limit") ? integer(data, "limit", 1, MAX_BLOCKS) : 40_000;
            historySize = data.has("history") ? integer(data, "history", 1, 12) : 6;
        } catch (IllegalStateException | BridgeHttp.Failure invalid) {
            throw new IOException("Invalid WorldEdit panel configuration", invalid);
        }
    }

    boolean enabled() { return plugin.isEnabled(); }

    JsonObject execute(JsonObject request) {
        if (!enabled()) throw new BridgeHttp.Failure(403);
        var action = text(request, "action", 24);
        var id = BridgeHttp.uuid(text(request, "session", 36), 400);
        var session = sessions.computeIfAbsent(id, unused -> new Session());
        while (sessions.size() > 6) sessions.remove(sessions.firstEntry().getKey());
        try {
            return switch (action) {
                case "we-settings" -> info(session);
                case "we-save-settings" -> changeSettings(session, request);
                case "we-schematics" -> schematics(session);
                case "we-load", "we-save", "we-delete" -> schematic(session, request, action);
                case "we-transform" -> transform(session, request);
                case "we-undo", "we-redo" -> history(session, action.equals("we-undo"));
                case "we-preview", "we-apply" -> editSelection(session, request, action.equals("we-apply"));
                default -> throw new BridgeHttp.Failure(400);
            };
        } catch (WorldEditException | IllegalArgumentException failed) {
            throw new BridgeHttp.Failure(400, "we-input");
        } catch (IOException failed) {
            throw new BridgeHttp.Failure(503, "we-file");
        }
    }

    private int effectiveLimit() {
        int configuredLimit = edit.getConfiguration().maxChangeLimit;
        return configuredLimit > 0 ? Math.min(blockLimit, configuredLimit) : blockLimit;
    }

    private JsonObject info(Session session) {
        var result = new JsonObject();
        result.addProperty("protocol", 1);
        result.addProperty("limit", blockLimit);
        result.addProperty("effectiveLimit", effectiveLimit());
        result.addProperty("history", historySize);
        result.addProperty("undo", session.undo.size());
        result.addProperty("redo", session.redo.size());
        result.addProperty("clipboard", session.clipboard != null);
        return result;
    }

    private JsonObject changeSettings(Session session, JsonObject request) throws IOException {
        int limit = integer(request, "limit", 1, MAX_BLOCKS);
        int length = integer(request, "history", 1, 12);
        var data = new JsonObject();
        data.addProperty("limit", limit);
        data.addProperty("history", length);
        BridgeData.write(settings, data);
        blockLimit = limit;
        historySize = length;
        for (var item : sessions.values()) trim(item);
        return info(session);
    }

    private void trim(Session session) {
        while (session.undo.size() > historySize) session.undo.removeLast();
        while (session.redo.size() > historySize) session.redo.removeLast();
    }

    private JsonObject editSelection(Session session, JsonObject request, boolean apply) throws WorldEditException {
        var world = BridgeLocations.world(plugin.getServer(), request);
        String operation = text(request, "operation", 12);
        if (!EDITS.contains(operation)) throw new BridgeHttp.Failure(400);
        var selection = operation.equals("paste") ? null : WorldSelection.read(request, world).editRegion(world);
        var direction = BlockVector3.ZERO;
        int count = 1;
        Region destination = selection;
        if (operation.equals("move") || operation.equals("stack")) {
            if (!(selection instanceof CuboidRegion)) throw new BridgeHttp.Failure(400, "we-cuboid");
            int bound = operation.equals("stack") ? 1 : 2048;
            direction = vector(request, "d", bound);
            if (direction.equals(BlockVector3.ZERO)) throw new BridgeHttp.Failure(400, "we-input");
            count = operation.equals("stack") ? integer(request, "count", 1, 24) : 1;
            var displacement = operation.equals("stack")
                    ? direction.multiply(selection.getMaximumPoint().subtract(selection.getMinimumPoint()).add(1, 1, 1))
                            .multiply(count) : direction;
            destination = new CuboidRegion(selection.getMinimumPoint().add(displacement), selection.getMaximumPoint().add(displacement));
        }
        if (operation.equals("paste")) {
            direction = vector(request, "", WorldSelection.BORDER);
            destination = pasteBounds(clipboard(session), direction);
        }
        validate(world, destination);
        if (selection != null) validate(world, selection);
        long affected = switch (operation) {
            case "move" -> WorldSelection.boundingVolume(selection) * 2;
            case "stack" -> WorldSelection.boundingVolume(selection) * count;
            default -> WorldSelection.boundingVolume(destination);
        };
        if (affected > effectiveLimit()) throw new BridgeHttp.Failure(400, "we-volume");
        var result = info(session);
        result.add("minimum", WorldSelection.point(destination.getMinimumPoint()));
        result.add("maximum", WorldSelection.point(destination.getMaximumPoint()));
        result.addProperty("volume", affected);
        if (!apply) return result;
        if (!flag(request, "confirmed")) throw new BridgeHttp.Failure(400);

        var adapted = BukkitAdapter.adapt(world);
        var actor = BukkitAdapter.adapt(plugin.getServer().getConsoleSender());
        var editSession = edit.newEditSessionBuilder().world(adapted).actor(actor).maxBlocks(effectiveLimit()).build();
        var context = new ParserContext();
        context.setActor(actor);
        context.setWorld(adapted);
        context.setExtent(editSession);
        context.setRestricted(true);
        try (editSession) {
            String maskInput = request.has("mask") ? text(request, "mask", 256) : "";
            Mask mask = maskInput.isBlank() ? null : edit.getMaskFactory().parseFromInput(maskInput, context);
            String patternInput = request.has("pattern") ? text(request, "pattern", 256) : "";
            Pattern pattern = patternInput.isBlank() ? null : edit.getPatternFactory().parseFromInput(patternInput, context);
            if (Set.of("set", "replace", "walls", "outline").contains(operation) && pattern == null
                    || operation.equals("replace") && mask == null) throw new BridgeHttp.Failure(400, "we-input");
            if (Set.of("set", "walls", "outline", "paste").contains(operation)) editSession.setMask(mask);
            switch (operation) {
                case "set" -> editSession.setBlocks(selection, pattern);
                case "replace" -> editSession.replaceBlocks(selection, mask, pattern);
                case "walls" -> editSession.makeWalls(selection, pattern);
                case "outline" -> editSession.makeCuboidFaces(selection, pattern);
                case "stack" -> editSession.stackCuboidRegion(selection, direction, count, false, false, mask);
                case "move" -> editSession.moveRegion(selection, direction, 1, false, false, mask, pattern);
                case "copy", "cut" -> {
                    var copied = new BlockArrayClipboard(selection);
                    var copy = new ForwardExtentCopy(editSession, selection, copied, selection.getMinimumPoint());
                    copy.setCopyingEntities(false);
                    if (mask != null) copy.setSourceMask(mask);
                    Operations.complete(copy);
                    if (operation.equals("cut")) {
                        var air = edit.getPatternFactory().parseFromInput("minecraft:air", context);
                        if (mask == null) editSession.setBlocks(selection, air);
                        else editSession.replaceBlocks(selection, mask, air);
                    }
                    session.clipboard = new ClipboardHolder(copied);
                }
                case "paste" -> Operations.complete(clipboard(session).createPaste(editSession).to(direction)
                        .ignoreAirBlocks(request.has("ignoreAir") && flag(request, "ignoreAir"))
                        .copyEntities(false).copyBiomes(false).build());
                default -> throw new BridgeHttp.Failure(400);
            }
        } catch (WorldEditException | RuntimeException failed) {
            if (editSession.size() > 0) {
                try (var revert = edit.newEditSession(adapted)) {
                    editSession.undo(revert);
                }
            }
            throw failed;
        }
        if (editSession.size() > 0) {
            session.undo.addFirst(editSession);
            session.redo.clear();
            trim(session);
        }
        result = info(session);
        result.addProperty("changed", editSession.size());
        return result;
    }

    private static BlockVector3 vector(JsonObject request, String prefix, int limit) {
        return BlockVector3.at(integer(request, prefix + "x", -limit, limit),
                integer(request, prefix + "y", -limit, limit), integer(request, prefix + "z", -limit, limit));
    }

    private static void validate(World world, Region region) {
        var min = region.getMinimumPoint();
        var max = region.getMaximumPoint();
        var border = world.getWorldBorder();
        if (min.y() < world.getMinHeight() || max.y() >= world.getMaxHeight()
                || !border.isInside(new org.bukkit.Location(world, min.x(), min.y(), min.z()))
                || !border.isInside(new org.bukkit.Location(world, max.x(), max.y(), max.z()))) {
            throw new BridgeHttp.Failure(400, "we-bounds");
        }
    }

    private static ClipboardHolder clipboard(Session session) {
        if (session.clipboard == null) throw new BridgeHttp.Failure(409, "we-clipboard");
        return session.clipboard;
    }

    private static Region pasteBounds(ClipboardHolder holder, BlockVector3 origin) {
        var clipboard = holder.getClipboard();
        var low = clipboard.getMinimumPoint();
        var high = clipboard.getMaximumPoint();
        var minimum = BlockVector3.at(Integer.MAX_VALUE, Integer.MAX_VALUE, Integer.MAX_VALUE);
        var maximum = BlockVector3.at(Integer.MIN_VALUE, Integer.MIN_VALUE, Integer.MIN_VALUE);
        for (int x : new int[]{low.x(), high.x()}) for (int y : new int[]{low.y(), high.y()}) for (int z : new int[]{low.z(), high.z()}) {
            var relative = BlockVector3.at(x, y, z).subtract(clipboard.getOrigin());
            var point = holder.getTransform().apply(relative.toVector3()).toBlockPoint().add(origin);
            minimum = minimum.getMinimum(point);
            maximum = maximum.getMaximum(point);
        }
        return new CuboidRegion(minimum, maximum);
    }

    private JsonObject transform(Session session, JsonObject request) {
        var holder = clipboard(session);
        var change = switch (text(request, "transform", 12)) {
            case "rotate" -> new AffineTransform().rotateY(integer(request, "turns", -3, 3) * 90);
            case "flip-x" -> new AffineTransform().scale(-1, 1, 1);
            case "flip-z" -> new AffineTransform().scale(1, 1, -1);
            case "reset" -> null;
            default -> throw new BridgeHttp.Failure(400);
        };
        holder.setTransform(change == null ? new AffineTransform() : holder.getTransform().combine(change));
        return info(session);
    }

    private JsonObject history(Session session, boolean undo) {
        Deque<EditSession> source = undo ? session.undo : session.redo;
        Deque<EditSession> target = undo ? session.redo : session.undo;
        var entry = source.peekFirst();
        if (entry == null) throw new BridgeHttp.Failure(409, "we-history");
        String name = entry.getWorld().getName();
        var world = plugin.getServer().getWorld(name);
        if (world == null) throw new BridgeHttp.Failure(404, "world-unavailable");
        try (var destination = edit.newEditSession(BukkitAdapter.adapt(world))) {
            if (undo) entry.undo(destination);
            else entry.redo(destination);
        }
        target.addFirst(source.removeFirst());
        trim(session);
        return info(session);
    }

    private Path directory() {
        return edit.getWorkingDirectoryPath(edit.getConfiguration().saveDir).normalize();
    }

    private JsonObject schematics(Session session) throws IOException {
        var result = info(session);
        var rows = new JsonArray();
        if (Files.isDirectory(directory())) {
            try (var contents = Files.list(directory())) {
                contents.filter(WorldEditControls::readableSchematic).map(file -> file.getFileName().toString())
                        .sorted().limit(300).forEach(rows::add);
            }
        }
        result.add("schematics", rows);
        return result;
    }

    private static boolean readableSchematic(Path file) {
        return Files.isRegularFile(file, LinkOption.NOFOLLOW_LINKS) && file.getFileName().toString().endsWith(".schem");
    }

    private JsonObject schematic(Session session, JsonObject request, String action) throws IOException, WorldEditException {
        String name = text(request, "name", 88);
        if (!name.endsWith(".schem")) name += ".schem";
        if (!name.matches("[A-Za-z0-9_-][A-Za-z0-9_. -]{0,80}\\.schem")) {
            throw new BridgeHttp.Failure(400, "we-file-name");
        }
        var file = directory().resolve(name).normalize();
        if (action.equals("we-load")) {
            if (!readableSchematic(file) || Files.size(file) > MAX_SCHEM_BYTES) throw new BridgeHttp.Failure(400, "we-file");
            try (var input = new java.util.zip.GZIPInputStream(Files.newInputStream(file))) {
                if (input.readNBytes(16 * 1024 * 1024 + 1).length > 16 * 1024 * 1024) throw new BridgeHttp.Failure(400, "we-volume");
            }
            var format = com.sk89q.worldedit.extent.clipboard.io.ClipboardFormats.findByFile(file.toFile());
            if (format == null) throw new BridgeHttp.Failure(400, "we-file");
            try (var reader = format.getReader(Files.newInputStream(file))) {
                var clipboard = reader.read();
                if (WorldSelection.boundingVolume(clipboard.getRegion()) > effectiveLimit()) throw new BridgeHttp.Failure(400, "we-volume");
                session.clipboard = new ClipboardHolder(clipboard);
            }
        } else if (action.equals("we-delete")) {
            if (!readableSchematic(file)) throw new BridgeHttp.Failure(404, "we-file");
            Files.delete(file);
        } else {
            var holder = clipboard(session);
            var clipboard = com.sk89q.worldedit.internal.util.ClipboardTransformBaker
                    .bakeTransform(holder.getClipboard(), holder.getTransform());
            Files.createDirectories(directory());
            if (Files.exists(file, LinkOption.NOFOLLOW_LINKS)) throw new BridgeHttp.Failure(409, "we-file-exists");
            var temporary = Files.createTempFile(directory(), "finder-", ".tmp");
            try {
                try (var writer = BuiltInClipboardFormat.SPONGE_V3_SCHEMATIC.getWriter(Files.newOutputStream(temporary))) {
                    writer.write(clipboard);
                }
                Files.move(temporary, file);
            } finally {
                Files.deleteIfExists(temporary);
            }
        }
        return schematics(session);
    }
}
