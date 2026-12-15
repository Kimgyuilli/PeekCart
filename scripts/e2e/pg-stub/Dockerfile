# PG stub 이미지 (D-129). k8s 측정 overlay 가 쓴다. compose(e2e)는 같은 stub.py 를 볼륨으로 마운트한다.
#
# kustomize 는 기본 설정에서 overlay 루트 밖 파일을 ConfigMap 으로 읽지 못한다. stub.py 를 복사해 두면 원본과 어긋날 수
# 있어, 원본에서 이미지를 만든다. 빌드 컨텍스트는 이 디렉터리다.
#   minikube: minikube image build -t peekcart-pg-stub:local scripts/e2e/pg-stub
#   GKE:      세션 절차(docs/plans/D-129.md §5)에서 AR 로 push 하고 digest 로 고정한다
FROM python:3.12-alpine
COPY stub.py /app/stub.py
USER 65534
EXPOSE 8080
ENTRYPOINT ["python3", "-B", "-u", "/app/stub.py"]
