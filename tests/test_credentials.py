"""Cover migration and local key selection without touching the real credential store."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from reportprep.config.credential_store import CredentialStoreError, load_credential, save_credential
from reportprep.config.migration import migrate_config
from reportprep.config.settings import ConfigurationError, load_settings


@unittest.skipUnless(os.name == "nt", "Windows DPAPI")
class MigrationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.target = Path(temp.name) / "settings.toml"
        self.store = Path(temp.name) / "test.dpapi"
        self.legacy = '[deepseek]\napi_key = "test-only-value"\nmodel = "deepseek-flash"\n'
        self.target.write_text(self.legacy, encoding="utf-8")

    def test_round_trip_and_idempotent_migration(self):
        self.assertTrue(migrate_config(self.target, self.store))
        self.assertEqual(load_credential(self.store), "test-only-value")
        self.assertNotIn("test-only-value", self.target.read_text(encoding="utf-8"))
        self.assertNotIn("test-only-value", self.store.read_text(encoding="ascii"))
        self.assertFalse(migrate_config(self.target, self.store))

    def test_conflicting_or_damaged_credential_preserves_old_config(self):
        save_credential("other-test-value", self.store)
        with self.assertRaises(CredentialStoreError):
            migrate_config(self.target, self.store)
        self.assertEqual(load_credential(self.store), "other-test-value")
        self.store.write_text("00", encoding="ascii")
        with self.assertRaises(CredentialStoreError):
            migrate_config(self.target, self.store)
        self.assertEqual(self.target.read_text(encoding="utf-8"), self.legacy)

    def test_stored_credential_is_only_used_for_official_endpoint(self):
        self.target.write_text('[deepseek]\nmodel = "deepseek-flash"\n', encoding="utf-8")
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "", "DEEPSEEK_BASE_URL": ""}), patch(
            "reportprep.config.settings.load_credential", return_value="test-from-store"
        ) as stored:
            self.assertEqual(load_settings(self.target).require_api_key(), "test-from-store")
            self.target.write_text('[deepseek]\nbase_url = "https://example.org"\n', encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                load_settings(self.target).require_api_key()
            stored.assert_called_once()
