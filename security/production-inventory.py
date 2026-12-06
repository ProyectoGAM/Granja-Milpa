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


if __name__ == "__main__":
    action = sys.argv[1]
    data = json.load(sys.stdin)
    if action == "plan":
        print(json.dumps(inventory(data), indent=2))
    elif action == "resolve":
        print(json.dumps(resolve(data), indent=2))
    elif action == "build-list":
        for ref, name in distinct(data).items():
            print(name, ref, "build" if data[name]["build"] else "pull", sep="\t")
    else:
        sys.exit("Expected plan, resolve or build-list")
