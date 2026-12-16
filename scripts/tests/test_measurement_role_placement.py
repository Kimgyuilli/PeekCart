#!/usr/bin/env python3
"""측정 overlay 가 Pod 를 역할별 노드에 고정하는지 (docs/plans/D-128.md §4.3, components/role-placement).

배치를 스케줄러에 맡기면 요청값만 보고 한 노드에 몰 수 있다. 2026-12-15 세션에서 한 노드가 포화해 목표 부하가 들어가지
않았다. 선택자가 빠진 Deployment 는 아무 노드에나 앉으므로 렌더 단계에서 막는다.

    python3 -B scripts/tests/test_measurement_role_placement.py
"""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
KUBECTL = shutil.which("kubectl")
ROLE = "peekcart.io/role"
EXPECTED = {
    "mysql": "data", "kafka": "data", "redis": "data",
    "gateway": "sync", "user-service": "sync", "order-service": "sync",
    "product-service": "consumer", "payment-service": "consumer",
}
# overlay 에만 있는 측정 장치. pg-stub 은 측정 격리 노드(monitoring)에 둔다(D-129 §5, D-128 PR-D).
EXTRA = {"k8s/overlays/gke-d129-payment": {"pg-stub": "monitoring"}}
# taint 가 있는 역할. 이 역할의 Pod 는 toleration 이 없으면 Pending 이다.
TAINTED = {"monitoring"}
OVERLAYS = ("k8s/overlays/gke-d078-contention", "k8s/overlays/gke-d129-payment")


def render_dir(path):
    return subprocess.run([KUBECTL, "kustomize", str(path)], capture_output=True, text=True, check=True,
                          env={**os.environ, "KUBECONFIG": os.devnull}).stdout


def problems(rendered, extra=None):
    """렌더 결과가 역할 배치 계약을 어기는 곳. 빈 목록이면 통과다. extra 는 그 overlay 에만 있는 Deployment 의 역할이다."""
    expected = {**EXPECTED, **(extra or {})}
    found = []
    seen = set()
    for doc in yaml.safe_load_all(rendered):
        if not doc or doc.get("kind") != "Deployment":
            continue
        name = doc["metadata"]["name"]
        seen.add(name)
        pod = doc["spec"]["template"]["spec"]
        role = (pod.get("nodeSelector") or {}).get(ROLE)
        if name not in expected:
            found.append("%s: 역할이 정해지지 않은 Deployment" % name)
        elif role != expected[name]:
            found.append("%s: 선택자 %s = %r (기대 %s)" % (name, ROLE, role, expected[name]))
        elif role in TAINTED and not any(t.get("key") == ROLE and t.get("value") == role and t.get("effect") == "NoSchedule"
                                         for t in pod.get("tolerations") or []):
            found.append("%s: %s 노드의 taint 를 견디는 toleration 이 없다" % (name, role))
    found += ["%s: Deployment 가 렌더에 없다" % name for name in sorted(set(expected) - seen)]
    return found


class RolePlacementTest(unittest.TestCase):
    @unittest.skipIf(KUBECTL is None, "kubectl 없음")
    def test_overlays_pin_every_deployment(self):
        for overlay in OVERLAYS:
            with self.subTest(overlay=overlay):
                self.assertEqual(problems(render_dir(ROOT / overlay), EXTRA.get(overlay)), [])

    def test_missing_or_wrong_selector_is_found(self):
        def deployment(name, role=None):
            spec = {"nodeSelector": {ROLE: role}} if role else {}
            return {"kind": "Deployment", "metadata": {"name": name}, "spec": {"template": {"spec": spec}}}
        docs = [deployment(name, role) for name, role in EXPECTED.items()]
        self.assertEqual(problems(yaml.safe_dump_all(docs)), [])
        docs[3] = deployment("gateway")                       # 선택자 빠짐
        docs[6] = deployment("product-service", "sync")       # 역할 틀림
        docs.append(deployment("pg-stub"))                    # 정하지 않은 Deployment
        self.assertEqual(problems(yaml.safe_dump_all(docs[1:])), [
            "gateway: 선택자 peekcart.io/role = None (기대 sync)",
            "product-service: 선택자 peekcart.io/role = 'sync' (기대 consumer)",
            "pg-stub: 역할이 정해지지 않은 Deployment",
            "mysql: Deployment 가 렌더에 없다",
        ])

    def test_monitoring_role_needs_toleration(self):
        stub = {"kind": "Deployment", "metadata": {"name": "pg-stub"},
                "spec": {"template": {"spec": {"nodeSelector": {ROLE: "monitoring"}}}}}
        others = [{"kind": "Deployment", "metadata": {"name": name},
                   "spec": {"template": {"spec": {"nodeSelector": {ROLE: role}}}}} for name, role in EXPECTED.items()]
        extra = {"pg-stub": "monitoring"}
        self.assertEqual(problems(yaml.safe_dump_all(others + [stub]), extra),
                         ["pg-stub: monitoring 노드의 taint 를 견디는 toleration 이 없다"])
        stub["spec"]["template"]["spec"]["tolerations"] = [
            {"key": ROLE, "operator": "Equal", "value": "monitoring", "effect": "NoSchedule"}]
        self.assertEqual(problems(yaml.safe_dump_all(others + [stub]), extra), [])


if __name__ == "__main__":
    unittest.main()
