"""Fetch and validate Map Bridge replies for either desktop frontend."""

from base64 import b64decode
import zlib

from PIL import Image

from .map_store import Tile, terrain_image
from .operator_bridge import BridgeError, request_json


def fetch_map(connection, requests, store, namespace, *, request=request_json):
    responses = []
    for payload in requests:
        data = request(connection, "/v1/server-map", 512 * 1024, payload)
        if "compressed" in data or "image" in data:
            size = (payload["width"], payload["height"])
            expected = size[0] * size[1] * 3
            if "compressed" in data:
                stream = zlib.decompressobj()
                pixels = stream.decompress(b64decode(data["compressed"], validate=True), expected + 1)
                if not stream.eof or stream.unused_data:
                    raise BridgeError("Bridge returned an incomplete map image.")
            else:
                pixels = b64decode(data["image"], validate=True)
            if len(pixels) != expected:
                raise BridgeError("Bridge returned an incomplete map image.")
            tile = Tile(terrain_image(Image.frombytes("RGB", size, pixels)),
                        data.get("revision", ""), data["pending"])
            if data["available"] or not data["pending"]:
                data["frame"] = tile
                if data["available"]:
                    store.write(namespace, (payload["x"], payload["z"], payload["step"]), tile)
        if payload["action"] == "map-image":
            data["tile"] = payload["x"], payload["z"], payload["step"]
        responses.append(data)
    return responses
