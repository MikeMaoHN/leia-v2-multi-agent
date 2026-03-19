#!/bin/bash
# Leia v2 Agent 部署脚本
# 支持按需拉起不同角色的 Agent

set -e

# 配置
ALINYUN_KEY="${DASHSCOPE_API_KEY:-}"
REDIS_HOST="${REDIS_HOST:-host.docker.internal}"
MINIO_ENDPOINT="${MINIO_ENDPOINT:-host.docker.internal:9000}"
SKILLS_HOST_PATH="${SKILLS_HOST_PATH:-/home/admin/.claude/skills}"

echo "============================================================"
echo "Leia v2 Agent 部署"
echo "============================================================"
echo ""
echo "配置:"
echo "  DASHSCOPE_API_KEY: ${ALINYUN_KEY:+'已配置'}${ALINYUN_KEY:+'***'}${ALINYUN_KEY:-'未配置'}"
echo "  REDIS_HOST: $REDIS_HOST"
echo "  MINIO_ENDPOINT: $MINIO_ENDPOINT"
echo "  SKILLS_HOST_PATH: $SKILLS_HOST_PATH"
echo ""

# Agent 角色定义
declare -A AGENTS=(
    ["architect"]=50051
    ["coder"]=50052
    ["researcher"]=50053
    ["reviewer"]=50054
)

# 部署单个 Agent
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
                ${ALINYUN_KEY:+-e DASHSCOPE_API_KEY=$ALINYUN_KEY} \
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
            $0 $role stop
            sleep 1
            $0 $role start
            ;;
    esac
}

# 主逻辑
case "${1:-all}" in
    all)
        echo "部署所有 Agent..."
        for role in "${!AGENTS[@]}"; do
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
        for role in "${!AGENTS[@]}"; do
            deploy_agent $role ${AGENTS[$role]} stop
        done
        echo "✅ 清理完成"
        ;;
    *)
        echo "用法：$0 {all|architect|coder|researcher|reviewer|status|clean} [start|stop|restart]"
        exit 1
        ;;
esac

echo ""
echo "============================================================"
echo "部署完成"
echo "============================================================"
