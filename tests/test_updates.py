from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase, mock

from finder import updates


def release_row(tag: str, filename=updates.WINDOWS_ASSET) -> dict:
    release = updates.UpdateRelease(tag, 100, "f" * 64, filename)
    return {"tag_name": tag, "draft": False, "prerelease": any(f"-{kind}." in tag for kind in ("alpha", "beta", "preview", "rc")), "assets": [
        {"name": filename, "state": "uploaded", "size": release.size,
         "digest": "sha256:" + release.digest, "browser_download_url": release.download_url},
    ]}


def x64_payload() -> bytes:
    return b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\x00\x00\x64\x86" + b"test-payload"


class ReleaseSelectionTests(TestCase):
    def test_minecraft_theme_uses_its_own_release_and_exact_asset(self):
        themed = release_row("minecraft-theme-v1.27.0", updates.MINECRAFT_THEME_ASSET)
        others = [
            release_row("v1.30.0"),
            release_row("classic-v1.30.0", updates.CLASSIC_ASSET),
            release_row("bundle-v1.30.0", updates.MINECRAFT_THEME_ASSET),
            release_row("minecraft-theme-v1.31.0", updates.CLASSIC_ASSET),
        ]
        self.assertIsNone(updates.select_update(others, "1.26.0", edition="minecraft-theme"))
        self.assertIsNone(updates.select_update([themed], "1.26.0"))
        self.assertEqual(updates.select_update([themed, *others], "1.26.0", edition="minecraft-theme").tag,
                         "minecraft-theme-v1.27.0")

    def test_editions_ignore_other_tracks_and_classic_prefers_its_dedicated_asset(self):
        releases = [release_row("v1.26.0"), release_row("classic-v1.26.0", updates.CLASSIC_ASSET),
                    release_row("v9.0.0"), release_row("modern-v2.8.0", updates.MODERN_ASSET),
                    release_row("android-v8.0.0", updates.CLASSIC_ASSET)]
        classic = updates.select_update(releases, "1.25.0-preview.1")
        self.assertEqual((classic.tag, classic.filename), ("classic-v1.26.0", updates.CLASSIC_ASSET))
        modern = updates.select_update(releases, "2.0.0-rc.1", edition="modern")
        self.assertEqual((modern.tag, modern.filename), ("modern-v2.8.0", updates.MODERN_ASSET))

    def test_modern_prerelease_order_and_asset_identity(self):
        releases = [release_row("modern-v2.0.0-alpha.10", updates.MODERN_ASSET),
                    release_row("modern-v2.0.0-beta.2", updates.MODERN_ASSET),
                    release_row("modern-v2.0.0-rc.1", updates.MODERN_ASSET),
                    release_row("modern-v2.0.0", updates.CLASSIC_ASSET)]
        self.assertEqual(updates.select_update(releases, "2.0.0-alpha.1", edition="modern").tag, "modern-v2.0.0-rc.1")
        self.assertIsNone(updates.select_update(releases, "2.0.0", edition="modern"))

    def test_preview_picks_newest_eligible_desktop_version(self):
        desktop = release_row("v1.15.0-preview.11")
        older = release_row("v1.15.0-preview.9")
        android = release_row("v1.16.0-android-preview.1")
        draft = dict(release_row("v1.16.0-preview.1"), draft=True)
        no_exe = dict(release_row("v1.17.0"), assets=[{"name": "game.apk", "state": "uploaded"}])
        result = updates.select_update([android, older, no_exe, draft, desktop], "1.15.0-preview.10")
        self.assertEqual(result.tag, desktop["tag_name"])

    def test_stable_skips_previews_and_preview_can_install_final(self):
        stable = release_row("v1.15.0")
        preview = release_row("v1.16.0-preview.1")
        self.assertIsNone(updates.select_update([stable, preview], "1.15.0"))
        self.assertEqual(updates.select_update([stable], "1.15.0-preview.2").tag, "v1.15.0")

    def test_rejects_an_unverified_release_link_or_digest(self):
        for field, bad in (("browser_download_url", "https://example.com/app.exe"), ("digest", None)):
            with self.subTest(field=field):
                release = release_row("v1.16.0")
                release["assets"][0][field] = bad
                with self.assertRaises(updates.UpdateError):
                    updates.select_update([release], "1.15.0")

    def test_download_redirect_stays_on_github_over_https(self):
        redirect = updates.ReleaseRedirects(updates.DOWNLOAD_HOSTS)
        redirect.validate("https://release-assets.githubusercontent.com/example")
        for url in ("http://github.com/example", "https://github.com.example/", "https://github.com@example.com/"):
            with self.subTest(url=url), self.assertRaises(updates.UpdateError):
                redirect.validate(url)


class InstallationTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.target = Path(temporary.name) / "Minecraft Finder copy.exe"
        self.target.write_bytes(b"previous executable")
        self.payload = x64_payload()
        self.release = updates.UpdateRelease("v1.16.0", len(self.payload), sha256(self.payload).hexdigest())

    def prepare(self, payload: bytes | None = None, progress=lambda _bytes: None, cancelled: Event | None = None):
        with mock.patch.object(updates, "open_release_url", return_value=BytesIO(payload or self.payload)):
            return updates.prepare_update(self.release, self.target, progress, cancelled or Event())

    def test_stages_in_same_folder_and_keeps_the_previous_exe(self):
        progress = []
        stage = self.prepare(progress=progress.append)
        self.assertEqual(stage.parent, self.target.parent)
        self.assertEqual((stage / updates.PAYLOAD).read_bytes(), self.payload)
        self.assertEqual((stage / updates.HELPER).read_bytes(), self.target.read_bytes())
        self.assertEqual(progress[-1], len(self.payload))

    def test_partial_or_invalid_download_and_cancel_are_cleaned_up(self):
        for payload in (self.payload[:-1], self.payload[:-1] + b"!", self.payload + b"!"):
            with self.subTest(payload=payload), self.assertRaises(updates.UpdateError):
                self.prepare(payload)
            self.assertEqual(list(self.target.parent.iterdir()), [self.target])
        cancel = Event()
        with self.assertRaises(updates.UpdateCancelled):
            self.prepare(progress=lambda _bytes: cancel.set(), cancelled=cancel)
        self.assertEqual(list(self.target.parent.iterdir()), [self.target])

    def test_install_rejects_a_download_changed_after_verification(self):
        stage = self.prepare()
        (stage / updates.PAYLOAD).write_bytes(b"changed")
        with self.assertRaisesRegex(updates.UpdateError, "changed before installation"):
            updates.install_and_restart(stage, self.target, self.release.digest)
        self.assertEqual(self.target.read_bytes(), b"previous executable")

    def test_install_starts_new_exe_and_restores_previous_if_startup_fails(self):
        stage = self.prepare()
        with mock.patch.object(updates.subprocess, "Popen", side_effect=OSError):
            with self.assertRaisesRegex(updates.UpdateError, "previous executable was restored"):
                updates.install_and_restart(stage, self.target, self.release.digest)
        self.assertEqual(self.target.read_bytes(), b"previous executable")
        updates.clean_stage(stage)

        def startup(args, *, cwd, env):
            self.assertEqual(args, [str(self.target)])
            self.assertEqual(cwd, self.target.parent)
            self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            self.assertEqual(env[updates.STAGE_ENV], stage.name)
            self.assertEqual(self.target.read_bytes(), self.payload)
            (stage / updates.STARTED).touch()
            return mock.Mock(poll=mock.Mock(return_value=None))

        stage = self.prepare()
        with mock.patch.object(updates.subprocess, "Popen", side_effect=startup):
            updates.install_and_restart(stage, self.target, self.release.digest)
