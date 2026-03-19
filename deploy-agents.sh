#!/bin/bash
# Leia v2 Agent 部署脚本
# 支持按需拉起不同角色的 Agent
# 自动从 Leia Vault 读取 DASHSCOPE_API_KEY

set -e

# ── 从 Vault 或环境变量获取 API Key ──────────────────────────────────
_load_vault_key() {
    LEIA_VAULT_MASTER_KEY='p3Or3oipXIjthasJQ1ARV9DPV27ebAo0e4qedd0V9IQ' \
    python3 - <<'PYEOF'
import sys
sys.path.insert(0, '/root/.config/opencode/.vault')
try:
    from vault import get_secret
    k = get_secret('dashscope_api_key')['value']
    print(k)
except Exception as e:
    print('', end='')
PYEOF
}

# 优先使用环境变量，其次从 Vault 读取
DASHSCOPE_KEY="${DASHSCOPE_API_KEY:-$(_load_vault_key)}"
REDIS_HOST="${REDIS_HOST:-localhost}"
MINIO_ENDPOINT="${MINIO_ENDPOINT:-localhost:9000}"
SKILLS_HOST_PATH="${SKILLS_HOST_PATH:-/root/.claude/skills}"

echo "============================================================"
echo "Leia v2 Agent 部署"
echo "============================================================"
echo ""
echo "配置:"
if [ -n "$DASHSCOPE_KEY" ]; then
    echo "  DASHSCOPE_API_KEY: ✅ 已配置 (${DASHSCOPE_KEY:0:12}...)"
else
    echo "  DASHSCOPE_API_KEY: ❌ 未配置（将以 mock 模式运行）"
fi
echo "  REDIS_HOST: $REDIS_HOST"
echo "  MINIO_ENDPOINT: $MINIO_ENDPOINT"
echo "  SKILLS_HOST_PATH: $SKILLS_HOST_PATH"
echo ""

# ── Agent 角色与端口 ──────────────────────────────────────────────────
declare -A AGENTS=(
    ["architect"]=50051
    ["coder"]=50052
    ["researcher"]=50053
    ["reviewer"]=50054
)

# ── 部署单个 Agent ────────────────────────────────────────────────────
deploy_agent() {
    local role=$1
    local port=$2
    local action=${3:-"start"}

    case $action in
        start)
            echo "启动 leia-$role (端口 $port)..."
            docker run -d --name leia-$role \
                -p $port:50051 \
                -e AGENT_ROLE=$role \
                -e REDIS_HOST=$REDIS_HOST \
                -e MINIO_ENDPOINT=$MINIO_ENDPOINT \
                -e MINIO_ACCESS_KEY=minioadmin \
                -e MINIO_SECRET_KEY=minioadmin123 \
                ${DASHSCOPE_KEY:+-e DASHSCOPE_API_KEY=$DASHSCOPE_KEY} \
                -v $SKILLS_HOST_PATH:/app/skills:ro \
                --add-host host.docker.internal:host-gateway \
                --restart unless-stopped \
                leia/agent-worker:v2.0
            echo "  ✅ leia-$role 已启动"
            ;;
        stop)
            echo "停止 leia-$role..."
            docker stop leia-$role >/dev/null 2>&1 || true
            docker rm leia-$role >/dev/null 2>&1 || true
            echo "  ✅ leia-$role 已停止"
            ;;
        restart)
            deploy_agent $role $port stop
            sleep 1
            deploy_agent $role $port start
            ;;
    esac
}

# ── 主逻辑 ────────────────────────────────────────────────────────────
case "${1:-all}" in
    all)
        echo "部署所有 Agent..."
        for role in architect coder researcher reviewer; do
            deploy_agent $role ${AGENTS[$role]} start
        done
        ;;
    architect|coder|researcher|reviewer)
        deploy_agent $1 ${AGENTS[$1]} ${2:-start}
        ;;
    status)
        echo "Agent 状态:"
        docker ps --filter 'name=leia-' --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
        ;;
    clean)
        echo "清理所有 Agent 容器..."
        for role in architect coder researcher reviewer; do
            deploy_agent $role ${AGENTS[$role]} stop
        done
        echo "✅ 清理完成"
        ;;
    rebuild)
        echo "重建镜像并重新部署..."
        docker build -t leia/agent-worker:v2.0 /data/leia-v2
        bash $0 clean
        sleep 2
        bash $0 all
        ;;
    *)
        echo "用法：$0 {all|architect|coder|researcher|reviewer|status|clean|rebuild} [start|stop|restart]"
        exit 1
        ;;
esac

echo ""
echo "============================================================"
echo "完成"
echo "============================================================"
