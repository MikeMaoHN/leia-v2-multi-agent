# Leia v2 架构设计文档

## 1. 整体架构

```
┌─────────────────────────────────────────────────────────────────┐
│                         Client / API                             │
└────────────────────────────┬────────────────────────────────────┘
                             │
                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                   Leia Orchestrator v2.0                         │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │  Container Pool (动态管理 Agent Worker 容器)               │  │
│  │  - Warm Pool: 2 个预热容器                                │  │
│  │  - Auto-scale: 基于负载伸缩                              │  │
│  │  - Health Check: gRPC 健康检查                           │  │
│  └──────────────────────────────────────────────────────────┘  │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │  Context Store (上下文管理)                               │  │
│  │  - Redis: 元数据 + 热缓存                                │  │
│  │  - MinIO: 大对象存储 (>1MB)                               │  │
│  └──────────────────────────────────────────────────────────┘  │
│  ┌──────────────────────────────────────────────────────────┐  │
│  │  Skill & Memory Integration                               │  │
│  │  - Skills: Volume 只读挂载                               │  │
│  │  - Memory: 向量数据库检索                                │  │
│  └──────────────────────────────────────────────────────────┘  │
└────────────────────────────┬────────────────────────────────────┘
                             │ gRPC
        ┌────────────────────┼────────────────────┐
        │                    │                    │
        ▼                    ▼                    ▼
┌───────────────┐   ┌───────────────┐   ┌───────────────┐
│  Agent Pod 1  │   │  Agent Pod 2  │   │  Agent Pod N  │
│  (Container)  │   │  (Container)  │   │  (Container)  │
│  Architect    │   │  Coder        │   │  Researcher   │
│  :50051       │   │  :50052       │   │  :50053       │
└───────┬───────┘   └───────┬───────┘   └───────┬───────┘
        │                   │                   │
        └───────────────────┼───────────────────┘
                            │
        ┌───────────────────┼───────────────────┐
        │                   │                   │
        ▼                   ▼                   ▼
┌───────────────┐  ┌───────────────┐  ┌───────────────┐
│  Redis        │  │  MinIO (S3)   │  │  MCP Gateway  │
│  (Cache)      │  │  (Context)    │  │  (Proxy)      │
└───────────────┘  └───────────────┘  └───────────────┘
```

## 2. 核心组件

### 2.1 Leia Orchestrator v2

**职责**:
- 容器生命周期管理 (spawn/destroy/health-check)
- 任务调度与管线编排
- 上下文存储管理
- 结果归档

**关键类**:
```python
class LeiaOrchestratorV2:
    pool: ContainerPool           # 容器池
    context_store: ContextStore   # 上下文存储
    
    async def dispatch()          # 单 Agent 调度
    async def pipeline()          # 管线模式
    async def full_pipeline()     # 全流程
```

### 2.2 Container Pool

**功能**:
- 按需拉起容器
- 预热池管理 (warm pool)
- 健康检查

**配置**:
```python
WorkerConfig:
    image: "leia/agent-worker:v2.0"
    port: 50051
    memory_limit: "512m"
    cpu_limit: 0.5
    skills_volume: "/path/to/skills"
    memory_volume: "/path/to/memory"
```

### 2.3 Agent Worker

**容器内服务**:
```python
class AgentWorkerServicer:
    async def ExecuteTask()       # 任务执行
    async def StreamContext()     # 上下文流
    async def HealthCheck()       # 健康检查
    async def ExecuteSkill()      # 技能调用
    async def RetrieveMemory()    # 记忆检索
```

### 2.4 Context Store

**双层存储策略**:

| 数据类型 | 存储介质 | TTL | 说明 |
|----------|----------|-----|------|
| 元数据 | Redis | 1h | context_key, size, created_at |
| 热片段 | Redis | 5m | 频繁访问的上下文片段 |
| 完整上下文 | MinIO | 24h | >1MB 的大对象 |

### 2.5 MCP Gateway

**权限过滤**:
```yaml
allowed_tools:
  - search_web
  - calc_expression
denied_tools:
  - exec_shell
  - write_file
audit_log: true
```

## 3. 通信协议

### 3.1 gRPC 服务定义

```protobuf
service AgentWorker {
  rpc ExecuteTask(TaskRequest) returns (TaskResponse);
  rpc StreamContext(ContextRequest) returns (stream ContextChunk);
  rpc HealthCheck(HealthRequest) returns (HealthResponse);
  rpc ExecuteSkill(SkillRequest) returns (SkillResponse);
  rpc RetrieveMemory(MemoryRequest) returns (MemoryResponse);
}
```

### 3.2 超时与重试

| 方法 | 超时 | 重试策略 |
|------|------|----------|
| HealthCheck | 5s | 无 |
| ExecuteTask | 30s | Exponential Backoff, max 3 次 |
| StreamContext | 60s | 流式断线重连 |
| ExecuteSkill | 10s | 无 |
| RetrieveMemory | 10s | 无 |

## 4. 安全设计

### 4.1 容器安全

```yaml
securityContext:
  runAsNonRoot: true
  runAsUser: 1000
  allowPrivilegeEscalation: false
  readOnlyRootFilesystem: false  # 运行时需写日志
  capabilities:
    drop:
    - ALL
```

### 4.2 密钥管理

- **开发环境**: Docker 环境变量
- **生产环境**: K8s Secrets
- **禁止**: 硬编码、写入镜像

### 4.3 网络隔离

```yaml
# K8s NetworkPolicy
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: agent-worker-policy
spec:
  podSelector:
    matchLabels:
      app: agent-worker
  policyTypes:
  - Ingress
  - Egress
  ingress:
  - from:
    - podSelector:
        matchLabels:
          app: leia-orchestrator
    ports:
    - protocol: TCP
      port: 50051
  egress:
  - to:
    - podSelector:
        matchLabels:
          app: redis
    ports:
    - protocol: TCP
      port: 6379
  - to:
    - podSelector:
        matchLabels:
          app: minio
    ports:
    - protocol: TCP
      port: 9000
```

## 5. 弹性伸缩

### 5.1 HPA 配置

```yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: agent-worker-hpa
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: agent-worker
  minReplicas: 2
  maxReplicas: 10
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70
  - type: Resource
    resource:
      name: memory
      target:
        type: Utilization
        averageUtilization: 80
```

### 5.2 KEDA (事件驱动)

```yaml
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata:
  name: agent-worker-scaledobject
spec:
  scaleTargetRef:
    name: agent-worker
  minReplicaCount: 0  # Scale-to-Zero
  maxReplicaCount: 20
  triggers:
  - type: grpc
    metadata:
      targetRequestRate: "100"
```

## 6. 监控与可观测性

### 6.1 指标 (Prometheus)

| 指标 | 类型 | 说明 |
|------|------|------|
| `leia_worker_requests_total` | Counter | 请求总数 |
| `leia_worker_request_duration_seconds` | Histogram | 请求延迟 |
| `leia_worker_active_containers` | Gauge | 活跃容器数 |
| `leia_worker_health_status` | Gauge | 健康状态 (1=healthy, 0=unhealthy) |
| `leia_context_size_bytes` | Histogram | 上下文大小分布 |

### 6.2 日志 (Loki)

```
{app="agent-worker", level="error"}
{app="agent-worker", role="architect"}
{app="leia-orchestrator", event="dispatch"}
```

### 6.3 链路追踪 (Jaeger)

- gRPC 请求携带 `traceparent` header
- 全链路 Trace ID 传递
- Span 包含：任务 ID、Agent 角色、耗时

## 7. 容灾与回滚

### 7.1 故障场景

| 故障 | 检测 | 恢复 |
|------|------|------|
| 容器崩溃 | Health Check 失败 | 自动重启 |
| 节点故障 | K8s Node NotReady | Pod 迁移 |
| Redis 断连 | Ping 超时 | 降级为内存存储 |
| MinIO 不可用 | Get Object 失败 | 返回错误，记录日志 |
| MCP Gateway 故障 | 连接拒绝 | 熔断降级，记录审计日志 |

### 7.2 回滚流程

```bash
# K8s 回滚
kubectl rollout undo deployment/agent-worker

# 验证回滚
kubectl rollout status deployment/agent-worker

# 检查历史版本
kubectl rollout history deployment/agent-worker
```

## 8. 性能优化

### 8.1 延迟优化

| 优化项 | 目标 | 实现 |
|--------|------|------|
| 冷启动 | <5s | 预热池 minReplicas=2 |
| gRPC 延迟 | <5ms | 同一 VPC/子网部署 |
| 上下文加载 | <100ms | Redis 热缓存 |
| 技能加载 | <50ms | Volume 只读挂载 |

### 8.2 资源优化

| 资源 | 优化策略 |
|------|----------|
| CPU | 请求 250m, 限制 500m |
| 内存 | 请求 256Mi, 限制 512Mi |
| 存储 | Skills 共享 Volume, 日志 EmptyDir |

## 9. 部署检查清单

### 开发环境

- [ ] Docker Desktop 已安装并运行
- [ ] docker-compose 可用
- [ ] Python 3.10+ 已安装
- [ ] grpcio-tools 已安装

### 生产环境 (K8s)

- [ ] K8s 集群 v1.25+
- [ ] Ingress Controller 已部署
- [ ] Prometheus + Grafana 已部署
- [ ] Loki + Promtail 已部署
- [ ] KEDA 已部署 (可选)
- [ ] NetworkPolicy 已配置
- [ ] Secrets 已创建
- [ ] PV/PVC 已配置 (Skills)

---

**版本**: v2.0
**日期**: 2026-03-19
**架构师**: Architect Agent (Qwen3.5 Plus)
**证据等级**: Grade A/B (官方文档 + 最佳实践)
