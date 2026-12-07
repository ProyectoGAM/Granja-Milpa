import hashlib
import json
import re
import subprocess
import sys
import tarfile
from pathlib import PurePosixPath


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


def stream_digest(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return "sha256:" + digest.hexdigest()


def blob_name(digest):
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise ValueError("Invalid archive digest")
    return "blobs/sha256/" + digest[7:]


def archive_identity(path, observed):
    docker_id = observed["Id"]
    blob_name(docker_id)
    with open(path, "rb") as raw, tarfile.open(fileobj=raw, mode="r:") as archive:
        members = {}
        for member in archive:
            if member.name in members:
                raise ValueError("Duplicate archive member")
            members[member.name] = member

        def read_member(name):
            path = PurePosixPath(name)
            member = members.get(name)
            if (path.is_absolute() or ".." in path.parts or path.as_posix() != name or "\\" in name
                    or member is None or not member.isfile()):
                raise ValueError("Invalid or missing archive member")
            return archive.extractfile(member)

        def read_json(name, descriptor=None):
            with read_member(name) as stream:
                if members[name].size > 16 * 1024 * 1024:
                    raise ValueError("Oversized archive metadata")
                data = stream.read()
            if descriptor is not None:
                if len(data) != descriptor["size"] or "sha256:" + hashlib.sha256(data).hexdigest() != descriptor["digest"]:
                    raise ValueError("Archive descriptor digest or size mismatch")
            return json.loads(data)

        legacy = read_json("manifest.json")
        if not isinstance(legacy, list) or len(legacy) != 1:
            raise ValueError("Expected one image in the Docker archive")

        config_path, layers = legacy[0]["Config"], legacy[0]["Layers"]
        with read_member(config_path) as stream:
            config_id = stream_digest(stream)
        config = read_json(config_path)
        diffs = config["rootfs"]["diff_ids"]
        platform = observed["Os"], observed["Architecture"]
        if ((config["os"], config["architecture"]) != platform
                or diffs != (observed["RootFS"]["Layers"] or []) or len(layers) != len(diffs)):
            raise ValueError("Archive platform or root filesystem differs from Docker inspect")

        proof = {"docker_id": docker_id, "config_id": config_id}
        if docker_id == config_id:
            # Classic Docker saves uncompressed layer tar files.
            for layer, expected in zip(layers, diffs, strict=True):
                with read_member(layer) as stream:
                    if stream_digest(stream) != expected:
                        raise ValueError("Classic archive layer digest mismatch")
        else:
            indexes = {"application/vnd.oci.image.index.v1+json",
                       "application/vnd.docker.distribution.manifest.list.v2+json"}
            manifests = {"application/vnd.oci.image.manifest.v1+json",
                         "application/vnd.docker.distribution.manifest.v2+json"}

            def matching_manifests(descriptor, depth=0):
                # ponytail: support bounded nesting; unknown/future export shapes fail closed.
                if depth > 8:
                    raise ValueError("Archive OCI index nesting exceeds limit")
                name = blob_name(descriptor["digest"])
                if name not in members and depth:
                    return  # Docker can omit a platform which is not available locally.
                doc = read_json(name, descriptor)
                kind = descriptor["mediaType"]
                if doc["schemaVersion"] != 2:
                    raise ValueError("Unsupported archive OCI schema")
                if kind in indexes:
                    for child in doc["manifests"]:
                        yield from matching_manifests(child, depth + 1)
                elif kind in manifests:
                    target = descriptor.get("platform", {})
                    if target and (target.get("os"), target.get("architecture")) != platform:
                        return  # Other platforms and unknown/unknown attestations are not the runtime.
                    cfg = doc["config"]
                    cfg_digest = cfg["digest"]
                    if cfg_digest != config_id:
                        alternate = read_json(blob_name(cfg_digest), cfg)
                        if (alternate.get("os"), alternate.get("architecture")) == platform:
                            raise ValueError("OCI archive contains another image for the inspected platform")
                        return
                    if (cfg["size"] != members[config_path].size
                            or [blob_name(layer["digest"]) for layer in doc["layers"]] != layers):
                        raise ValueError("OCI manifest and Docker archive select different image content")
                    yield descriptor["digest"], doc["layers"]

            roots = [item for item in read_json("index.json")["manifests"] if item["digest"] == docker_id]
            matches = list(matching_manifests(roots[0])) if len(roots) == 1 else []
            if len(matches) != 1:
                raise ValueError("Docker ID does not identify one scanned OCI image")
            proof["manifest_id"], descriptors = matches[0]
            for name, descriptor in zip(layers, descriptors, strict=True):
                with read_member(name) as stream:
                    if members[name].size != descriptor["size"] or stream_digest(stream) != descriptor["digest"]:
                        raise ValueError("OCI archive layer digest or size mismatch")

        raw.seek(0)
        return proof | {"archive_sha256": stream_digest(raw)}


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
    if action == "archive":
        image_id, path = sys.argv[2:]
        try:
            blob_name(image_id)
            observed, = json.loads(subprocess.check_output(["docker", "image", "inspect", image_id]))
            if observed["Id"] != image_id:
                raise ValueError("Docker did not resolve the exact requested image ID")
            print(json.dumps(archive_identity(path, observed), indent=2))
        except (OSError, subprocess.CalledProcessError, tarfile.TarError, ValueError, KeyError, TypeError, AttributeError) as exc:
            print(f"Invalid production image archive: {type(exc).__name__}: {exc}", file=sys.stderr)
            sys.exit(20)
        sys.exit(0)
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
