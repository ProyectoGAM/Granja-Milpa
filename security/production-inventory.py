import json
import re
import subprocess
import sys


def inventory(model):
    entries = {}
    for name, service in model["services"].items():
        ref = service.get("image")
        replicas = service.get("scale", service.get("deploy", {}).get("replicas"))
        if not ref and replicas == 0 and service.get("build"):
            continue  # Contexto de build, ningún contenedor ni imagen de runtime.
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name) or not re.fullmatch(r"[a-zA-Z0-9_./:@-]+", ref or ""):
            raise ValueError("Production service needs an explicit image reference")
        entries[name] = {"reference": ref, "build": bool(service.get("build"))}
    if not entries:
        raise ValueError("Empty production inventory")
    return entries


def distinct(entries):
    refs = {}
    for name, entry in entries.items():
        ref = entry["reference"]
        if ref not in refs or (entry["build"] and not entries[refs[ref]]["build"]):
            refs[ref] = name
    return refs


def resolve(entries):
    inspected = {}
    for ref in distinct(entries):
        image_id, digests = subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}} {{json .RepoDigests}}", ref],
            text=True,
        ).split(maxsplit=1)
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", image_id):
            raise ValueError("Invalid image ID")
        inspected[ref] = {"id": image_id, "repo_digests": json.loads(digests) or []}
    return {name: entry | inspected[entry["reference"]] for name, entry in entries.items()}


def pin(manifest):
    if not manifest:
        raise ValueError("Empty scanned manifest")
    services = {}
    for name, entry in manifest.items():
        identity = entry["id"]
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name) or not re.fullmatch(r"sha256:[a-f0-9]{64}", identity):
            raise ValueError("Invalid service or scanned image ID")
        services[name] = {"image": identity, "pull_policy": "never"}
    return {"services": services}


def verify_pin(manifest, model):
    services = model["services"]
    actual = {name: {"image": entry["reference"], "pull_policy": services[name].get("pull_policy")}
              for name, entry in inventory(model).items()}
    if actual != pin(manifest)["services"]:
        raise ValueError("Resolved Compose images differ from the scanned IDs")


def read_containers(ids):
    formatter = ('[{{json (index .Config.Labels "com.docker.compose.service")}},{{json .Image}},'
                 '{{json .State.Status}},{{.State.ExitCode}},'
                 '{{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}}]')
    if not ids or any(not re.fullmatch(r"[a-f0-9]{12,64}", item) for item in ids):
        raise ValueError("Missing or invalid Compose container IDs")
    lines = subprocess.check_output(["docker", "inspect", "--type", "container", "--format", formatter, *ids],
                                    text=True).splitlines()
    return [dict(zip(("service", "id", "status", "exit", "health"), json.loads(line), strict=True)) for line in lines]


def verify_running(manifest, containers):
    services = set()
    for item in containers:
        name = item["service"]
        if item["id"] != manifest.get(name, {}).get("id"):
            raise ValueError(f"Active image mismatch: {name}")
        if name == "app-init":
            if item["status"] != "exited" or item["exit"] != 0:
                raise ValueError("app-init did not complete")
        elif item["status"] != "running" or item.get("health") not in (None, "healthy"):
            raise ValueError(f"Service is not ready: {name}")
        services.add(name)
    if services != manifest.keys():
        raise ValueError("Missing deployed services")


if __name__ == "__main__":
    action = sys.argv[1]
    if action == "containers":
        print(json.dumps(read_containers(sys.stdin.read().split()), indent=2))
        sys.exit(0)
    data = json.load(sys.stdin)
    if action == "plan":
        print(json.dumps(inventory(data), indent=2))
    elif action == "resolve":
        print(json.dumps(resolve(data), indent=2))
    elif action == "build-list":
        for ref, name in distinct(data).items():
            print(name, ref, "build" if data[name]["build"] else "pull", sep="\t")
    elif action == "pin":
        print(json.dumps(pin(data), indent=2))
    elif action in {"verify-pin", "verify-running"}:
        with open(sys.argv[2], encoding="utf-8") as file:
            manifest = json.load(file)
        (verify_pin if action == "verify-pin" else verify_running)(manifest, data)
    else:
        sys.exit("Expected plan, resolve, build-list, pin, verify-pin, containers or verify-running")
