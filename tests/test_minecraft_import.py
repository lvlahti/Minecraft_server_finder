from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pynbt import NBTFile, TAG_Byte, TAG_Compound, TAG_List, TAG_String

from finder.minecraft import (
    MinecraftImportError,
    add_java_servers,
    bedrock_link,
    edit_java_server,
    load_java_servers,
    open_bedrock,
    remove_java_servers,
)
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


class SavedServersTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.path = self.directory / "servers.dat"
        self.backup = self.directory / "servers.dat.finder-backup"
        document = NBTFile(value={
            "servers": TAG_List(TAG_Compound, [
                TAG_Compound({"name": TAG_String("Zulu"), "ip": TAG_String("localhost"),
                              "acceptTextures": TAG_Byte(0), "custom": TAG_String("keep")}),
                TAG_Compound({"name": TAG_String("Direct connection"), "ip": TAG_String("127.0.0.3"),
                              "hidden": TAG_Byte(1)}),
                TAG_Compound({"name": TAG_String("alpha"), "ip": TAG_String("play.example.test:25570")}),
                TAG_Compound({"name": TAG_String("For removal"), "ip": TAG_String("127.0.0.2")}),
            ]),
            "customRoot": TAG_String("keep"),
        })
        with self.path.open("wb") as stream:
            document.save(stream)

    def test_edit_preserves_metadata_and_remove_uses_original_row_indexes(self):
        saved = load_java_servers(self.directory)
        self.assertEqual([(row.index, row.port, row.packs) for row in saved.servers],
                         [(0, 25565, "Disabled"), (2, 25570, "Prompt"), (3, 25565, "Prompt")])
        edited = edit_java_server(saved, 0, "سرور 😀", "[2001:db8::1]:25575")
        self.assertEqual((edited.servers[0].name, edited.servers[0].address, edited.servers[0].port),
                         ("سرور 😀", "[2001:db8::1]:25575", 25575))
        self.assertEqual(self.backup.read_bytes(), saved.contents)
        after = remove_java_servers(edited, (3, 2))
        self.assertEqual([row.name for row in after.servers], ["سرور 😀"])
        self.assertEqual(self.backup.read_bytes(), edited.contents)
        with self.path.open("rb") as stream:
            final = NBTFile(stream)
        visible, hidden = final["servers"]
        self.assertEqual((visible["custom"].value, visible["acceptTextures"].value), ("keep", 0))
        self.assertEqual(hidden["hidden"].value, 1)
        self.assertEqual(final["customRoot"].value, "keep")

    def test_stale_selection_cannot_overwrite_newer_game_list(self):
        stale = load_java_servers(self.directory)
        self.assertEqual(add_java_servers(self.directory, (status("127.0.0.1", 25580, "Java"),)), 1)
        current = self.path.read_bytes()
        backup = self.backup.read_bytes()
        with self.assertRaisesRegex(MinecraftImportError, "Reload"):
            remove_java_servers(stale, (0,))
        self.assertEqual(self.path.read_bytes(), current)
        self.assertEqual(self.backup.read_bytes(), backup)

    def test_invalid_address_or_port_does_not_change_file(self):
        saved = load_java_servers(self.directory)
        for address in ("", "https://example.test", "localhost:65536", "[::1]:0"):
            with self.subTest(address=address), self.assertRaisesRegex(MinecraftImportError, "optional port"):
                edit_java_server(saved, 0, "Valid name", address)
        self.assertEqual(self.path.read_bytes(), saved.contents)
        self.assertFalse(self.backup.exists())

    def test_hidden_match_becomes_a_saved_server(self):
        self.assertEqual(add_java_servers(self.directory, (status("127.0.0.3", 25565, "Java"),)), 1)
        saved = load_java_servers(self.directory)
        self.assertEqual(saved.servers[1].address, "127.0.0.3")
        self.assertEqual(add_java_servers(self.directory, (status("127.0.0.3", 25565, "Java"),)), 0)
