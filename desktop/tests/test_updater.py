# -*- coding: utf-8 -*-
"""Tests for OBHOD in-app updater and beta versioning rules."""
from __future__ import annotations

import os

import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import obhod_updater as updater


class _FakeResp(io.BytesIO):
    def __init__(self, data: bytes, headers: dict[str, str] | None = None, status: int = 200) -> None:
        super().__init__(data)
        self.headers = headers or {"Content-Length": str(len(data))}
        self.status = status

    def __enter__(self) -> "_FakeResp":
        return self

    def __exit__(self, *args) -> None:
        self.close()


class UpdaterTests(unittest.TestCase):
    def test_is_beta_version(self) -> None:
        self.assertTrue(updater.is_beta_version("3.1.3-beta-1"))
        self.assertTrue(updater.is_beta_version("v3.1.3-beta-2"))
        self.assertTrue(updater.is_beta_version("3.1.3-beta"))
        self.assertTrue(updater.is_beta_version("3.1.3.beta.4"))
        self.assertFalse(updater.is_beta_version("3.1.3"))
        self.assertFalse(updater.is_beta_version("v3.1.2"))

    def test_beta_always_lags_behind_any_stable_release(self) -> None:
        # Even older or equal stable releases must be offered over a beta build
        self.assertTrue(updater.is_newer_version("3.1.3", "3.1.3-beta-1"))
        self.assertTrue(updater.is_newer_version("3.1.2", "3.1.3-beta-1"))
        self.assertTrue(updater.is_newer_version("3.0.0", "3.1.3-beta-2"))
        self.assertTrue(updater.is_newer_version("3.1.4", "3.1.3-beta-1"))
        # Stable never downgrades to beta
        self.assertFalse(updater.is_newer_version("3.1.4-beta-1", "3.1.3"))
        # Beta vs beta compares semver then beta number
        self.assertTrue(updater.is_newer_version("3.1.3-beta-2", "3.1.3-beta-1"))
        self.assertFalse(updater.is_newer_version("3.1.3-beta-1", "3.1.3-beta-2"))
        self.assertFalse(updater.is_newer_version("3.1.3-beta-1", "3.1.3-beta-1"))
        # Stable vs stable normal comparison
        self.assertTrue(updater.is_newer_version("3.1.4", "3.1.3"))
        self.assertFalse(updater.is_newer_version("3.1.3", "3.1.3"))
        self.assertFalse(updater.is_newer_version("3.1.2", "3.1.3"))

    def test_download_update_reports_progress_and_verifies_sha256(self) -> None:
        payload = b"x" * (140 * 1024)
        digest = hashlib.sha256(payload).hexdigest()
        seen: list[tuple[int, int]] = []
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            with mock.patch("urllib.request.urlopen", return_value=_FakeResp(payload)):
                out = updater.download_update(
                    "https://github.com/krammyy/obhod-vps/releases/download/v3.1.3/OBHOD-Setup-3.1.3.exe",
                    dest,
                    filename="OBHOD-Setup-3.1.3.exe",
                    expected_sha256=digest,
                    on_progress=lambda dl, tot: seen.append((dl, tot)),
                )
            self.assertTrue(out.is_file())
            self.assertEqual(out.read_bytes(), payload)
            self.assertGreaterEqual(len(seen), 3)
            self.assertEqual(seen[0], (0, len(payload)))
            self.assertEqual(seen[-1], (len(payload), len(payload)))

            # Bad SHA-256 must fail and clean up partial file
            with mock.patch("urllib.request.urlopen", return_value=_FakeResp(payload)):
                with self.assertRaises(ValueError):
                    updater.download_update(
                        "https://github.com/krammyy/obhod-vps/releases/download/v3.1.3/bad.exe",
                        dest,
                        filename="bad.exe",
                        expected_sha256="0" * 64,
                    )
            self.assertFalse((dest / "bad.exe").exists())
            self.assertFalse((dest / "bad.exe.part").exists())

    def test_check_for_update_extracts_api_digest_and_beta_flag(self) -> None:
        sha = "a" * 64
        body = json.dumps({
            "tag_name": "v3.1.2",
            "html_url": "https://github.com/krammyy/obhod-vps/releases/tag/v3.1.2",
            "body": "Release notes",
            "assets": [{
                "name": "OBHOD-Setup-3.1.2.exe",
                "browser_download_url": "https://github.com/krammyy/obhod-vps/releases/download/v3.1.2/OBHOD-Setup-3.1.2.exe",
                "size": 12345678,
                "digest": f"sha256:{sha}",
            }],
        }).encode("utf-8")
        with mock.patch("urllib.request.urlopen", return_value=_FakeResp(body)):
            res = updater.check_for_update(current_version="3.1.3-beta-1", platform="win32")
        self.assertTrue(res["available"])
        self.assertTrue(res["is_beta"])
        self.assertTrue(res["auto_install"])
        self.assertEqual(res["latest"], "3.1.2")
        self.assertEqual(res["sha256"], sha)
        self.assertEqual(res["asset_size"], 12345678)

    def test_windows_and_linux_scripts_relaunch_app(self) -> None:
        ps = updater.windows_update_script(
            Path("C:/Temp/OBHOD-Setup-3.1.3.exe"),
            4321,
            Path("C:/Program Files/OBHOD/OBHOD.exe"),
            Path("C:/Temp/update.log"),
            is_setup=True,
        )
        self.assertIn("Wait-Process -Id 4321", ps)
        self.assertIn("/VERYSILENT", ps)
        self.assertIn("Remove-Item Env:_MEIPASS2", ps)
        self.assertIn("_PYI_*", ps)
        self.assertIn("Start-Process -FilePath $applicationPath", ps)

        sh = updater.linux_update_script(
            Path("/tmp/obhod-vps_3.1.3_amd64.deb"),
            4321,
            ["/usr/bin/obhod-vps"],
        )
        self.assertIn("pkexec", sh)
        self.assertIn("unset _MEIPASS2", sh)
        self.assertIn("nohup /usr/bin/obhod-vps", sh)

    def test_clean_pyinstaller_env_strips_bootstrap_vars(self) -> None:
        fake_mei = "/tmp/_MEI99999"
        env = {
            "PATH": f"{fake_mei}{os.pathsep}/usr/bin",
            "_MEIPASS2": fake_mei,
            "_PYI_ARCHIVE_FILE": "/opt/OBHOD.exe",
            "_PYI_APPLICATION_HOME_DIR": fake_mei,
            "KEEP_ME": "1",
        }
        with mock.patch.object(sys, "_MEIPASS", fake_mei, create=True):
            cleaned = updater._clean_pyinstaller_env(env)
        self.assertNotIn("_MEIPASS2", cleaned)
        self.assertNotIn("_PYI_ARCHIVE_FILE", cleaned)
        self.assertNotIn("_PYI_APPLICATION_HOME_DIR", cleaned)
        self.assertEqual(cleaned["PATH"], "/usr/bin")
        self.assertEqual(cleaned["KEEP_ME"], "1")


if __name__ == "__main__":
    unittest.main()
