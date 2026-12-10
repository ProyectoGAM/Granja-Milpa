import json
import os
import shutil
import subprocess
import runpy
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from test_policy import policy


edge = runpy.run_path(str(Path(__file__).resolve().parents[1] / "check-development-edge.py"))
inventory = runpy.run_path(str(Path(__file__).resolve().parents[1] / "production-inventory.py"))
IMAGE = "sha256:" + "a" * 64
SHA = "a" * 40


class ReleaseGateTest(unittest.TestCase):
    def test_compose_pin_and_readback_use_ids_not_tags(self):
        manifest = {"nginx": {"reference": "gam-nginx:release", "id": IMAGE}}
        override = inventory["pin"](manifest)
        self.assertEqual(override, {"services": {"nginx": {"image": IMAGE, "pull_policy": "never"}}})
        inventory["verify_pin"](manifest, override)
        with self.assertRaises(ValueError):
            inventory["verify_pin"](manifest, {"services": {"nginx": {"image": "gam-nginx:release"}}})
        with self.assertRaises(ValueError):
            inventory["verify_running"](manifest, [{"service": "nginx", "id": "sha256:" + "b" * 64,
                                                    "status": "running", "exit": 0}])

    @unittest.skipUnless(shutil.which("docker"), "Docker Compose is required")
    def test_development_compose_is_isolated_and_joins_edge(self):
        root = Path(__file__).resolve().parents[2]
        env = os.environ | {"RELEASE_SHA": "test", "APP_KEY": "test", "DB_PASSWORD": "test",
                            "GAM_REDIS_PASSWORD": "test", "IDENTITY_PIN_PEPPER": "test", "EDGE_NETWORK": "fixture-edge",
                            "DEMO_DB_RESET_ENABLED": "false"}
        result = subprocess.run(["docker", "compose", "--env-file", ".env.example", "-f", "compose.prod.yaml",
                                 "-f", "compose.deployment-development.yaml", "config", "--format", "json"],
                                cwd=root, env=env, capture_output=True, text=True, check=True)
        model = json.loads(result.stdout)
        self.assertEqual(model["name"], "gam-development")
        self.assertEqual(model["services"]["api"]["environment"]["DEMO_DB_RESET_ENABLED"], "true")
        self.assertFalse(model["services"]["nginx"].get("ports"))
        self.assertIn("gam_web", model["services"]["nginx"]["networks"]["edge"]["aliases"])
        self.assertEqual(model["networks"]["edge"]["name"], "fixture-edge")
        self.assertTrue(model["networks"]["edge"]["external"])
        self.assertEqual(model["networks"]["backend"]["name"], "gam_development_backend")

    def test_development_edge_rejects_foreign_alias_but_allows_own_service(self):
        def container(project, service, alias):
            return {"Config": {"Labels": {"com.docker.compose.project": project, "com.docker.compose.service": service}},
                    "NetworkSettings": {"Networks": {"edge": {"Aliases": [alias]}}}}
        self.assertFalse(edge["conflicting_alias"]([container("gam-development", "nginx", "gam_web")], "edge"))
        self.assertFalse(edge["conflicting_alias"]([container("other", "web", "unrelated")], "edge"))
        self.assertTrue(edge["conflicting_alias"]([container("gam-prod", "web", "gam_web")], "edge"))

    def test_pre_up_high_is_strict_even_when_an_exception_exists(self):
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "revisions.txt").write_text("Granja-Milpa fixture\n")
            (work / "production-expected.json").write_text(json.dumps({"nginx": {"reference": "nginx:release"}}))
            (work / "production-images.json").write_text(json.dumps({"nginx": {"reference": "nginx:release", "id": IMAGE}}))
            (work / f"production-image-{IMAGE[7:]}.json").write_text(json.dumps({
                "docker_id": IMAGE, "config_id": IMAGE, "archive_sha256": "sha256:" + "b" * 64,
            }))
            (work / f"image-prod-{IMAGE[7:]}.json").write_text(json.dumps({
                "Metadata": {"ImageID": IMAGE}, "Results": [{"Class": "os-pkgs", "Packages": [{"Name": "fixture"}],
                    "Vulnerabilities": [{"VulnerabilityID": "FIXTURE", "PkgName": "fixture",
                                         "InstalledVersion": "1", "Severity": "HIGH"}]}],
            }))
            with patch.object(policy, "apply_exceptions", lambda entries: entries[0].update(blocking=False)):
                self.assertEqual(policy.evaluate(work, "both", 0, "images"), 10)

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "Uses a Linux Bash fixture")
    def test_deploy_never_promotes_on_gate_failures(self):
        for script, scenario, stage in ((script, scenario, stage)
                for script in ("deploy-release.sh", "deploy-development.sh")
                for scenario, stage in (("missing", "submodules"), ("high", "scan"), ("sanitize", "sanitize"),
                                        ("mismatch", "pin"), ("ok", "complete"))):
            with self.subTest(script=script, scenario=scenario), TemporaryDirectory() as tmp:
                root = Path(tmp)
                candidate = root / "candidate"
                security = candidate / "security"
                security.mkdir(parents=True)
                for name in (script, "production-inventory.py", "export-artifacts.py", "check-development-edge.py"):
                    shutil.copy(Path(__file__).resolve().parents[1] / name, security / name)
                live = root / "live"
                live.mkdir()
                (live / (".env.development" if script == "deploy-development.sh" else ".env.production")).touch()
                if script == "deploy-development.sh":
                    nginx = live / "docker/nginx"
                    nginx.mkdir(parents=True)
                    for name in ("development.conf.template", "development-laravel.conf"):
                        (nginx / name).touch(mode=0o600)
                    openapi = live / "GAM-Backend/contracts/openapi"
                    openapi.mkdir(parents=True, mode=0o700)
                    (openapi / "schema.yaml").touch(mode=0o600)
                fixture = root / "fixture"
                fixture.mkdir()
                for name in ("git", "docker"):
                    path = fixture / name
                    path.write_text("#!/usr/bin/env python3\n" + FAKE_COMMANDS)
                    path.chmod(0o755)
                (security / "run.sh").write_text(FAKE_SCAN)
                env = os.environ | {"PATH": f"{fixture}:{os.environ['PATH']}", "TRACE": str(root / "trace"),
                                    "SCENARIO": scenario, "SHA": SHA, "IMAGE": IMAGE}
                result = subprocess.run(["bash", str(security / script), str(live), SHA, "1-1"],
                                        env=env, capture_output=True, timeout=20)
                self.assertEqual(result.returncode == 0, scenario == "ok", result.stderr.decode())
                self.assertNotIn(b"synthetic_dotenv_value", result.stderr)
                if script == "deploy-development.sh" and scenario == "ok":
                    for path in (nginx / "development.conf.template", nginx / "development-laravel.conf", openapi / "schema.yaml"):
                        self.assertTrue(path.stat().st_mode & 0o004, str(path))
                    self.assertTrue(openapi.stat().st_mode & 0o001)
                trace = (root / "trace").read_text()
                self.assertEqual(" switch --detach " in trace, scenario == "ok", trace)
                self.assertEqual(" up -d --no-build --pull never " in trace, scenario == "ok", trace)
                archive = live / ".security-reports" / "deploy-1-1.tar.gz"
                self.assertEqual(result.stdout, archive.read_bytes())
                with tarfile.open(archive) as proof:
                    status = json.load(proof.extractfile("deployment-status.json"))
                    self.assertEqual(status["stage"], stage)
                    self.assertNotIn("compose-pinned.json", proof.getnames())
                    if scenario == "high":
                        vuln = json.load(proof.extractfile(f"artifacts/image-prod-{IMAGE[7:]}.json"))
                        self.assertNotIn("ImageConfig", vuln["Metadata"])
                        self.assertEqual(status["exit_code"], 10)


FAKE_COMMANDS = '''
import json, os, pathlib, sys
tool = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
scenario, image, sha = (os.environ[key] for key in ("SCENARIO", "IMAGE", "SHA"))
with open(os.environ["TRACE"], "a") as f:
    f.write(tool + " " + " ".join(args) + "\\n")
if tool == "git":
    repo = pathlib.Path.cwd()
    if args[:1] == ["-C"]:
        repo, args = pathlib.Path(args[1]), args[2:]
    if args[0] == "ls-tree":
        print(f"160000 commit {sha}\\t{args[-1]}")
    elif args[0] == "rev-parse":
        print(repo if args[-1] == "--show-toplevel" else "false" if args[-1] == "--is-shallow-repository" else sha)
    elif args[0] == "merge-base" and scenario == "missing" and repo.name == "GAM-Frontend":
        sys.exit(1)
elif args[:2] == ["network", "inspect"]:
    print(json.dumps([{"Containers": {}}]))
elif args[:2] == ["image", "inspect"]:
    print(("sha256:" + "b" * 64 if scenario == "mismatch" else image) + " []")
elif args[0] == "inspect":
    print(json.dumps(["nginx", image, "running", 0, "healthy"]))
elif "config" in args:
    print("synthetic_dotenv_value", file=sys.stderr)
    if any(arg.endswith("compose-pinned.json") for arg in args):
        print(pathlib.Path(next(arg for arg in args if arg.endswith("compose-pinned.json"))).read_text())
    else:
        print(json.dumps({"services": {"nginx": {"image": "gam-nginx:release"}}, "networks": {"edge": {"name": "edge"}}}))
elif "ps" in args:
    print("b" * 64)
'''

FAKE_SCAN = '''#!/usr/bin/env bash
set -eu
dir=".security-reports/scan.deploy-$GAM_SECURITY_DEPLOY_TOKEN"
mkdir -p "$dir"
python3 -c 'import json,os; print(json.dumps({"nginx":{"reference":"gam-nginx:release","build":False,"id":os.environ["IMAGE"],"repo_digests":[]}}, indent=2))' > "$dir/production-images.json"
name="$dir/image-prod-${IMAGE#sha256:}.json"
if [[ "$SCENARIO" == high ]]; then
    printf '{"Metadata":{"ImageConfig":{"Env":["synthetic_secret"]}},"Results":[]}\\n' > "$name"
    exit 10
elif [[ "$SCENARIO" == sanitize ]]; then
    printf '{' > "$name"
fi
'''
