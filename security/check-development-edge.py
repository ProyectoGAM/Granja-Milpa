#!/usr/bin/env python3
"""Reject ambiguous DNS before connecting the development Nginx to the shared edge."""
import json
import subprocess
import sys


def conflicting_alias(containers, network):
    for container in containers:
        settings = container.get("NetworkSettings", {}).get("Networks", {}).get(network, {})
        if "gam_web" not in (settings.get("Aliases") or []):
            continue
        labels = container.get("Config", {}).get("Labels") or {}
        if labels.get("com.docker.compose.project") != "gam-development" or labels.get("com.docker.compose.service") != "nginx":
            return True
    return False


def main():
    network = json.load(sys.stdin)["networks"]["edge"]["name"]
    data = json.loads(subprocess.check_output(["docker", "network", "inspect", network]))[0]
    ids = list((data.get("Containers") or {}).keys())
    containers = json.loads(subprocess.check_output(["docker", "inspect", *ids])) if ids else []
    if conflicting_alias(containers, network):
        raise ValueError("La red compartida ya tiene otro contenedor con el alias gam_web; desconectarlo antes del despliegue.")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, subprocess.CalledProcessError) as error:
        print(f"No se pudo verificar la red de desarrollo: {error}", file=sys.stderr)
        sys.exit(1)
