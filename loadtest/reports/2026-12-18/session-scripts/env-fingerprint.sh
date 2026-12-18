#!/usr/bin/env bash
# 세션 환경 지문(D-124 environment-fingerprint.txt 와 같은 항목, 노드 풀 라벨 추가). KUBECONFIG · CLOUDSDK_ACTIVE_CONFIG_NAME 을 넘겨서 부른다.
set -uo pipefail
cd /Users/kimgyuill/dev/projects/PeakCart
Z=asia-northeast3-a
echo "# D-129 세션(D-128 P6) 환경 지문 $(date -u +%FT%TZ)"
echo "## cluster"
gcloud container clusters describe peekcart-d078 --zone $Z --format='value(name,currentMasterVersion,releaseChannel.channel,networkConfig.datapathProvider,workloadIdentityConfig.workloadPool)'
echo "## node pools"
gcloud container node-pools list --cluster peekcart-d078 --zone $Z --format='value(name,config.machineType,config.diskType,config.diskSizeGb,initialNodeCount,version,config.labels)'
echo "## nodes"
kubectl get nodes -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.status.nodeInfo.kubeletVersion}{"\t"}{.status.nodeInfo.containerRuntimeVersion}{"\t"}{.status.nodeInfo.osImage}{"\t"}{.status.capacity.cpu}{"\t"}{.status.allocatable.cpu}{"\t"}{.metadata.labels.peekcart\.io/role}{"\n"}{end}'
echo "## placement"
kubectl -n peekcart get pods -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.spec.nodeName}{"\n"}{end}' | sort
echo "## helm"
helm list -A --output json | python3 -c 'import json,sys;[print("\t".join([r["name"],r["namespace"],r["chart"],r["app_version"]])) for r in json.load(sys.stdin)]'
echo "## images (W C0)"
kubectl -n peekcart get deploy -o jsonpath='{range .items[*]}{range .spec.template.spec.containers[*]}{.image}{"\n"}{end}{end}' | sort -u
echo "## pvc"
kubectl -n peekcart get pvc -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.status.capacity.storage}{"\t"}{.spec.storageClassName}{"\n"}{end}'
echo "## loadgen"
gcloud compute instances list --filter='name=peekcart-d078-loadgen' --format='value(name,machineType.basename(),networkInterfaces[0].networkIP)'
echo "## tools"
echo "k6 v2.2.0 (commit 00a9a1b7f5, loadgen)"
kubectl version --client -o json | python3 -c 'import json,sys;print("kubectl",json.load(sys.stdin)["clientVersion"]["gitVersion"])'
helm version --short
crane version 2>/dev/null | sed 's/^/crane /'
echo "## session main"
git rev-parse HEAD
