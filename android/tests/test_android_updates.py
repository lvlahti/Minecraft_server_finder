from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/src/main/python"))

from android_updates import ANDROID_ASSET, AndroidRelease, AndroidUpdates, select_release
from finder.updates import UpdateError
from mobile import calendar_date


def release(tag, *, android=True, draft=False):
    digest = "a" * 64
    entry = AndroidRelease(tag, 500, digest)
    return {"tag_name": tag, "draft": draft, "prerelease": "-preview." in tag, "assets": [
        {"name": ANDROID_ASSET if android else "Minecraft-Server-Finder.exe", "state": "uploaded",
         "size": 500, "digest": "sha256:" + digest, "browser_download_url": entry.url}]}


class AndroidUpdateTests(TestCase):
    def test_android_ignores_classic_bundle_and_legacy_migration_alias(self):
        rows = [release("classic-v1.26.0"), release("v1.26.0"),
                release("modern-v2.0.0"), release("android-v1.22.0")]
        self.assertEqual(select_release(rows, "1.21.0").tag, "android-v1.22.0")
        self.assertIsNone(select_release(rows[:-1], "1.21.0"))

    def test_preview_selects_apk_and_ignores_desktop_only_and_drafts(self):
        rows = [release("v1.20.0-preview.1", android=False), release("v1.19.0-preview.1", draft=True),
                release("v1.18.0-preview.1")]
        self.assertEqual(select_release(rows, "1.17.0-preview.1").tag, "v1.18.0-preview.1")
        self.assertIsNone(select_release(rows, "1.17.0"))

    def test_verified_apk_replaces_partial_but_bad_download_is_removed(self):
        content = b"PK" * 100
        with TemporaryDirectory() as folder:
            updater = AndroidUpdates(folder)
            target = Path(folder) / "update.apk"
            updater.release = AndroidRelease("v1.18.0-preview.1", len(content), sha256(content).hexdigest())
            with patch("android_updates.open_release_url", return_value=BytesIO(content)):
                self.assertTrue(updater.download(updater.release.tag))
            self.assertEqual(target.read_bytes(), content)
            with patch("android_updates.open_release_url", return_value=BytesIO(content[:-1])):
                with self.assertRaises(UpdateError):
                    updater.download(updater.release.tag)
            self.assertFalse(target.exists())
            self.assertFalse((Path(folder) / "download.part").exists())

    def test_solar_hijri_input_matches_gregorian(self):
        self.assertEqual(calendar_date("۱۴۰۳/۱۲/۳۰", jalali=True), calendar_date("2025-03-20"))
        with self.assertRaises(ValueError):
            calendar_date("۱۴۰۲/۱۲/۳۰", jalali=True)
