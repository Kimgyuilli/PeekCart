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
# D-129 의 pg-stub 배치는 D-129 세션 전에 그 계획서 §5 에서 정한다. 그때 EXPECTED 로 옮긴다.
UNDECIDED = {"k8s/overlays/gke-d129-payment": {"pg-stub"}}
OVERLAYS = ("k8s/overlays/gke-d078-contention", "k8s/overlays/gke-d129-payment")


def render_dir(path):
    return subprocess.run([KUBECTL, "kustomize", str(path)], capture_output=True, text=True, check=True,
                          env={**os.environ, "KUBECONFIG": os.devnull}).stdout


def problems(rendered, undecided=frozenset()):
    """렌더 결과가 역할 배치 계약을 어기는 곳. 빈 목록이면 통과다."""
    found = []
    seen = set()
    for doc in yaml.safe_load_all(rendered):
        if not doc or doc.get("kind") != "Deployment":
            continue
        name = doc["metadata"]["name"]
        seen.add(name)
        role = (doc["spec"]["template"]["spec"].get("nodeSelector") or {}).get(ROLE)
        if name in undecided:
            continue
        if name not in EXPECTED:
            found.append("%s: 역할이 정해지지 않은 Deployment" % name)
        elif role != EXPECTED[name]:
            found.append("%s: 선택자 %s = %r (기대 %s)" % (name, ROLE, role, EXPECTED[name]))
    found += ["%s: Deployment 가 렌더에 없다" % name for name in sorted(set(EXPECTED) - seen)]
    return found


class RolePlacementTest(unittest.TestCase):
    @unittest.skipIf(KUBECTL is None, "kubectl 없음")
    def test_overlays_pin_every_deployment(self):
        for overlay in OVERLAYS:
            with self.subTest(overlay=overlay):
                self.assertEqual(problems(render_dir(ROOT / overlay), UNDECIDED.get(overlay, set())), [])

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


if __name__ == "__main__":
    unittest.main()
