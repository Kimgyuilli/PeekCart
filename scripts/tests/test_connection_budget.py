#!/usr/bin/env python3
"""MySQL 연결 예산 (ADR-0052 D3, D-128 §5.7).

서비스 Hikari 풀은 고정 크기다(최소 유휴 = 최대). 그래서 overlay 를 올리면 Pod 마다 풀 크기만큼 연결이 열린다. overlay 마다
평시(Deployment 의 최대 Pod 수 × 풀) + 롤링 배포 몫(Deployment 마다 maxSurge 만큼 Pod 가 더 뜬다) + 관리 여유가 MySQL
`--max-connections` 를 넘지 않아야 한다. 넘으면 늦게 뜬 Pod 의 풀이 다 차지 않고, 그 Pod 의 요청과 리스너가 커넥션을 기다린다.

풀 크기는 서비스 base `application.yml` 의 `spring.datasource.hikari.maximum-pool-size`(없으면 Hikari 기본 10)다. 그 값이
리스너 동시성 · 스케줄 풀 · 작업자 · 동기 수요의 합과 같은지는 서비스마다 `ConnectionPoolBudgetIntegrationTest` 가 본다.

overlay 렌더는 실제 kubectl 로 오프라인으로 한다(클러스터에 닿지 않는다).
"""
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
KUBECTL = os.environ.get("REAL_KUBECTL") or shutil.which("kubectl")
# DB 를 쓰는 Deployment 와 그 서비스 모듈. gateway · kafka · redis · pg-stub 은 MySQL 에 연결하지 않는다.
DB_SERVICES = ("user-service", "order-service", "product-service", "payment-service", "notification-service")
HIKARI_DEFAULT = 10
# kubectl exec 로 여는 mysql 클라이언트(측정 하네스 원값 · 초기화 · 운영 조회)의 몫.
ADMIN_RESERVE = 10


def app_overlays():
    """kustomize-namespace-lint.sh 가 렌더하는 앱 overlay 목록."""
    text = (ROOT / "scripts/kustomize-namespace-lint.sh").read_text(encoding="utf-8")
    block = re.search(r"^OVERLAYS=\((.*?)^\)", text, re.M | re.S)
    overlays = re.findall(r'"([^"]+)"', block.group(1)) if block else []
    if not overlays:
        raise AssertionError("kustomize-namespace-lint.sh 의 OVERLAYS 를 읽지 못했다")
    return overlays


def pool_size(service):
    """서비스 base application.yml 의 Hikari 최대 풀. 프로파일 yml 은 연결 정보만 둔다(ADR-0007)."""
    doc = yaml.safe_load((ROOT / service / "src/main/resources/application.yml").read_text(encoding="utf-8"))
    hikari = (((doc or {}).get("spring") or {}).get("datasource") or {}).get("hikari") or {}
    return int(hikari.get("maximum-pool-size", HIKARI_DEFAULT))


def render(overlay):
    out = subprocess.run([KUBECTL, "kustomize", str(ROOT / overlay)], capture_output=True, text=True, check=False)
    if out.returncode != 0:
        raise AssertionError(f"{overlay} 렌더 실패: {out.stderr.strip()}")
    return [doc for doc in yaml.safe_load_all(out.stdout) if doc]


def surge(deployment, pods):
    """롤링 배포 중 더 뜨는 Pod 수. 기본 maxSurge 는 25% 이고 올림이다."""
    strategy = (deployment["spec"].get("strategy") or {})
    if strategy.get("type") == "Recreate":
        return 0
    value = (strategy.get("rollingUpdate") or {}).get("maxSurge", "25%")
    if isinstance(value, str) and value.endswith("%"):
        return math.ceil(pods * int(value[:-1]) / 100)
    return int(value)


def max_connections(docs):
    for doc in docs:
        if doc.get("kind") == "Deployment" and doc["metadata"]["name"] == "mysql":
            for container in doc["spec"]["template"]["spec"]["containers"]:
                for arg in container.get("args") or []:
                    match = re.fullmatch(r"--max-connections=(\d+)", arg)
                    if match:
                        return int(match.group(1))
    return None


def budget(docs, pools):
    """(서비스별 (최대 Pod, 풀, 롤링 몫), 평시 합, 롤링 합)."""
    hpa = {d["spec"]["scaleTargetRef"]["name"]: d["spec"]["maxReplicas"]
           for d in docs if d.get("kind") == "HorizontalPodAutoscaler"}
    rows = {}
    for doc in docs:
        name = doc["metadata"]["name"]
        if doc.get("kind") != "Deployment" or name not in pools:
            continue
        pods = hpa.get(name) or doc["spec"].get("replicas") or 1
        rows[name] = (pods, pools[name], surge(doc, pods) * pools[name])
    steady = sum(pods * pool for pods, pool, _ in rows.values())
    return rows, steady, sum(extra for _, _, extra in rows.values())


class ConnectionBudgetTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        if KUBECTL is None:
            raise unittest.SkipTest("kubectl 이 없다")
        cls.pools = {service: pool_size(service) for service in DB_SERVICES}

    def test_every_overlay_fits_max_connections(self):
        for overlay in app_overlays():
            with self.subTest(overlay=overlay):
                docs = render(overlay)
                limit = max_connections(docs)
                self.assertIsNotNone(limit, "mysql 컨테이너에 --max-connections 가 없다(기본 151 은 예산에서 정하지 않은 값이다)")
                rows, steady, rolling = budget(docs, self.pools)
                detail = ", ".join(f"{name} {pods}×{pool}" for name, (pods, pool, _) in sorted(rows.items()))
                self.assertLessEqual(steady + rolling + ADMIN_RESERVE, limit,
                                     f"평시 {steady}({detail}) + 롤링 {rolling} + 관리 {ADMIN_RESERVE} > {limit}")

    def test_budget_counts_hpa_maximum_and_surge(self):
        """음성 대조: HPA 상한과 롤링 몫을 세지 않으면 gke overlay 가 통과해 버리는 경우를 막는다."""
        docs = [
            {"kind": "Deployment", "metadata": {"name": "order-service"}, "spec": {"replicas": None}},
            {"kind": "HorizontalPodAutoscaler", "metadata": {"name": "order-service"},
             "spec": {"scaleTargetRef": {"name": "order-service"}, "maxReplicas": 3}},
            {"kind": "Deployment", "metadata": {"name": "product-service"},
             "spec": {"replicas": 3, "strategy": {"rollingUpdate": {"maxSurge": 1}}}},
        ]
        rows, steady, rolling = budget(docs, {"order-service": 31, "product-service": 17})
        self.assertEqual(rows["order-service"], (3, 31, 31))
        self.assertEqual((steady, rolling), (3 * 31 + 3 * 17, 31 + 17))


if __name__ == "__main__":
    unittest.main()
