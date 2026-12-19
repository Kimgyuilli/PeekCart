#!/usr/bin/env bash
# D-129 세션(D-128 P6 · ADR-0053 비교 포함) 치환. 세션 main 0644e958(앱 코드는 5d10e933 과 같아 그 이미지를 쓴다, CI 꺼짐). 커밋하지 않는다(정리 단계에서 git restore).
#   프로젝트 자리표시를 peekcart-d078 로, gke-d002bc(→ d002bc-mysql-2000m → d078-contention → d129-payment) 이미지를 AR digest 로
#   고정한다. payment 는 before(측정 전용 커밋 e347e8c2)로 시작하고 §5 6단계에서 after(PAYMENT_AFTER)로 바꾼다.
#   product 는 after 로 시작하고 §5.1.1 에서 without(측정 전용 커밋 5a44894f, PRODUCT_WITHOUT)으로 갔다가 돌아온다.
set -euo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart

P=peekcart-d078
AR="asia-northeast3-docker.pkg.dev/${P}/peekcart"
PAYMENT_BEFORE=sha256:2a2b80190a887014a324237db873e508018d56d6d3dbf9270cb4b3d822b801ea
PAYMENT_AFTER=sha256:e09953a929b97e0cc948a14cc6c6dfc7f9461aab509ae080e9d8cc943db0f7b3
PRODUCT_WITHOUT=sha256:5ad7ac9434add058407dab65860855371eba7ff56ba78251230aa7b766724ee4
PG_STUB=sha256:d9bf99fc392efccb811f13534ebef4f89207e85b7b33cebc453a85600e12e4f4

digest() {
  case "$1" in
    gateway)              echo sha256:c669da88b22e2feead7b3d9d0045da38b1c2882f0ab4c0092991b828b8af33b2 ;;
    user-service)         echo sha256:61073e9173f74ed94d06fe7c88e2e43700efccd8d0ce393c356a63d8431f329a ;;
    product-service)      echo sha256:388e88f2d30618722bd39d85efefb85b8371704d18d470ea2b7edb466336ebb9 ;;
    order-service)        echo sha256:2f6037ceb8942b177b59db557f15ea1ebb41a7a655e931c1037dffc43dc169c4 ;;
    *) echo "unknown service $1" >&2; exit 1 ;;
  esac
}

for f in k8s/overlays/gke-d002bc/kustomization.yml k8s/overlays/gke-d129-payment/kustomization.yml \
         k8s/base/services/gateway/secretproviderclass.yml k8s/base/services/user-service/secretproviderclass.yml \
         k8s/base/services/gateway/serviceaccount.yml k8s/base/services/user-service/serviceaccount.yml; do
  sed -i '' "s/PROJECT_ID_PLACEHOLDER/${P}/g" "$f"
done

for svc in gateway user-service product-service order-service; do
  (cd k8s/overlays/gke-d002bc && kustomize edit set image "ghcr.io/kimgyuilli/peekcart-${svc}=${AR}/${svc}@$(digest "$svc")")
done
(cd k8s/overlays/gke-d002bc && kustomize edit set image "ghcr.io/kimgyuilli/peekcart-payment-service=${AR}/payment-service@${PAYMENT_BEFORE}")
(cd k8s/overlays/gke-d129-payment && kustomize edit set image "peekcart-pg-stub=${AR}/pg-stub@${PG_STUB}")

echo "치환 완료. 변경 파일:"
git status --short k8s/
