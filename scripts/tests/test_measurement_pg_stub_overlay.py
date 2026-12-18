#!/usr/bin/env python3
"""D-129 측정 overlay 가 payment 의 PG 호출을 클러스터 안 stub 으로 돌리는지 (docs/plans/D-129.md §검증 방법 P6).

override 가 빠지면 k8s 프로파일 기본값(실제 Toss)으로 간다. 그 결과는 실패처럼 보이지 않는다 — 실제 Toss 가 e2e-* 키를
4xx 로 거절해 모든 승인이 FAILED 로 깔끔하게 닫힌다. 그래서 렌더 단계에서 막는다.

    python3 -B scripts/tests/test_measurement_pg_stub_overlay.py
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
KUBECTL = shutil.which("kubectl")
OVERLAYS = ("k8s/overlays/gke-d129-payment",)
STUB_URL = "http://pg-stub:8080/v1"
REAL_PG_HOST = "api.tosspayments.com"


def render_dir(path):
    return subprocess.run([KUBECTL, "kustomize", str(path)], capture_output=True, text=True, check=True,
                          env={**os.environ, "KUBECONFIG": os.devnull}).stdout


def problems(rendered):
    """렌더 결과가 stub 측정 계약을 어기는 곳. 빈 목록이면 통과다."""
    docs = {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(rendered) if d}
    found = []
    config = docs.get(("ConfigMap", "payment-service-config"), {}).get("data", {})
    if config.get("TOSS_BASE_URL") != STUB_URL:
        found.append("payment-service-config.TOSS_BASE_URL = %r (기대 %s)" % (config.get("TOSS_BASE_URL"), STUB_URL))
    if REAL_PG_HOST in rendered:
        found.append("렌더에 실제 PG 주소(%s)가 있다" % REAL_PG_HOST)
    stub = docs.get(("Deployment", "pg-stub"))
    if stub is None:
        found.append("pg-stub Deployment 없음")
    else:
        spec = stub["spec"]
        if spec.get("replicas") != 1:
            found.append("pg-stub replicas %r — 호출 기록이 메모리라 1 이어야 한다" % spec.get("replicas"))
        labels = spec["template"]["metadata"].get("labels", {})
        if labels.get("app.kubernetes.io/component") == "backend":
            found.append("pg-stub 에 component=backend — NetworkPolicy 가 payment 의 접근을 막는다")
        if spec["template"]["spec"].get("enableServiceLinks") is not False:
            found.append("pg-stub enableServiceLinks 가 false 가 아니다 — 서비스 링크 PG_STUB_PORT 가 stub 의 포트 설정을 덮는다")
        image = spec["template"]["spec"]["containers"][0]["image"]
        if "pg-stub" not in image:
            found.append("pg-stub 이미지 %r" % image)
    service = docs.get(("Service", "pg-stub"))
    if service is None or service["spec"]["ports"][0].get("port") != 8080:
        found.append("pg-stub Service(8080) 없음")
    return found


@unittest.skipIf(KUBECTL is None, "kubectl 없음")
class MeasurementOverlayTest(unittest.TestCase):
    def test_overlays_route_payment_to_stub(self):
        for overlay in OVERLAYS:
            with self.subTest(overlay=overlay):
                self.assertEqual(problems(render_dir(ROOT / overlay)), [])

    def test_overlay_without_component_is_caught(self):
        # 음성 대조: 같은 부모에서 component 만 뺀 overlay 는 실패해야 한다. 이게 통과하면 위 시험은 아무것도 보지 않는다.
        with tempfile.TemporaryDirectory() as raw:
            # kustomize 는 심볼릭 링크를 풀어 상대 경로를 따진다(macOS 의 /var → /private/var). 같은 기준으로 계산한다.
            d = Path(raw).resolve()
            parent = os.path.relpath(ROOT.resolve() / "k8s/overlays/gke-d078-contention", d)
            Path(d, "kustomization.yml").write_text(
                "apiVersion: kustomize.config.k8s.io/v1beta1\nkind: Kustomization\nresources:\n  - %s\n" % parent,
                encoding="utf-8")
            found = problems(render_dir(d))
        self.assertTrue(any("TOSS_BASE_URL" in f for f in found), found)
        self.assertTrue(any("pg-stub Deployment 없음" in f for f in found), found)

    def test_service_links_are_caught(self):
        # 음성 대조: 서비스 링크를 켠 렌더는 실패해야 한다(2026-12-18 세션에서 stub 이 PG_STUB_PORT 로 기동에 실패했다).
        rendered = render_dir(ROOT / OVERLAYS[0]).replace("enableServiceLinks: false", "enableServiceLinks: true")
        found = problems(rendered)
        self.assertTrue(any("enableServiceLinks" in f for f in found), found)

    def test_real_pg_host_is_caught(self):
        rendered = render_dir(ROOT / OVERLAYS[0]).replace(STUB_URL, "https://%s/v1" % REAL_PG_HOST)
        found = problems(rendered)
        self.assertTrue(any("실제 PG 주소" in f for f in found), found)


if __name__ == "__main__":
    unittest.main()
