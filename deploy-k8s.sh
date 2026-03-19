#!/bin/bash
# Leia v2 K8s 部署脚本
# 使用：./deploy-k8s.sh

set -e

echo "============================================================"
echo "Leia v2 K8s 部署"
echo "============================================================"

NAMESPACE="${LEIA_NAMESPACE:-leia-system}"
RELEASE_NAME="${LEIA_RELEASE:-leia-v2}"

# 1. 创建命名空间
echo "[1/6] 创建命名空间: $NAMESPACE"
kubectl create namespace $NAMESPACE --dry-run=client -o yaml | kubectl apply -f -

# 2. 创建配置 (Skills)
echo "[2/6] 创建 ConfigMap (Skills)"
kubectl create configmap agent-skills \
  --from-file=$HOME/.claude/skills \
  --namespace=$NAMESPACE \
  --dry-run=client -o yaml | kubectl apply -f -

# 3. 创建密钥 (MinIO)
echo "[3/6] 创建 Secret (MinIO)"
kubectl create secret generic minio-secret \
  --from-literal=access-key="${MINIO_USER:-minioadmin}" \
  --from-literal=secret-key="${MINIO_PASS:-minioadmin123}" \
  --namespace=$NAMESPACE \
  --dry-run=client -o yaml | kubectl apply -f -

# 4. 部署依赖 (Redis + MinIO)
echo "[4/6] 部署 Redis 和 MinIO"
kubectl apply -f k8s/redis.yaml --namespace=$NAMESPACE 2>/dev/null || true
kubectl apply -f k8s/minio.yaml --namespace=$NAMESPACE 2>/dev/null || true

# 5. 部署 Agent Worker
echo "[5/6] 部署 Agent Worker"
kubectl apply -f k8s/deployment.yaml --namespace=$NAMESPACE

# 等待部署完成
echo "等待部署完成..."
kubectl rollout status deployment/agent-worker --namespace=$NAMESPACE --timeout=300s

# 6. 验证
echo "[6/6] 验证部署"
kubectl get pods --namespace=$NAMESPACE -l app=agent-worker
kubectl get svc --namespace=$NAMESPACE -l app=agent-worker-service

echo ""
echo "============================================================"
echo "✅ 部署完成"
echo "============================================================"
echo ""
echo "查看日志：kubectl logs -f deployment/agent-worker -n $NAMESPACE"
echo "测试服务：kubectl run test --rm -it --image=busybox -- ncat agent-worker-service.$NAMESPACE.svc.cluster.local 50051"
echo ""
