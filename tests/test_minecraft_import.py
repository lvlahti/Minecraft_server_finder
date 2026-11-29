from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pynbt import NBTFile, TAG_Byte, TAG_Compound, TAG_List, TAG_String

from finder.minecraft import MinecraftImportError, add_java_servers, bedrock_link, open_bedrock
from finder.models import ServerStatus


def status(ip: str, port: int, edition: str) -> ServerStatus:
    return ServerStatus(ip, port, edition, "test", 0, 4, 1, "Local server")


class JavaImportTests(unittest.TestCase):
    def test_creates_multiplayer_list_when_no_servers_were_saved(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            self.assertEqual(add_java_servers(directory, (status("127.0.0.1", 25600, "Java"),)), 1)
            with (directory / "servers.dat").open("rb") as stream:
                [server] = NBTFile(stream)["servers"]
            self.assertEqual(server["ip"].value, "127.0.0.1:25600")
            self.assertFalse((directory / "servers.dat.finder-backup").exists())

    def test_adds_in_selection_order_and_preserves_existing_records_and_backup(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            path = directory / "servers.dat"
            existing_name = "Local 😀"
            existing = TAG_Compound({
                "name": TAG_String(existing_name), "ip": TAG_String("127.0.0.1"),
                "acceptTextures": TAG_Byte(0), "unknown": TAG_String("keep"),
            })
            document = NBTFile(value={
                "servers": TAG_List(TAG_Compound, [existing]),
                "customRoot": TAG_String("keep"),
            })
            original = BytesIO()
            document.save(original)
            path.write_bytes(original.getvalue())
            selection = tuple(status("127.0.0.1", port, "Java") for port in (25565, 25601, 25600, 25600))
            self.assertEqual(add_java_servers(directory, selection), 2)
            self.assertEqual((directory / "servers.dat.finder-backup").read_bytes(), original.getvalue())
            with path.open("rb") as stream:
                saved = NBTFile(stream)
            untouched, *added = saved["servers"]
            self.assertEqual(untouched["name"].value, existing_name)
            self.assertEqual(untouched["acceptTextures"].value, 0)
            self.assertEqual(untouched["unknown"].value, "keep")
            self.assertEqual(saved["customRoot"].value, "keep")
            self.assertEqual([entry["ip"].value for entry in added], ["127.0.0.1:25601", "127.0.0.1:25600"])
            self.assertEqual(add_java_servers(directory, selection), 0)

    def test_leaves_damaged_server_list_untouched(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            path = directory / "servers.dat"
            damaged = b"\x0a\x00\x00\x09\x00\x07servers\x0a\x00\x00\x00\x01"
            path.write_bytes(damaged)
            with self.assertRaises(MinecraftImportError):
                add_java_servers(directory, (status("127.0.0.1", 25565, "Java"),))
            self.assertEqual(path.read_bytes(), damaged)
            self.assertFalse((directory / "servers.dat.finder-backup").exists())


class BedrockImportTests(unittest.TestCase):
    def test_opens_the_bedrock_uri_for_the_selected_address_and_port(self):
        server = status("127.0.0.1", 19135, "Bedrock")
        with patch("finder.minecraft.os.startfile", create=True) as open_uri:
            open_bedrock(server)
        open_uri.assert_called_once_with("minecraft://?addExternalServer=127.0.0.1:19135|127.0.0.1:19135")

    def test_does_not_use_unvalidated_address_as_part_of_the_uri(self):
        with self.assertRaises(ValueError):
            bedrock_link(status("127.0.0.1&import=other", 19135, "Bedrock"))
