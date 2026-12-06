import json
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from test_policy import policy

root = Path(__file__).resolve().parents[1]
inventory = runpy.run_path(str(root / "production-inventory.py"))["inventory"]
export = runpy.run_path(str(root / "export-artifacts.py"))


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
            self.assertTrue(list(policy.production_findings(directory))[0]["blocking"])
            payload["Metadata"]["ImageID"] = "sha256:" + "0" * 64
            report.write_text(json.dumps(payload))
            with self.assertRaises(ValueError):
                list(policy.production_findings(directory))
            scanned.pop("nginx")
            (directory / "production-images.json").write_text(json.dumps(scanned))
            with self.assertRaises(ValueError):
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
