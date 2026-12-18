#!/usr/bin/env bash
# D-129 세션(D-128 P6 포함) 치환. 세션 main c189ec84. 커밋하지 않는다(정리 단계에서 git restore).
#   프로젝트 자리표시를 peekcart-d078 로, gke-d002bc(→ d002bc-mysql-2000m → d078-contention → d129-payment) 이미지를 AR digest 로
#   고정한다. payment 는 before(측정 전용 커밋 e37762fe)로 시작하고 §5 6단계에서 after 로 바꾼다. pg-stub 은 d129 overlay 에 고정한다.
set -euo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart

P=peekcart-d078
AR="asia-northeast3-docker.pkg.dev/${P}/peekcart"
PAYMENT_BEFORE=sha256:18ee764aba9c94e88c5f0e99bea3866f7793c66a3d4c94b5da48c9c12f390bc5
PG_STUB=sha256:d9bf99fc392efccb811f13534ebef4f89207e85b7b33cebc453a85600e12e4f4

digest() {
  case "$1" in
    gateway)              echo sha256:cace1dfde46b64bc2aaa21b22f6412775dd8ab498711d7c4ad3a1b77a9e9a746 ;;
    user-service)         echo sha256:00067114c3bd240f2d72a211c5c2f2bb4b3727a8e3f40527164d13318bb37b8c ;;
    product-service)      echo sha256:60c75731598d19a78fc4003c775ed04abc6d04fef73bcc6f856194145a9d19f2 ;;
    order-service)        echo sha256:d680a4594861189b22e47727bf44cbdd5e8a917254015e449cac722cc24a6444 ;;
    payment-service)      echo sha256:374cd78d92d6bc1de4d2f6bbdde9f27888044e4f83074acaf97bd9a0a62e41f4 ;;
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
