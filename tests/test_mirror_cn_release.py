#!/usr/bin/env python3
"""Unit tests for mirror_cn_release.py."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import mirror_cn_release as mcr  # noqa: E402


class MirrorCnReleaseTests(unittest.TestCase):
    def test_normalize_verify_url_relative_and_same_origin(self) -> None:
        url = mcr.normalize_verify_url("https://api.cnb.cool", "/fermix-lang/fermix/-/verify?k=1")
        self.assertEqual(url, "https://api.cnb.cool/fermix-lang/fermix/-/verify?k=1&ttl=0")

    def test_normalize_verify_url_preserves_existing_ttl(self) -> None:
        url = mcr.normalize_verify_url(
            "https://api.cnb.cool/", "https://api.cnb.cool/fermix-lang/fermix/-/verify?ttl=0"
        )
        self.assertEqual(url, "https://api.cnb.cool/fermix-lang/fermix/-/verify?ttl=0")

    def test_normalize_verify_url_rejects_off_origin(self) -> None:
        with self.assertRaises(ValueError):
            mcr.normalize_verify_url("https://api.cnb.cool", "https://evil.example.com/steal")

    def test_build_cnb_release_payload_prerelease_and_stable(self) -> None:
        beta = mcr.build_cnb_release_payload(
            {
                "tag_name": "v1.0.0-beta.2",
                "target_commitish": "main",
                "name": "Fermix v1.0.0-beta.2",
                "body": "Release notes",
                "prerelease": True,
                "html_url": "https://github.com/fermix-lang/fermix/releases/tag/v1.0.0-beta.2",
            }
        )
        self.assertEqual(beta["tag_name"], "v1.0.0-beta.2")
        self.assertEqual(beta["make_latest"], "false")
        self.assertTrue(beta["prerelease"])
        self.assertIn("Mirrored from GitHub Release", beta["body"])

        stable = mcr.build_cnb_release_payload({"tag_name": "v1.0.0", "prerelease": False})
        self.assertEqual(stable["name"], "v1.0.0")
        self.assertEqual(stable["make_latest"], "true")

    def test_asset_needs_upload_idempotent(self) -> None:
        existing = [{"name": "fermix-linux-x86_64.tar.gz", "size": 1024}]
        self.assertFalse(mcr.asset_needs_upload(existing, "fermix-linux-x86_64.tar.gz", 1024))
        self.assertTrue(mcr.asset_needs_upload(existing, "fermix-linux-x86_64.tar.gz", 2048))
        self.assertTrue(mcr.asset_needs_upload(existing, "SHA256SUMS", 128))


if __name__ == "__main__":
    unittest.main()
