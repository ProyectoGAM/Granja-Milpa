import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path


def evaluate(directory, component, operational, mode="code"):
    findings = []
    errors = []
    versions = {}
    components = ("backend", "frontend") if component == "both" else (component,)

    def read(name, parser):
        try:
            payload = json.loads((directory / f"{name}.json").read_text())
            if name.startswith("sast-") and payload.get("version"):
                versions["semgrep"] = payload["version"]
            elif name.startswith(("sca-", "image-")) and payload.get("Trivy", {}).get("Version"):
                versions["trivy"] = payload["Trivy"]["Version"]
            elif name == "zap" and payload.get("@version"):
                versions["zap"] = payload["@version"]
            findings.extend(parser(payload))
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            errors.append(f"{name}: {type(exc).__name__}")

    for target in components if mode != "images" else ():
        read(f"sast-{target}", lambda report: sast(report))
        locks = ("composer", "npm-backend") if target == "backend" else ("npm-frontend",)
        for lock in locks:
            production = set()
            read(f"sca-{lock}-prod", lambda report: sca(report, lock, production, False))
            read(f"sca-{lock}-dev", lambda report: sca(report, lock, production, True))

    if mode in {"all", "images"}:
        try:
            findings.extend(production_findings(directory, versions))
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            errors.append(f"production coverage: {type(exc).__name__}: {exc}")

    if mode == "all":
        for target in ("backend", "frontend", "postgres", "redis", "swagger", "gateway"):
            read(f"image-{target}", lambda report: image(report, target))
        read("http-auth", authenticated_http)
        read("http", http)
        if not any(item["tool"] == "http" and item["blocking"] for item in findings):
            read("zap", zap)

    if (directory / "errors.log").is_file():
        errors.extend((directory / "errors.log").read_text().splitlines())
    if mode != "images":
        try:
            apply_exceptions(findings)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"exceptions.json: {type(exc).__name__}")
    result = 20 if errors or operational else 10 if any(item["blocking"] for item in findings) else 0
    summary = {
        "result": result,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "platform": "linux/amd64",
        "versions": versions,
        "revisions": (directory / "revisions.txt").read_text().splitlines(),
        "errors": errors,
        "findings": findings,
    }
    inventory = directory / "images.txt"
    if inventory.is_file():
        summary["images"] = [dict(zip(("component", "reference", "id"), row.split(), strict=True))
                             for row in inventory.read_text().splitlines()]
    db_metadata = directory / "trivy-db-meta.json"
    if db_metadata.is_file() and db_metadata.stat().st_size:
        try:
            summary["trivy_db_updated_at"] = json.loads(db_metadata.read_text())["UpdatedAt"]
        except (OSError, ValueError, KeyError):
            pass
    (directory / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    lines = [f"# Seguridad GAM\n\nResultado: {result}\n", *summary["revisions"]]
    lines.extend(f"- Error: {item}" for item in errors)
    lines.extend(f"- {item['tool']} {item['severity']} {item['id']} · {item['target']}" for item in findings)
    (directory / "summary.md").write_text("\n".join(lines) + "\n")
    return result


def sast(report):
    if report["errors"] or not report["paths"]["scanned"]:
        raise ValueError("incomplete scan")
    for item in report["results"]:
        severity = item["extra"]["severity"]
        yield dict(tool="semgrep", id=item["check_id"], severity=severity,
                   target=item["path"].removeprefix("/input/"), line=item["start"]["line"], blocking=severity == "ERROR")


def sca(report, lock, production, dev):
    expected = "composer.lock" if lock == "composer" else "package-lock.json"
    tables = [entry for entry in report["Results"] if Path(entry["Target"]).name == expected]
    if not any(entry.get("Packages") for entry in tables):
        raise ValueError("missing inventory")
    for table in tables:
        for item in table.get("Vulnerabilities") or []:
            key = (item["VulnerabilityID"], item["PkgName"], item["InstalledVersion"])
            if dev and key in production:
                continue
            if not dev:
                production.add(key)
            severity = item["Severity"]
            yield dict(tool="trivy", id=key[0], package=key[1], version=key[2], severity=severity,
                       target=lock, scope="dev" if dev else "prod",
                       blocking=severity == "CRITICAL" or (not dev and severity == "HIGH"))


def image(report, target):
    if not any(entry.get("Class") == "os-pkgs" and entry.get("Packages") for entry in report["Results"]):
        raise ValueError("missing OS inventory")
    for table in report["Results"]:
        for item in table.get("Vulnerabilities") or []:
            severity = item["Severity"]
            yield dict(tool="trivy-image", id=item["VulnerabilityID"], target=target,
                       package=item["PkgName"], version=item["InstalledVersion"], severity=severity,
                       blocking=severity in {"HIGH", "CRITICAL"})


def production_findings(directory, versions=None):
    expected = json.loads((directory / "production-expected.json").read_text())
    actual = json.loads((directory / "production-images.json").read_text())
    if not expected or expected.keys() != actual.keys():
        raise ValueError("Production service inventories differ")
    scanned = set()
    for service, planned in expected.items():
        entry = actual[service]
        identity = entry["id"]
        if entry["reference"] != planned["reference"] or not re.fullmatch(r"sha256:[a-f0-9]{64}", identity):
            raise ValueError(f"Production image identity mismatch: {service}")
        if identity in scanned:
            continue
        path = directory / f"image-prod-{identity[7:]}.json"
        if not path.is_file():
            raise FileNotFoundError(f"Production image not scanned: {service} ({identity})")
        report = json.loads(path.read_text())
        proof = json.loads((directory / f"production-image-{identity[7:]}.json").read_text())
        digest = r"sha256:[a-f0-9]{64}"
        if (proof["docker_id"] != identity or not re.fullmatch(digest, proof["config_id"])
                or not re.fullmatch(digest, proof["archive_sha256"])
                or (proof["config_id"] != identity and not re.fullmatch(digest, proof.get("manifest_id", "")))):
            raise ValueError(f"Production archive identity mismatch: {service} ({identity})")
        if report["Metadata"]["ImageID"] != proof["config_id"]:
            raise ValueError(f"Trivy report image ID mismatch: {service} ({identity})")
        if versions is not None and report.get("Trivy", {}).get("Version"):
            versions["trivy"] = report["Trivy"]["Version"]
        yield from image(report, entry["reference"])
        scanned.add(identity)


def http(results):
    expected = {"/", "/auth", "/api/v1/health", "/api/v1/me", "/sanctum/csrf-cookie"}
    if {entry["path"] for entry in results} != expected:
        raise ValueError("missing HTTP coverage")
    for entry in results:
        if not entry["passed"]:
            yield dict(tool="http", id="response-contract", target=entry["path"], severity="HIGH", blocking=True)


def authenticated_http(results):
    expected = {"inicio PIN compartido", "lista de unidades autorizadas", "unidad ajena", "inventario de unidad ajena", "PIN sin contexto de sesión", "clientes sin credenciales", "credenciales inválidas", "inicio de sesión", "perfil autenticado", "clientes sin permiso", "cierre de sesión", "sesión revocada", "inicio de administrador", "clientes con permiso", "cliente inválido", "clientes tras validación", "alta de cliente", "ajuste financiero", "reintento idempotente", "conflicto de versión financiera", "consulta de cuenta", "consulta de movimientos", "consulta de repartos actuales", "reparto inválido", "consulta tras reparto inválido", "sesión revocada /api/v1/repartos/actuales", "sesión revocada /api/v1/inventory/balances", "cierre de administrador"}
    if {entry["name"] for entry in results} != expected:
        raise ValueError("missing authenticated HTTP coverage")
    for entry in results:
        if not entry["passed"]:
            yield dict(tool="http", id="authenticated-contract", target=entry["name"], severity="HIGH", blocking=True)


def zap(report):
    for site in report["site"]:
        for alert in site["alerts"]:
            risk = int(alert["riskcode"])
            yield dict(tool="zap", id=alert["pluginid"], target="gam-local", severity=str(risk), blocking=risk >= 3)


def apply_exceptions(findings):
    path = Path(__file__).with_name("exceptions.json")
    entries = json.loads(path.read_text())
    today = datetime.now(timezone.utc).date()
    keys_by_tool = {
        "semgrep": ("tool", "id", "target", "line"),
        "trivy": ("tool", "id", "target", "package", "version", "scope"),
        "trivy-image": ("tool", "id", "target", "package", "version"),
        "zap": ("tool", "id", "target"),
    }
    for entry in entries:
        fields = keys_by_tool[entry["tool"]]
        until = date.fromisoformat(entry["expires"])
        opened = date.fromisoformat(entry["approved_on"])
        if not 0 < (until - opened).days <= 30 or opened > today:
            raise ValueError("invalid exception period")
        for key in (*fields, "issue", "approver", "reason", "compensating_control"):
            if not entry[key] or "*" in str(entry[key]):
                raise ValueError("invalid exception field")
        if until <= today:
            continue
        for finding in findings:
            if all(finding.get(key) == entry[key] for key in fields):
                finding["exception"] = {"issue": entry["issue"], "expires": entry["expires"]}
                finding["blocking"] = False


if __name__ == "__main__":
    sys.exit(evaluate(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3]), *sys.argv[4:]))
