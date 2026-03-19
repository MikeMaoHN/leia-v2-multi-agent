# Leia v2 - Container-Native Multi-Agent Orchestration

Leia v2 将多 Agent 架构从单进程异步模式升级为容器化按需调度模式。

## 架构特性

| 特性 | v1.0 | v2.0 |
|------|------|------|
| 进程模型 | 单进程异步 | 多容器独立进程 |
| 通信方式 | 内存调用 | gRPC |
| 上下文传递 | 内存 | Redis + MinIO |
| 技能挂载 | 本地文件 | Volume 只读挂载 |
| 记忆共享 | 文件系统 | 向量数据库 (可选) |
| MCP 连接 | 每进程独立 | 集中式 Gateway |
| 弹性伸缩 | ❌ | ✅ KEDA + HPA |

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 生成 gRPC 代码

```bash
python3 -m grpc_tools.protoc -I./proto --python_out=./proto --grpc_python_out=./proto ./proto/agent.proto
```

### 3. 启动本地开发环境

```bash
docker-compose up -d
```

### 4. 测试

```bash
# 查看状态
python3 leia_orchestrator_v2.py status

# 调度单个 Agent
python3 leia_orchestrator_v2.py dispatch architect "设计方案"

# 执行管线
python3 leia_orchestrator_v2.py pipeline "实现一个功能"

# 清理容器
python3 leia_orchestrator_v2.py cleanup
```

## 目录结构

```
leia-v2/
├── Dockerfile                  # Agent Worker 统一镜像
├── docker-compose.yml          # 本地开发环境编排
├── requirements.txt            # Python 依赖
├── mcp_policy.yaml             # MCP 权限策略
├── leia_orchestrator_v2.py     # Leia v2 编排器
├── proto/
│   └── agent.proto             # gRPC 服务定义
├── agent_worker/
│   ├── main.py                 # Agent Worker 入口
│   ├── client.py               # gRPC 客户端
│   ├── context_manager.py      # 上下文管理
│   ├── mcp_proxy.py            # MCP 权限代理
│   ├── memory_service.py       # 记忆检索服务
│   └── health.py               # 健康检查
├── k8s/
│   ├── deployment.yaml         # K8s Deployment
│   ├── service.yaml            # K8s Service
│   └── hpa.yaml                # K8s HPA
├── logs/                       # 日志目录
└── results/                    # 执行结果
```

## 核心设计

### 1. 容器生命周期管理

```python
pool = ContainerPool(pool_size=2)

# 按需拉起
worker_id = pool.spawn_worker(AgentRole.ARCHITECT, config)

# 健康检查
healthy = pool.get_healthy_worker(AgentRole.ARCHITECT)

# 闲置销毁
pool.destroy_worker(worker_id)
```

### 2. 上下文传递

- **小上下文 (<1MB)**: 直接通过 gRPC 传输
- **大上下文 (>1MB)**: MinIO 存储，传递 Object Key
- **热数据缓存**: Redis 缓存，TTL 5 分钟

### 3. 技能复用

- Skills 目录通过 Volume 只读挂载到容器
- 容器内以非 root 用户运行，UID=1000
- 支持文件 watcher 热加载

### 4. 记忆复用

- 集中式向量数据库 (PGVector/Milvus)
- Memory Service 封装检索逻辑
- RBAC 权限控制

### 5. MCP Gateway

- 集中式 MCP Proxy 维护持久连接
- 基于白名单的权限过滤
- 审计日志记录所有工具调用

## 安全基线

| 措施 | 实现 |
|------|------|
| 非 root 运行 | `USER 1000` in Dockerfile |
| 只读文件系统 | Skills Volume `:ro` |
| 资源限制 | `mem_limit`, `cpus` |
| 密钥注入 | 环境变量，不硬编码 |
| 网络隔离 | K8s NetworkPolicy (生产) |
| 容器逃逸防护 | `allowPrivilegeEscalation: false` |

## 生产部署

### Kubernetes

```bash
# 创建 Secret
kubectl create secret generic minio-secret \
  --from-literal=access-key=$MINIO_USER \
  --from-literal=secret-key=$MINIO_PASS

# 创建 ConfigMap (Skills)
kubectl create configmap agent-skills \
  --from-file=$HOME/.claude/skills

# 部署
kubectl apply -f k8s/deployment.yaml
kubectl apply -f k8s/service.yaml
kubectl apply -f k8s/hpa.yaml
```

### 监控

- Prometheus + Grafana 监控指标
- gRPC 延迟、错误率、容器健康度
- 日志聚合：Loki + Promtail

## 回滚方案

```bash
# K8s 回滚
kubectl rollout undo deployment/agent-worker

# Docker 回滚
docker-compose down
docker-compose up -d --force-recreate
```

## 性能基准

| 指标 | v1.0 | v2.0 (本地) | v2.0 (K8s) |
|------|------|-------------|------------|
| 冷启动延迟 | 0ms | ~2s | ~5s |
| 热启动延迟 | 0ms | ~100ms | ~200ms |
| 内存占用 | 500MB (共享) | 512MB/容器 | 512MB/Pod |
| 网络延迟 | 0ms | ~1ms | ~5ms |

## 待办事项

- [ ] 集成真实向量数据库 (PGVector)
- [ ] MCP Gateway 实现
- [ ] gRPC 流式上下文传输
- [ ] KEDA 弹性伸缩配置
- [ ] 监控面板 (Grafana Dashboard)

## License

Internal Use Only
