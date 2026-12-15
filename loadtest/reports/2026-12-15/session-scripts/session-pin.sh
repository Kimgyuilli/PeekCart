#!/usr/bin/env bash
# D-128 P4 GKE 세션용 치환 (2026-12-08 사본에서 digest 만 바꿨다, 세션 main d6678359) (커밋하지 않는다. S5 에서 git restore).
#   프로젝트 자리표시를 peekcart-d078 로, overlay 이미지를 AR digest 로 고정한다.
set -euo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart

P=peekcart-d078
AR="asia-northeast3-docker.pkg.dev/${P}/peekcart"

digest() {
  case "$1" in
    gateway)              echo sha256:4293290ef518add8868aff993304abc885539ce4c526572565af4e8d8259057c ;;
    user-service)         echo sha256:62ffb65894db4d7d2913a46b7831c731dcf2462c4036675e0916aadfed9ac964 ;;
    product-service)      echo sha256:557996aba0909518c319567ccf4e89cc47791476e2e23d5c656cb4e3119e80db ;;
    order-service)        echo sha256:0d59f7793e78c330920137218cf9825129ffae352bd2be3066b6d8e27ebaa543 ;;
    payment-service)      echo sha256:60726241b3fcf4a82b267dbf5f4fd2855163277abd130f3a8b41034943dbba91 ;;
    notification-service) echo sha256:2db7377e7752738dd338c1e45d75de276d1aa0b33625e3ac4fb5278b4978ae71 ;;
    *) echo "unknown service $1" >&2; exit 1 ;;
  esac
}

# 1) 프로젝트 자리표시 (이미지 경로 외에 SPC resourceName, WI 주석)
for f in k8s/overlays/gke/kustomization.yml k8s/overlays/gke-d002bc/kustomization.yml \
         k8s/base/services/gateway/secretproviderclass.yml k8s/base/services/user-service/secretproviderclass.yml \
         k8s/base/services/gateway/serviceaccount.yml k8s/base/services/user-service/serviceaccount.yml; do
  sed -i '' "s/PROJECT_ID_PLACEHOLDER/${P}/g" "$f"
done

# 2) 이미지 digest 고정
pin() {
  local overlay="$1"; shift
  for svc in "$@"; do
    (cd "k8s/overlays/${overlay}" && kustomize edit set image \
      "ghcr.io/kimgyuilli/peekcart-${svc}=${AR}/${svc}@$(digest "$svc")")
  done
}
pin gke notification-service user-service product-service order-service payment-service gateway
pin gke-d002bc gateway user-service product-service order-service payment-service
pin gke-d002a product-service

echo "치환 완료. 변경 파일:"
git status --short k8s/
