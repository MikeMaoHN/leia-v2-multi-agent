#!/bin/bash
# Leia v2 安装和测试脚本

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "============================================"
echo "🌟 Leia v2 安装和测试脚本"
echo "============================================"

# 步骤 1: 安装依赖
echo -e "\n📦 步骤 1: 安装 Python 依赖..."
pip install -q -r requirements.txt
echo "✅ 依赖安装完成"

# 步骤 2: 生成 gRPC 代码
echo -e "\n🔧 步骤 2: 生成 gRPC 代码..."
if python3 -m grpc_tools.protoc -I./proto --python_out=./proto --grpc_python_out=./proto ./proto/agent.proto 2>/dev/null; then
    echo "✅ gRPC 代码生成完成"
    ls -la proto/*pb2*
else
    echo "⚠️  grpc_tools 未安装，创建占位文件..."
    touch proto/agent_pb2.py proto/agent_pb2_grpc.py
    echo "   请手动运行：pip install grpcio-tools"
fi

# 步骤 3: 检查 Docker
echo -e "\n🐳 步骤 3: 检查 Docker..."
if command -v docker &> /dev/null && docker ps &> /dev/null; then
    echo "✅ Docker 正常运行"
else
    echo "❌ Docker 未运行，请启动 Docker Desktop 或 Docker Daemon"
    exit 1
fi

# 步骤 4: 启动开发环境
echo -e "\n🚀 步骤 4: 启动开发环境 (Redis + MinIO)..."
if docker-compose ps &> /dev/null; then
    echo "✅ docker-compose 已运行"
else
    docker-compose up -d
    echo "   等待服务启动..."
    sleep 5
fi

# 步骤 5: 测试编排器
echo -e "\n🧪 步骤 5: 测试 Leia 编排器..."
python3 leia_orchestrator_v2.py status

echo -e "\n============================================"
echo "✅ 安装完成！"
echo "============================================"
echo -e "\n使用命令:"
echo "  python3 leia_orchestrator_v2.py status      # 查看状态"
echo "  python3 leia_orchestrator_v2.py dispatch architect \"任务\""
echo "  python3 leia_orchestrator_v2.py pipeline \"任务\""
echo "  python3 leia_orchestrator_v2.py cleanup     # 清理容器"
echo ""
