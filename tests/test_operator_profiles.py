from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from finder.operator_profiles import ProfileError, load_profiles, save_profile, update_profiles
from finder.operator_ssh import PASSWORD, SSHLogin


class OperatorProfileTest(TestCase):
    def test_remembers_separate_servers_without_passwords_and_forgets_only_one(self):
        first = SSHLogin("one.example", 22, "operator", 8765, PASSWORD, secret="ssh-test-secret")
        second = replace(first, host="two.example", port=2222)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "operator-servers.json"
            save_profile(path, first, "first-bridge-secret", remember=False)
            save_profile(path, second, "second-bridge-secret", remember=False)
            recent, other = load_profiles(path)
            self.assertEqual(recent.login.host_key_name, "[two.example]:2222")
            self.assertEqual(other.login.host, first.host)
            self.assertNotIn("secret", path.read_text(encoding="utf-8"))
            self.assertFalse(other.protected)
            self.assertEqual(update_profiles(path, recent, forget=True), (other,))
            self.assertEqual(load_profiles(path), (other,))

    @skipUnless(sys.platform == "win32", "Uses Windows DPAPI")
    def test_encrypted_passwords_are_bound_to_profile_and_removed_when_unchecked(self):
        login = SSHLogin("one.example", 22, "operator", 8765, PASSWORD, secret="test-ssh:نمونه")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "operator-servers.json"
            save_profile(path, login, "test-bridge:نمونه", remember=True)
            profile, = load_profiles(path)
            self.assertEqual(profile.recover(), ("test-bridge:نمونه", login.secret))
            self.assertFalse(profile.login.secret)
            stored = path.read_text(encoding="utf-8")
            self.assertNotIn("test-ssh", stored)
            self.assertNotIn("test-bridge", stored)
            with self.assertRaises(ProfileError):
                replace(profile, login=replace(profile.login, host="two.example")).recover()
            save_profile(path, login, "test-bridge:نمونه", remember=False)
            self.assertFalse(load_profiles(path)[0].protected)
