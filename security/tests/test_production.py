from hashlib import sha256
from io import BytesIO
import json
import runpy
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_policy import policy

root = Path(__file__).resolve().parents[1]
production = runpy.run_path(str(root / "production-inventory.py"))
inventory = production["inventory"]
export = runpy.run_path(str(root / "export-artifacts.py"))



def digest(data):
    return "sha256:" + sha256(data).hexdigest()


def save_fixture(path, mode, *, wrong_layers=False, wrong_config=False, competing=False):
    index_type = "application/vnd.oci.image.index.v1+json"
    manifest_type = "application/vnd.oci.image.manifest.v1+json"
    blobs = {}

    def blob(data, media_type):
        identity = digest(data)
        blobs["blobs/sha256/" + identity[7:]] = data
        return {"digest": identity, "size": len(data), "mediaType": media_type}

    def encode(data):
        return json.dumps(data).encode()

    layer = b"the uncompressed layer tar"
    config = encode({"os": "linux", "architecture": "amd64", "rootfs": {"type": "layers", "diff_ids": [digest(layer)]}})
    observed = {"Id": digest(config), "Os": "linux", "Architecture": "amd64", "RootFS": {"Layers": [digest(layer)]}}
    if mode == "classic":
        config_path, layer_path = observed["Id"][7:] + ".json", "layer/layer.tar"
        blobs[config_path] = config
        blobs[layer_path] = b"other bytes" if wrong_layers else layer
    else:
        cfg = blob(config, "application/vnd.oci.image.config.v1+json")
        lay = blob(layer, "application/vnd.oci.image.layer.v1.tar")
        desc = blob(encode({"schemaVersion": 2, "mediaType": manifest_type, "config": cfg, "layers": [lay]}), manifest_type)
        if mode == "index":
            descriptors = [desc]
            if competing:
                alternate = blob(encode(json.loads(config) | {"config": {"Env": ["Fixture=competing"]}}), cfg["mediaType"])
                descriptors.append(blob(encode({"schemaVersion": 2, "config": alternate, "layers": [lay]}), manifest_type))
            desc = blob(encode({"schemaVersion": 2, "mediaType": index_type, "manifests": descriptors}), index_type)
        observed["Id"] = desc["digest"]
        blobs["index.json"] = encode({"schemaVersion": 2, "manifests": [desc]})
        config_path, layer_path = ("blobs/sha256/" + d["digest"][7:] for d in (cfg, lay))
        if wrong_layers:
            blobs[layer_path] = b"other bytes"
        if wrong_config:
            config_path = "substituted.json"
            blobs[config_path] = encode(json.loads(config) | {"config": {"Env": ["Fixture=mismatch"]}})
    blobs["manifest.json"] = encode([{"Config": config_path, "Layers": [layer_path], "RepoTags": []}])
    with tarfile.open(path, "w") as archive:
        for name, data in blobs.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, BytesIO(data))
    return observed, digest(config)


class ProductionCoverageTest(unittest.TestCase):
    def test_omits_only_unreferenced_build_context(self):
        model = {"services": {"frontend-build": {"scale": 0, "build": {"context": "."}},
                              "nginx": {"image": "gam-nginx:test", "build": {"context": "."}}}}
        self.assertEqual(set(inventory(model)), {"nginx"})
        model["services"]["new-runtime"] = {"build": {"context": "."}}
        with self.assertRaises(ValueError):
            inventory(model)

    def test_requires_exact_id_for_every_production_image(self):
        image_id = "sha256:" + "a" * 64
        with TemporaryDirectory() as root:
            directory = Path(root)
            expected = {"api": {"reference": "gam-api:test"}, "nginx": {"reference": "gam-nginx:test"}}
            scanned = {name: entry | {"id": image_id, "repo_digests": []} for name, entry in expected.items()}
            (directory / "production-expected.json").write_text(json.dumps(expected))
            (directory / "production-images.json").write_text(json.dumps(scanned))
            report = directory / f"image-prod-{image_id[7:]}.json"
            with self.assertRaises(FileNotFoundError):
                list(policy.production_findings(directory))
            payload = {"Metadata": {"ImageID": image_id}, "Results": [
                {"Class": "os-pkgs", "Packages": [{"Name": "fixture"}], "Vulnerabilities": [
                    {"VulnerabilityID": "FIXTURE", "PkgName": "fixture", "InstalledVersion": "1", "Severity": "HIGH"}
                ]}
            ]}
            report.write_text(json.dumps(payload))
            (directory / f"production-image-{image_id[7:]}.json").write_text(json.dumps({
                "docker_id": image_id, "config_id": image_id, "archive_sha256": "sha256:" + "b" * 64
            }))
            self.assertTrue(list(policy.production_findings(directory))[0]["blocking"])
            payload["Metadata"]["ImageID"] = "sha256:" + "0" * 64
            report.write_text(json.dumps(payload))
            with self.assertRaises(ValueError):
                list(policy.production_findings(directory))
            scanned.pop("nginx")
            (directory / "production-images.json").write_text(json.dumps(scanned))
            with self.assertRaises(ValueError):
                list(policy.production_findings(directory))

    def test_archive_binds_classic_id_and_oci_manifest_or_index_to_trivy_config(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "image.tar"
            for mode in ("classic", "manifest", "index"):
                with self.subTest(mode=mode):
                    observed, config_id = save_fixture(archive, mode)
                    proof = production["archive_identity"](archive, observed)
                    self.assertEqual(proof["docker_id"], observed["Id"])
                    self.assertEqual(proof["config_id"], config_id)
                    self.assertEqual(proof["archive_sha256"], digest(archive.read_bytes()))

    def test_archive_rejects_a_real_wrong_image_or_changed_payload(self):
        with TemporaryDirectory() as directory:
            archive = Path(directory) / "image.tar"
            for mode in ("classic", "manifest", "index"):
                with self.subTest(mode=mode):
                    observed, _ = save_fixture(archive, mode)
                    with self.assertRaises(ValueError):
                        production["archive_identity"](archive, observed | {"Id": "sha256:" + "f" * 64})
                    observed, _ = save_fixture(archive, mode, wrong_layers=True)
                    with self.assertRaises(ValueError):
                        production["archive_identity"](archive, observed)
            for option in ("wrong_config", "competing"):
                observed, _ = save_fixture(archive, "index", **{option: True})
                with self.assertRaises(ValueError):
                    production["archive_identity"](archive, observed)

    def test_oci_policy_uses_only_the_verified_exported_config(self):
        with TemporaryDirectory() as directory:
            directory = Path(directory)
            archive = directory / "image.tar"
            observed, config_id = save_fixture(archive, "index")
            image_id = observed["Id"]
            expected = {"api": {"reference": "gam-api:test"}}
            (directory / "production-expected.json").write_text(json.dumps(expected))
            (directory / "production-images.json").write_text(json.dumps({"api": expected["api"] | {"id": image_id}}))
            report = directory / f"image-prod-{image_id[7:]}.json"
            evidence = directory / f"production-image-{image_id[7:]}.json"
            payload = {"Metadata": {"ImageID": config_id}, "Results": [
                {"Class": "os-pkgs", "Packages": [{"Name": "fixture"}], "Vulnerabilities": [
                    {"VulnerabilityID": "FIXTURE", "PkgName": "fixture", "InstalledVersion": "1", "Severity": "CRITICAL"}
                ]}
            ]}
            report.write_text(json.dumps(payload))
            evidence.write_text(json.dumps(production["archive_identity"](archive, observed)))
            self.assertTrue(list(policy.production_findings(directory))[0]["blocking"])
            payload["Metadata"]["ImageID"] = image_id
            report.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "Trivy report image ID mismatch"):
                list(policy.production_findings(directory))
            evidence.unlink()
            with self.assertRaises(FileNotFoundError):
                list(policy.production_findings(directory))

    def test_export_preserves_findings_without_payloads(self):
        marker = "TEST_REDACTION_MARKER"
        sast = export["semgrep"]({"results": [{"check_id": "rule", "path": "src/file.ts",
                                               "extra": {"severity": "ERROR", "lines": marker}}]})
        trivy = export["trivy"]({"Metadata": {"ImageID": "image-id", "ImageConfig": {"Env": [marker]}},
                                  "Results": [{"Vulnerabilities": [{"VulnerabilityID": "CVE-example"}]}]})
        zap = export["zap"]({"site": [{"@name": "http://web:8080", "alerts": [
            {"pluginid": "10010", "instances": [{"uri": f"http://web:8080/health?secret={marker}",
                                                "evidence": marker}]}
        ]}]})
        self.assertNotIn(marker, json.dumps((sast, trivy, zap)))
        self.assertEqual(sast["results"][0]["check_id"], "rule")
        self.assertEqual(trivy["Results"][0]["Vulnerabilities"][0]["VulnerabilityID"], "CVE-example")
        self.assertEqual(zap["site"][0]["alerts"][0]["instances"][0]["uri"], "http://web:8080/health")
