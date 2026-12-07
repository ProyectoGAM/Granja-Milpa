#!/usr/bin/env python3
"""Read-only inventory and HTTP checks on an operator-authorized GAM host."""
import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=20, check=False)


def revision(path):
    args = ("git", "--no-optional-locks", "-C", str(path))
    sha = run(*args, "rev-parse", "--verify", "HEAD")
    status = run(*args, "status", "--porcelain=v1", "--untracked-files=all")
    return {"sha": sha.stdout.strip() if not sha.returncode else None,
            "state": "unknown" if status.returncode else "modified" if status.stdout else "clean"}


def probe(url, resolve=None):
    allow = {"location", "strict-transport-security", "content-security-policy", "x-frame-options",
             "x-content-type-options", "referrer-policy", "permissions-policy"}
    flags = ["--resolve", resolve] if resolve else []
    response = run("curl", "-q", "--noproxy", "*", "--max-time", "10", "--silent", "--head", *flags, url)
    status, headers = None, {}
    for line in response.stdout.splitlines():
        if line.startswith("HTTP/"):
            status = int(line.split()[1])
        key, _, value = line.partition(":")
        key, value = key.lower(), value.strip()
        if key in allow:
            if key == "location":
                parts = urlsplit(value)
                value = urlunsplit((parts.scheme, parts.hostname or "", parts.path, "", ""))
            headers[key] = value
    return {"status": status, "headers": headers, "curl_exit": response.returncode}


def collect(repo, domain, expected):
    items, seen = [], set()
    listed = run("docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=gam-prod")
    if listed.returncode:
        raise SystemExit("Cannot list gam-prod containers; check Docker read permissions.")
    for container in listed.stdout.splitlines():
        result = run("docker", "inspect", "--format",
                     '{{json (index .Config.Labels "com.docker.compose.service")}} {{json .Name}} '
                     '{{json .Config.Image}} {{json .Image}} {{json .State.Status}} '
                     '{{json .State.ExitCode}} {{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}}',
                     container)
        if result.returncode:
            raise SystemExit("Container inventory changed during inspection; repeat the readback.")
        decoder = json.JSONDecoder()
        values, data = [], result.stdout.strip()
        while data:
            value, end = decoder.raw_decode(data)
            values.append(value)
            data = data[end:].lstrip()
        service, name, tag, identity, state, exit_code, health = values
        digests = run("docker", "image", "inspect", "--format", "{{json .RepoDigests}}", identity)
        version = run("docker", "exec", container, "nginx", "-v") if service == "nginx" and state == "running" else None
        if state == "running" or (service == "app-init" and state == "exited" and exit_code == 0):
            seen.add(service)
        items.append({"service": service, "container": name.removeprefix("/"), "id": identity, "tag": tag,
                      "repo_digests": (json.loads(digests.stdout) or []) if not digests.returncode else None,
                      "state": state, "exit_code": exit_code, "health": health,
                      "matches_manifest": (expected.get(service, {}).get("id") == identity
                                           if expected is not None else None),
                      "nginx_version": version.stderr.strip() if version and version.returncode == 0 else None})
    base = f"https://{domain}"
    return {
        "date_utc": datetime.now(timezone.utc).isoformat(),
        "revisions": {"infrastructure": revision(repo), "backend": revision(repo / "GAM-Backend"),
                      "frontend": revision(repo / "GAM-Frontend")},
        "project": "gam-prod", "containers": items,
        "missing_expected_services": sorted(set(expected) - seen) if expected is not None else None,
        "public": {url: probe(url) for url in (f"http://{domain}/", base + "/", base + "/healthz", base + "/api/v1/health")},
        "local_origin": {base + path: probe(base + path, f"{domain}:443:127.0.0.1")
                         for path in ("/", "/healthz", "/api/v1/health")},
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", type=Path, help="Deployed repository (VPS_DEPLOY_DIR)")
    parser.add_argument("domain", choices=("app.huevosdesanjose.uy", "gam.gyabisito.dev"))
    parser.add_argument("--manifest", type=Path, help="production-images.json from a successful scan")
    arguments = parser.parse_args()
    manifest = json.loads(arguments.manifest.read_text()) if arguments.manifest else None
    print(json.dumps(collect(arguments.repository, arguments.domain, manifest), indent=2))
