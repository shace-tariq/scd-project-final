"""Generate the Kubernetes manifests for every module from one table, so they all follow the same rules.

python scripts/gen_k8s.py          # write k8s/apps/*.yaml
python scripts/gen_k8s.py --check  # CI: fail if a manifest is out of date

Every Deployment gets: non-root, no privilege escalation, read-only root filesystem (with a /tmp emptyDir),
readiness (/ready) and liveness (/health) probes, requests and limits, Prometheus scrape annotations and
a RollingUpdate that keeps capacity. Images are written as REGISTRY/<name>:TAG; kustomization.yaml maps
them to Docker Hub and Jenkins sets the tag to the commit SHA.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
NS = "idea-validator"

SMALL = {"requests": {"cpu": "50m", "memory": "128Mi"}, "limits": {"cpu": "500m", "memory": "256Mi"}}
MEDIUM = {"requests": {"cpu": "100m", "memory": "192Mi"}, "limits": {"cpu": "1", "memory": "512Mi"}}
EMBED = {"requests": {"cpu": "100m", "memory": "512Mi"}, "limits": {"cpu": "1500m", "memory": "1280Mi"}}

DB_URL = {"name": "DATABASE_URL", "valueFrom": {"secretKeyRef": {"name": "db-secret", "key": "DATABASE_URL"}}}

# module, replicas, resources, extra env, extra spec
APPS: dict[str, dict[str, Any]] = {
    "gateway": {
        "module": "M1/M2",
        "replicas": 2,
        "res": MEDIUM,
        "env": [
            DB_URL,
            {"name": "JWT_SECRET", "valueFrom": {"secretKeyRef": {"name": "app-secret", "key": "JWT_SECRET"}}},
        ],
    },
    "orchestrator": {
        "module": "M3",
        "replicas": 1,
        "res": MEDIUM,
        "config": ("budgets-config", "/app/config/budgets.yaml", "budgets.yaml"),
        "note": "Runs live in memory, so one replica (see docs/decisions/0003).",
    },
    "scouts": {"module": "M4", "replicas": 1, "res": SMALL},
    "tools": {
        "module": "M5",
        "replicas": 1,
        "res": SMALL,
        "env": [
            {
                "name": "GITHUB_TOKEN",
                "valueFrom": {"secretKeyRef": {"name": "llm-secret", "key": "GITHUB_TOKEN", "optional": True}},
            },
            {
                "name": "UPSTREAM_LLM_API_KEY",
                "valueFrom": {"secretKeyRef": {"name": "llm-secret", "key": "API_KEY", "optional": True}},
            },
        ],
        "config": ("tools-config", "/app/config/tools.yaml", "tools.yaml"),
        "note": "The only pod with internet egress (NetworkPolicy allow-tools-internet).",
    },
    "kb": {"module": "M6", "replicas": 1, "res": EMBED, "env": [DB_URL], "slow": True, "rw_root": True},
    "analyst": {"module": "M7", "replicas": 1, "res": EMBED, "env": [DB_URL], "slow": True, "rw_root": True},
    "ideation": {"module": "M8", "replicas": 1, "res": SMALL},
    "validators": {"module": "M9", "replicas": 1, "res": SMALL},
    "scorer": {"module": "M10", "replicas": 1, "res": SMALL},
    "verdict": {
        "module": "M11",
        "replicas": 2,
        "res": SMALL,
        "config": ("verdict-config", "/app/config/verdict.yaml", "verdict.yaml"),
    },
    "critic": {"module": "M12", "replicas": 1, "res": SMALL},
    "agentops": {
        "module": "M13",
        "replicas": 1,
        "res": SMALL,
        "pvc": ("agentops-traces", "/data/traces", "1Gi"),
        "strategy": "Recreate",
    },
}


def deployment(name: str, spec: dict[str, Any]) -> list[dict[str, Any]]:
    env = [{"name": "SERVICE_NAME", "value": name}, *spec.get("env", [])]
    mounts: list[dict[str, Any]] = [{"name": "tmp", "mountPath": "/tmp"}]
    volumes: list[dict[str, Any]] = [{"name": "tmp", "emptyDir": {"sizeLimit": "256Mi"}}]
    if "config" in spec:
        cm, path, key = spec["config"]
        mounts.append({"name": "config", "mountPath": path, "subPath": key, "readOnly": True})
        volumes.append({"name": "config", "configMap": {"name": cm}})
    docs: list[dict[str, Any]] = []
    if "pvc" in spec:
        pvc, path, size = spec["pvc"]
        mounts.append({"name": "data", "mountPath": path})
        volumes.append({"name": "data", "persistentVolumeClaim": {"claimName": pvc}})
        docs.append(
            {
                "apiVersion": "v1",
                "kind": "PersistentVolumeClaim",
                "metadata": {"name": pvc, "namespace": NS},
                "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": size}}},
            }
        )
    slow = spec.get("slow", False)
    container = {
        "name": name,
        "image": f"REGISTRY/{name}:TAG",
        "imagePullPolicy": "IfNotPresent",
        "ports": [{"name": "http", "containerPort": 8000}],
        "envFrom": [{"configMapRef": {"name": "app-config"}}],
        "env": env,
        "volumeMounts": mounts,
        "startupProbe": {
            "httpGet": {"path": "/health", "port": "http"},
            "periodSeconds": 5,
            "failureThreshold": 60 if slow else 24,
        },
        "readinessProbe": {
            "httpGet": {"path": "/ready", "port": "http"},
            "periodSeconds": 10,
            "timeoutSeconds": 3,
            "failureThreshold": 3,
        },
        "livenessProbe": {
            "httpGet": {"path": "/health", "port": "http"},
            "periodSeconds": 20,
            "timeoutSeconds": 3,
            "failureThreshold": 3,
        },
        "resources": spec["res"],
        "securityContext": {
            "allowPrivilegeEscalation": False,
            # The embedding library may write lock files next to the baked models, so those pods keep a writable root.
            "readOnlyRootFilesystem": not spec.get("rw_root"),
            "capabilities": {"drop": ["ALL"]},
        },
    }
    strategy: dict[str, Any] = (
        {"type": "Recreate"}
        if spec.get("strategy") == "Recreate"
        else {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}}
    )
    labels = {"app": name, "part-of": "idea-validator", "module": spec["module"].replace("/", "-")}
    dep = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": name, "namespace": NS, "labels": labels},
        "spec": {
            "replicas": spec["replicas"],
            "revisionHistoryLimit": 5,
            "strategy": strategy,
            "selector": {"matchLabels": {"app": name}},
            "template": {
                "metadata": {
                    "labels": labels,
                    "annotations": {
                        "prometheus.io/scrape": "true",
                        "prometheus.io/port": "8000",
                        "prometheus.io/path": "/metrics",
                    },
                },
                "spec": {
                    "automountServiceAccountToken": False,
                    "securityContext": {
                        "runAsNonRoot": True,
                        "runAsUser": 10001,
                        "fsGroup": 10001,
                        "seccompProfile": {"type": "RuntimeDefault"},
                    },
                    "containers": [container],
                    "volumes": volumes,
                },
            },
        },
    }
    svc = {
        "apiVersion": "v1",
        "kind": "Service",
        "metadata": {"name": name, "namespace": NS, "labels": labels},
        "spec": {"selector": {"app": name}, "ports": [{"name": "http", "port": 8000, "targetPort": "http"}]},
    }
    return [*docs, dep, svc]


def render(name: str, spec: dict[str, Any]) -> str:
    head = f"# {spec['module']} {name}. GENERATED by scripts/gen_k8s.py - edit the generator, not this file.\n"
    if spec.get("note"):
        head += f"# {spec['note']}\n"
    return head + yaml.safe_dump_all(deployment(name, spec), sort_keys=False, width=120)


def targets() -> dict[Path, str]:
    return {ROOT / f"k8s/apps/{n}.yaml": render(n, s) for n, s in APPS.items()}


def main() -> int:
    check = "--check" in sys.argv
    stale = []
    (ROOT / "k8s/apps").mkdir(parents=True, exist_ok=True)
    for path, text in targets().items():
        if check:
            if not path.exists() or path.read_text() != text:
                stale.append(str(path.relative_to(ROOT)))
        else:
            path.write_text(text)
    if stale:
        print("out of date, run python scripts/gen_k8s.py:", *stale, sep="\n  ")
        return 1
    print("k8s/apps", "up to date" if check else "written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
