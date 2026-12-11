"""Shared request and coordinate handling for WorldGuard and WorldEdit."""

from .operator_bridge import request_json


def worldguard(connection, world, action, **options):
    return request_json(connection, "/v1/worldguard", 1024 * 1024, {"world": world, "action": action, **options})


def worldedit(connection, session, action, **options):
    return request_json(connection, "/v1/worldedit", 128 * 1024,
                        {"session": session, "action": action, **options})


def selection_points(raw: str) -> list[dict]:
    points = []
    for pair in raw.split(";"):
        coordinates = pair.replace(",", " ").split()
        if len(coordinates) != 2:
            raise ValueError("Each point needs an X and a Z. Separate points with semicolons.")
        x, z = map(int, coordinates)
        points.append({"x": x, "z": z})
    if not 2 <= len(points) <= 64:
        raise ValueError("Enter two opposite corners or 3–64 polygon vertices.")
    return points


def point_text(points):
    return "; ".join(f"{point['x']} {point['z']}" for point in points)
