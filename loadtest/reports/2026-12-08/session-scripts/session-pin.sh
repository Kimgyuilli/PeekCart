#!/usr/bin/env bash
# D-124 GKE 세션용 치환 (2026-10-26 세션 사본에서 digest 만 바꿨다, 세션 main 2b59b8b5) (커밋하지 않는다. S5 에서 git restore).
#   프로젝트 자리표시를 peekcart-d078 로, overlay 이미지를 AR digest 로 고정한다.
set -euo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart

P=peekcart-d078
AR="asia-northeast3-docker.pkg.dev/${P}/peekcart"

digest() {
  case "$1" in
    gateway)              echo sha256:3bbdf9900c4dcd9bc8e934837feb40465d3bda85066e83fc219d48343237c4ff ;;
    user-service)         echo sha256:3d9b7169c6c78695353aaa644ead959785f414a70df40d1d9c0823e319641fac ;;
    product-service)      echo sha256:6e25371f3ab02a1deb24751028bc5c107be6aabbcce0b8dc2d54032c58634d7c ;;
    order-service)        echo sha256:9bb8935a0f75b874bbca4b30645022512d127f8a997be320f153a07ae8201105 ;;
    payment-service)      echo sha256:9cea1e0adfb5dc17f4bd527d9b0c48a05bc7b0a7dddd4d8ca3903e13344ec5bb ;;
    notification-service) echo sha256:eebdd8d729f11c9735b2a17e77ffb35eecf2bf8177b02a672f68605371cf35b8 ;;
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
