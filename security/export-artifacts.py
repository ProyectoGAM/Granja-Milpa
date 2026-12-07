"""Export tool-format JSON without code fragments, request data or image environment."""
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit


def fields(item, *keys):
    return {key: item[key] for key in keys if key in item}


def semgrep(report):
    clean = fields(report, "version", "paths")
    clean["paths"] = fields(report.get("paths", {}), "scanned")
    clean["errors"] = [fields(item, "code", "level", "type", "path") for item in report.get("errors", [])]
    clean["results"] = [
        fields(item, "check_id", "path", "start", "end") | {
            "extra": fields(item["extra"], "severity", "engine_kind", "validation_state"),
        }
        for item in report["results"]
    ]
    return clean


def trivy(report):
    clean = fields(report, "SchemaVersion", "ReportID", "CreatedAt", "ArtifactName", "ArtifactType", "Trivy")
    clean["Metadata"] = fields(report.get("Metadata", {}), "ImageID", "OS", "RepoDigests", "RepoTags")
    clean["Results"] = [
        fields(result, "Target", "Class", "Type") | {
            "Packages": [fields(package, "ID", "Name", "Version", "Release", "Arch", "SrcName", "SrcVersion",
                                "PkgPath", "Relationship") for package in result.get("Packages") or []],
            "Vulnerabilities": [fields(vuln, "VulnerabilityID", "PkgName", "PkgID", "InstalledVersion",
                                       "FixedVersion", "Status", "Severity", "SeveritySource", "Title", "CweIDs",
                                       "PublishedDate", "LastModifiedDate", "CVSS", "VendorSeverity")
                                for vuln in result.get("Vulnerabilities") or []],
        }
        for result in report.get("Results") or []
    ]
    return clean


def zap(report):
    def uri(value):
        parsed = urlsplit(value)
        return f"http://web:8080{parsed.path}" if parsed.netloc == "web:8080" else "[redacted]"

    clean = fields(report, "@programName", "@version", "@generated")
    clean["site"] = [
        {"@name": uri(site["@name"]), "alerts": [
            fields(alert, "pluginid", "alertRef", "name", "riskcode", "confidence", "riskdesc", "desc", "solution",
                   "count", "cweid", "wascid", "sourceid") | {
                "instances": [
                    fields(instance, "method") | {"uri": uri(instance["uri"])}
                    for instance in alert.get("instances", [])
                ],
            }
            for alert in site.get("alerts", [])
        ]}
        for site in report["site"]
    ]
    return clean


def export(root):
    incomplete = False
    runs = [root] if root.name.startswith("scan.") and root.is_dir() else sorted(root.glob("scan.*"))
    for run in runs:
        target = run / "artifacts"
        target.mkdir(exist_ok=True)
        for path in sorted(run.glob("*.json")):
            name = path.name
            if name.startswith("sast-"):
                sanitizer = semgrep
            elif name.startswith(("sca-", "image-")):
                sanitizer = trivy
            elif name == "zap.json":
                sanitizer = zap
            elif re.fullmatch(r"production-image-[a-f0-9]{64}\.json", name):
                sanitizer = lambda data: {key: data[key] for key in
                                          ("docker_id", "config_id", "archive_sha256", "manifest_id") if key in data}
            elif name in {"production-images.json", "production-expected.json", "trivy-db-meta.json"}:
                sanitizer = lambda data: data
            else:
                continue
            try:
                output = sanitizer(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
                print(f"{path.name}: {type(exc).__name__}", file=sys.stderr)
                incomplete = True
                continue  # Conservar los demás informes; nunca copiar el crudo.
            (target / name).write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 20 if incomplete else 0


if __name__ == "__main__":
    sys.exit(export(Path(sys.argv[1])))
