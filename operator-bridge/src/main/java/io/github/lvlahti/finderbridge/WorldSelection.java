package io.github.lvlahti.finderbridge;

import com.google.gson.JsonArray;
import com.google.gson.JsonObject;
import com.sk89q.worldedit.bukkit.BukkitAdapter;
import com.sk89q.worldedit.math.BlockVector2;
import com.sk89q.worldedit.math.BlockVector3;
import com.sk89q.worldedit.regions.CuboidRegion;
import com.sk89q.worldedit.regions.Polygonal2DRegion;
import com.sk89q.worldedit.regions.Region;
import java.util.ArrayList;
import java.util.List;
import org.bukkit.World;

import static io.github.lvlahti.finderbridge.BridgeHttp.integer;

record WorldSelection(List<BlockVector2> points, int low, int high) {
    static final int BORDER = 29_999_984;

    static WorldSelection read(JsonObject request, World world) {
        int low = integer(request, "minY", world.getMinHeight(), world.getMaxHeight() - 1);
        int high = integer(request, "maxY", low, world.getMaxHeight() - 1);
        if (!(request.get("points") instanceof JsonArray rows) || rows.size() < 2 || rows.size() > 64) {
            throw new BridgeHttp.Failure(400, "world-selection");
        }
        var points = new ArrayList<BlockVector2>();
        for (var row : rows) {
            if (!(row instanceof JsonObject item)) throw new BridgeHttp.Failure(400, "world-selection");
            points.add(BlockVector2.at(integer(item, "x", -BORDER, BORDER), integer(item, "z", -BORDER, BORDER)));
        }
        if (points.size() > 2 && !validPolygon(points)) throw new BridgeHttp.Failure(400, "world-selection");
        return new WorldSelection(List.copyOf(points), low, high);
    }

    private static boolean validPolygon(List<BlockVector2> points) {
        if (points.stream().distinct().count() != points.size()) return false;
        long area = 0;
        for (int i = 0; i < points.size(); i++) {
            var a = points.get(i);
            var b = points.get((i + 1) % points.size());
            area += (long) a.x() * b.z() - (long) a.z() * b.x();
            for (int j = i + 2; j < points.size(); j++) {
                if (i == 0 && j == points.size() - 1) continue;
                var c = points.get(j);
                var d = points.get((j + 1) % points.size());
                if (java.awt.geom.Line2D.linesIntersect(a.x(), a.z(), b.x(), b.z(), c.x(), c.z(), d.x(), d.z())) return false;
            }
        }
        return area != 0;
    }

    Region editRegion(World world) {
        var adapted = BukkitAdapter.adapt(world);
        return points.size() == 2
                ? new CuboidRegion(adapted, points.getFirst().toBlockVector3(low), points.getLast().toBlockVector3(high))
                : new Polygonal2DRegion(adapted, points, low, high);
    }

    static long boundingVolume(Region region) {
        var min = region.getMinimumPoint();
        var max = region.getMaximumPoint();
        return (max.x() - (long) min.x() + 1) * (max.y() - (long) min.y() + 1)
                * (max.z() - (long) min.z() + 1);
    }

    static JsonArray pointArray(Iterable<BlockVector2> points) {
        var result = new JsonArray();
        for (var point : points) {
            var row = new JsonObject();
            row.addProperty("x", point.x());
            row.addProperty("z", point.z());
            result.add(row);
        }
        return result;
    }

    static JsonObject point(BlockVector3 point) {
        var row = new JsonObject();
        row.addProperty("x", point.x());
        row.addProperty("y", point.y());
        row.addProperty("z", point.z());
        return row;
    }
}
