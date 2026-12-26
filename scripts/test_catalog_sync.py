import copy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

import catalog_sync as sync


ROOT = Path(__file__).resolve().parents[1]
REGISTRY = json.loads((ROOT / "registry.json").read_text())


def entry(extension="probe", tag="recall-probe-v0.1.2", targets=sync.REQUIRED_TARGETS):
    repo, version = sync.release_identity(REGISTRY, extension, tag)
    return {
        "protocol": 2,
        "min_recall": "1.0.0-rc.1",
        "targets": {
            target: {"url": sync.asset_url(repo, extension, tag, version, target), "sha256": "a" * 64}
            for target in targets
        },
    }


def archive_bytes(members):
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for member, content in members:
            archive.addfile(member, io.BytesIO(content) if member.isfile() else None)
    return data.getvalue()


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = json.loads((ROOT / "catalog.json").read_text())

    def test_registry_and_historical_catalog(self):
        expected = {name: f"recall-org/recall-{name}" for name in
                    ("calibrate", "delete", "nowledge", "opendal", "powercontext", "publish", "r2", "reflect")}
        expected["probe"] = "recall-org/extensions"
        expected["recap"] = "recall-org/recap"
        expected["team"] = "recall-org/team"
        self.assertEqual(REGISTRY, expected)
        self.assertEqual(self.catalog["schema"], 1)
        self.assertEqual(set(self.catalog["extensions"]), set(expected))
        historical = copy.deepcopy(self.catalog)
        for record in historical["extensions"].values():
            record["versions"] = {
                version: value for version, value in record["versions"].items()
                if all(asset["url"].startswith("https://github.com/samzong/Recall/releases/download/")
                       for asset in value["targets"].values())
            }
        historical["extensions"] = {name: record for name, record in historical["extensions"].items()
                                    if record["versions"]}
        self.assertEqual(sum(len(record["versions"]) for record in historical["extensions"].values()), 19)
        self.assertEqual(hashlib.sha256(json.dumps(historical, sort_keys=True).encode()).hexdigest(),
                         "09c2fa65523a1602455956657188f5e7470da0768a4190b2a20d4ca22e7145dc")

    def test_stable_tag_policy(self):
        for name in REGISTRY:
            self.assertEqual(sync.release_identity(REGISTRY, name, f"recall-{name}-v1.2.3")[1], "1.2.3")
            if name != "probe":
                self.assertEqual(sync.release_identity(REGISTRY, name, "v1.2.3")[1], "1.2.3")
        for name, tag in (("unknown", "v1.2.3"), ("probe", "v1.2.3"),
                          ("probe", "recall-probe-v01.2.3"), ("probe", "recall-probe-v1.2.3-rc.1"),
                          ("r2", "v1.2.3+build"), ("r2", "v1.2.3\n"),
                          ("r2", "v1.2.3-rc.0"), ("r2", "v1.2.3;echo bad")):
            with self.subTest(name=name, tag=tag), self.assertRaises(ValueError):
                sync.release_identity(REGISTRY, name, tag)
        self.assertEqual(sync.release_identity(REGISTRY, "probe", "recall-probe-v1.2.3-rc.1", stable=False)[1],
                         "1.2.3-rc.1")

    def test_manifest_contract(self):
        manifest = {"name": "probe", "version": "0.1.2", "protocol": 2, "min_recall": "1.0.0-rc.1"}
        for field, value in (("name", "r2"), ("version", "0.1.3"), ("protocol", True),
                             ("protocol", 0), ("min_recall", "1.0"), ("min_recall", "1.0.0-rc.01"),
                             ("transport_version", True), ("transport_version", 0),
                             ("transport_version", 0x100000000),
                             ("capabilities", None), ("capabilities", []),
                             ("capabilities", {"": 1}), ("capabilities", {"Bad": 1}),
                             ("capabilities", {"1abc": 1}), ("capabilities", {"a_b-c": 1}),
                             ("capabilities", {"a" * 65: 1}),
                             ("capabilities", {"session_trash": True}),
                             ("capabilities", {"session_trash": 0}),
                             ("capabilities", {"session_trash": -1}),
                             ("capabilities", {"session_trash": 0x100000000})):
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                sync.manifest_metadata({**manifest, field: value}, "probe", "0.1.2")
        self.assertEqual(sync.manifest_metadata({**manifest, "transport_version": 0xFFFFFFFF}, "probe", "0.1.2")
                         ["transport_version"], 0xFFFFFFFF)
        self.assertNotIn("capabilities", sync.manifest_metadata({**manifest, "capabilities": {}}, "probe", "0.1.2"))
        self.assertEqual(
            sync.manifest_metadata(
                {**manifest, "capabilities": {"session_trash": 1, "future_slot": 0xFFFFFFFF}},
                "probe",
                "0.1.2",
            )["capabilities"],
            {"session_trash": 1, "future_slot": 0xFFFFFFFF},
        )

    def test_catalog_preserves_description_and_is_idempotent(self):
        self.catalog["extensions"]["probe"]["versions"] = {}
        description = self.catalog["extensions"]["probe"]["description"]
        candidate = entry()
        self.assertTrue(sync.update_catalog(self.catalog, REGISTRY, "probe", "recall-probe-v0.1.2", candidate))
        snapshot = copy.deepcopy(self.catalog)
        self.assertFalse(sync.update_catalog(self.catalog, REGISTRY, "probe", "recall-probe-v0.1.2", candidate))
        self.assertEqual(self.catalog, snapshot)
        self.assertEqual(self.catalog["extensions"]["probe"]["description"], description)

    def test_conflicting_existing_digest_fails_cli_without_writes(self):
        self.catalog["extensions"]["probe"]["versions"] = {}
        candidate = entry()
        sync.update_catalog(self.catalog, REGISTRY, "probe", "recall-probe-v0.1.2", candidate)
        candidate = copy.deepcopy(candidate)
        candidate["targets"][sync.TARGETS[0]]["sha256"] = "b" * 64
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "registry.json").write_text(json.dumps(REGISTRY))
            catalog_bytes = json.dumps(self.catalog).encode()
            (root / "catalog.json").write_bytes(catalog_bytes)
            (root / "entry.json").write_text(json.dumps(candidate))
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts/catalog_sync.py"), "apply", "--extension", "probe",
                 "--tag", "recall-probe-v0.1.2", "--entry", str(root / "entry.json")],
                cwd=root, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertEqual((root / "catalog.json").read_bytes(), catalog_bytes)

    def test_conflicting_metadata_and_invalid_entries_fail(self):
        self.catalog["extensions"]["probe"]["versions"] = {}
        candidate = entry()
        sync.update_catalog(self.catalog, REGISTRY, "probe", "recall-probe-v0.1.2", candidate)
        for field, value in (("protocol", 3), ("min_recall", "1.0.0"), ("transport_version", 1),
                             ("capabilities", {"session_trash": 1})):
            with self.subTest(field=field), self.assertRaises(ValueError):
                sync.update_catalog(self.catalog, REGISTRY, "probe", "recall-probe-v0.1.2", {**candidate, field: value})
        with self.assertRaises(ValueError):
            sync.validate_entry({**candidate, "capabilities": {}}, REGISTRY, "probe", "recall-probe-v0.1.2")
        for mutate in (lambda value: value["targets"].pop(sync.REQUIRED_TARGETS[0]),
                       lambda value: value["targets"].update({"riscv64-unknown-linux-gnu": {"url": "https://example.com/x", "sha256": "a" * 64}}),
                       lambda value: value["targets"][sync.REQUIRED_TARGETS[0]].update(url="https://example.com/bad"),
                       lambda value: value["targets"][sync.REQUIRED_TARGETS[0]].update(sha256="bad")):
            invalid = copy.deepcopy(candidate)
            mutate(invalid)
            with self.assertRaises(ValueError):
                sync.validate_entry(invalid, REGISTRY, "probe", "recall-probe-v0.1.2")
        for description in (None, "", " "):
            self.catalog["extensions"]["probe"]["description"] = description
            with self.assertRaises(ValueError):
                sync.update_catalog(self.catalog, REGISTRY, "probe", "recall-probe-v0.1.2", candidate)

    def test_downloaded_bytes_determine_all_digests(self):
        manifest = {"name": "probe", "version": "0.1.2", "protocol": 2, "min_recall": "0.4.0"}
        urls = [sync.asset_url(REGISTRY["probe"], "probe", "recall-probe-v0.1.2", "0.1.2", target)
                for target in sync.ALL_TARGETS]
        with patch.object(sync, "download", side_effect=lambda url: url.encode()) as download, \
             patch.object(sync, "archive_manifest", return_value=manifest):
            candidate = sync.prepare_entry(REGISTRY, "probe", "recall-probe-v0.1.2")
        self.assertEqual([call.args[0] for call in download.call_args_list], urls)
        for target, url in zip(sync.ALL_TARGETS, urls):
            self.assertEqual(candidate["targets"][target]["url"], url)
            self.assertEqual(candidate["targets"][target]["sha256"], hashlib.sha256(url.encode()).hexdigest())
        self.assertEqual(sync.validate_entry(candidate, REGISTRY, "probe", "recall-probe-v0.1.2"), "0.1.2")

    def test_optional_linux_arm64_target_tolerates_404_and_fails_closed_on_other_errors(self):
        manifest = {"name": "delete", "version": "0.1.0", "protocol": 2, "min_recall": "1.1.0-rc.2"}
        optional_url = sync.asset_url(
            REGISTRY["delete"], "delete", "v0.1.0", "0.1.0", "aarch64-unknown-linux-gnu"
        )

        def download_404(url):
            if url == optional_url:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))
            return url.encode()

        with patch.object(sync, "download", side_effect=download_404), \
             patch.object(sync, "archive_manifest", return_value=manifest):
            four_target = sync.prepare_entry(REGISTRY, "delete", "v0.1.0")
        self.assertEqual(set(four_target["targets"]), set(sync.REQUIRED_TARGETS))
        self.assertEqual(sync.validate_entry(four_target, REGISTRY, "delete", "v0.1.0"), "0.1.0")

        def download_500(url):
            if url == optional_url:
                raise urllib.error.HTTPError(url, 500, "Server Error", {}, io.BytesIO(b""))
            return url.encode()

        with patch.object(sync, "download", side_effect=download_500), \
             patch.object(sync, "archive_manifest", return_value=manifest):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                sync.prepare_entry(REGISTRY, "delete", "v0.1.0")
        self.assertEqual(ctx.exception.code, 500)
        ctx.exception.close()

    def test_unsafe_archive_members_are_rejected(self):
        for name, kind in (("../recall-probe", tarfile.REGTYPE), ("/recall-probe", tarfile.REGTYPE),
                           ("a\\recall-probe", tarfile.REGTYPE), ("recall-probe", tarfile.SYMTYPE),
                           ("recall-probe", tarfile.LNKTYPE), ("recall-probe", tarfile.FIFOTYPE)):
            member = tarfile.TarInfo(name)
            member.type = kind
            member.linkname = "/bin/sh"
            with self.subTest(name=name, kind=kind), self.assertRaises(ValueError):
                sync.archive_manifest(archive_bytes([(member, b"")]), "probe")

    def test_archive_runs_manifest_without_inherited_credentials(self):
        body = b'#!/bin/sh\ntest -z "$GH_TOKEN$GITHUB_TOKEN" || exit 9\nprintf \'{"name":"probe","version":"0.1.2","protocol":2,"min_recall":"0.4.0"}\\n\'\n'
        member = tarfile.TarInfo("recall-probe")
        member.size = len(body)
        with patch.dict(os.environ, {"GH_TOKEN": "test-only", "GITHUB_TOKEN": "test-only"}):
            result = sync.archive_manifest(archive_bytes([(member, body)]), "probe")
        self.assertEqual(result["name"], "probe")

    def test_capabilities_round_trip_through_prepare_and_apply(self):
        self.catalog["extensions"]["delete"]["versions"] = {}
        manifest = {
            "name": "delete",
            "version": "0.2.0",
            "protocol": 2,
            "min_recall": "1.2.0",
            "capabilities": {"session_trash": 1},
        }
        with patch.object(sync, "download", side_effect=lambda url: url.encode()), \
             patch.object(sync, "archive_manifest", return_value=manifest):
            prepared = sync.prepare_entry(REGISTRY, "delete", "v0.2.0")
        self.assertEqual(prepared["capabilities"], {"session_trash": 1})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "registry.json").write_text(json.dumps(REGISTRY))
            (root / "catalog.json").write_text(json.dumps(self.catalog))
            (root / "entry.json").write_text(json.dumps(prepared, indent=2, sort_keys=True) + "\n")
            first = subprocess.run(
                [sys.executable, str(ROOT / "scripts/catalog_sync.py"), "apply", "--extension", "delete",
                 "--tag", "v0.2.0", "--entry", str(root / "entry.json")],
                cwd=root, capture_output=True, text=True,
            )
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            self.assertIn("Catalog updated", first.stdout)
            updated = json.loads((root / "catalog.json").read_text())
            self.assertEqual(
                updated["extensions"]["delete"]["versions"]["0.2.0"]["capabilities"],
                {"session_trash": 1},
            )
            self.assertNotIn(
                "capabilities",
                next(iter(updated["extensions"]["probe"]["versions"].values())),
            )
            second = subprocess.run(
                [sys.executable, str(ROOT / "scripts/catalog_sync.py"), "apply", "--extension", "delete",
                 "--tag", "v0.2.0", "--entry", str(root / "entry.json")],
                cwd=root, capture_output=True, text=True,
            )
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertIn("Catalog entry is unchanged", second.stdout)


if __name__ == "__main__":
    unittest.main()
