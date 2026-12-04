from base64 import b64decode, b64encode
from dataclasses import replace
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from finder.operator_profiles import (
    SSH_CREDENTIAL, ProfileError, ServerProfile, load_profiles, migrate_profiles, save_profile, update_profiles,
    windows_protect, write_profiles,
)
from finder.operator_ssh import PASSWORD, SSH_AGENT, SSHLogin


class OperatorProfileTest(TestCase):
    def test_ssh_credential_identity_is_independent_of_bridge_port(self):
        login = SSHLogin("one.example", 22, "operator", 8765, PASSWORD)
        profile = ServerProfile(login)
        self.assertTrue(profile.matches_ssh(replace(login, bridge_port=9000)))
        self.assertFalse(profile.matches_ssh(replace(login, host="two.example")))
        self.assertFalse(profile.matches_ssh(replace(login, port=2222)))
        self.assertFalse(profile.matches_ssh(replace(login, username="other")))
        self.assertFalse(profile.matches_ssh(replace(login, method=SSH_AGENT)))

    def test_remembers_separate_servers_without_passwords_and_forgets_only_one(self):
        first = SSHLogin("one.example", 22, "operator", 8765, PASSWORD, secret="ssh-test-secret")
        second = replace(first, host="two.example", port=2222)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "operator-servers.json"
            save_profile(path, replace(first, secret=""))
            save_profile(path, replace(second, secret=""))
            recent, other = load_profiles(path)
            self.assertEqual(recent.login.host_key_name, "[two.example]:2222")
            self.assertEqual(other.login.host, first.host)
            self.assertNotIn("secret", path.read_text(encoding="utf-8"))
            self.assertFalse(other.protected)
            self.assertEqual(update_profiles(path, recent, forget=True), (other,))
            self.assertEqual(load_profiles(path), (other,))

    @skipUnless(sys.platform == "win32", "Uses Windows DPAPI")
    def test_only_ssh_is_encrypted_and_bound_to_server_profile(self):
        login = SSHLogin("one.example", 22, "operator", 8765, PASSWORD, secret="test-ssh:نمونه")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "operator-servers.json"
            save_profile(path, login)
            profile, = load_profiles(path)
            self.assertEqual(profile.recover_ssh(), login.secret)
            self.assertFalse(profile.login.secret)
            stored = path.read_text(encoding="utf-8")
            self.assertNotIn("test-ssh", stored)
            self.assertNotIn("test-bridge", stored)
            with self.assertRaises(ProfileError):
                replace(profile, login=replace(profile.login, host="two.example")).recover_ssh()
            save_profile(path, replace(login, method=SSH_AGENT, secret=""))
            self.assertFalse(load_profiles(path)[0].protected)

    @skipUnless(sys.platform == "win32", "Uses Windows DPAPI")
    def test_migrates_legacy_credentials_without_retaining_the_operator_password(self):
        login = SSHLogin("one.example", 22, "operator", 8765, PASSWORD)
        profile = ServerProfile(login)
        old_data = json.dumps(["previous-operator-password", "ssh:نمونه"]).encode("utf-8")
        old_dpapi = windows_protect(old_data, profile.entropy(), encrypt=True)
        legacy = replace(profile, protected=b64encode(old_dpapi).decode("ascii"))
        with TemporaryDirectory() as directory:
            path = Path(directory) / "operator-servers.json"
            write_profiles(path, (legacy,))
            current, = migrate_profiles(path)
            self.assertTrue(current.protected.startswith(SSH_CREDENTIAL))
            decrypted = windows_protect(b64decode(current.protected.removeprefix(SSH_CREDENTIAL)),
                                        current.entropy(), encrypt=False)
            self.assertEqual(json.loads(decrypted), "ssh:نمونه")
            self.assertEqual(migrate_profiles(path), (current,))
