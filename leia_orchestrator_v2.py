#!/usr/bin/env python3
"""
Leia Orchestrator v2.2 - Container-Native Multi-Agent Orchestration

Architecture:
- Leia Orchestrator (常驻) + Agent Workers (按需拉起的容器)
- gRPC 通信协议
- Redis + MinIO 用于上下文传递
- Docker SDK 动态管理容器生命周期

Optimizations:
- v2.1: Reviewer fallback / MinIO TTL cleanup / PM2 守护 / 并行 Pipeline / Redis 指标
- v2.2: P3 — 真正的按需容器生命周期 (idle 超时自动销毁 + 请求时按需拉起)
         LEIA_IDLE_TIMEOUT 环境变量控制空闲时限（默认 300s）

Usage:
    python3 leia_orchestrator_v2.py dispatch architect "task"
    python3 leia_orchestrator_v2.py pipeline "task"
    python3 leia_orchestrator_v2.py status
    python3 leia_orchestrator_v2.py metrics
"""

import asyncio
import io
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Optional, Dict, List

import docker
from docker.errors import NotFound, DockerException

from proto import agent_pb2, agent_pb2_grpc
import grpc

LEIA_V2_DIR = Path(__file__).parent
LOGS_DIR = LEIA_V2_DIR / "logs"
RESULTS_DIR = LEIA_V2_DIR / "results"

for d in [LOGS_DIR, RESULTS_DIR]:
    d.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# P3: 空闲超时（秒），0 = 关闭按需销毁，保持常驻
LEIA_IDLE_TIMEOUT = int(os.getenv("LEIA_IDLE_TIMEOUT", "300"))
# P3: 空闲检查间隔（秒）
LEIA_IDLE_CHECK_INTERVAL = int(os.getenv("LEIA_IDLE_CHECK_INTERVAL", "60"))


class AgentRole(Enum):
    ARCHITECT = "architect"
    CODER = "coder"
    RESEARCHER = "researcher"
    REVIEWER = "reviewer"


@dataclass
class WorkerConfig:
    role: AgentRole
    image: str = "leia/agent-worker:v2.0"
    port: int = 50051
    grpc_port: int = 50051
    memory_limit: str = "512m"
    cpu_limit: float = 0.5
    skills_volume: Optional[str] = None
    memory_volume: Optional[str] = None


@dataclass
class TaskResult:
    task_id: str
    agent_role: str
    status: str
    output: str
    duration_ms: int
    error: Optional[str] = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


class ContainerPool:
    """
    Agent Worker 容器池。
    v2.2 新增：
    - 每个容器记录最后活跃时间 (last_active)
    - 每个角色独立 asyncio.Lock 防止并发重复 spawn
    - ensure_worker() 原子化"查询或创建"
    - _idle_monitor() 后台协程定期清理空闲容器
    - _wait_for_healthy() 替换原有 sleep(2) 硬等待
    """

    # 容器角色到固定端口的映射（与 deploy-agents.sh 保持一致）
    ROLE_PORTS = {
        "architect": 50051,
        "coder": 50052,
        "researcher": 50053,
        "reviewer": 50054,
    }

    def __init__(self, pool_size: int = 2, idle_timeout: int = LEIA_IDLE_TIMEOUT):
        self.pool_size = pool_size
        self.idle_timeout = idle_timeout  # 0 = 常驻模式
        self.containers: Dict[str, dict] = {}
        self.last_active: Dict[str, datetime] = {}  # container_id -> last use time
        self.docker_available = False

        try:
            self.client = docker.from_env()
            self.client.ping()
            self.docker_available = True
            logger.info("Docker is available")
        except Exception as e:
            logger.warning(f"Docker not available, using local mode: {e}")
            self.client = None

        # P3: 每个角色一把锁，防止并发请求重复 spawn 同一角色容器
        self._role_locks: Dict[AgentRole, asyncio.Lock] = {
            role: asyncio.Lock() for role in AgentRole
        }

        if self.idle_timeout > 0:
            logger.info(
                f"On-demand mode: idle_timeout={idle_timeout}s, "
                f"check_interval={LEIA_IDLE_CHECK_INTERVAL}s"
            )
        else:
            logger.info("Persistent mode: containers will not be auto-destroyed")

    # ------------------------------------------------------------------
    # 端口管理
    # ------------------------------------------------------------------

    def _get_worker_port(self, container_id: str, config_port: int) -> int:
        if not self.docker_available:
            return config_port
        try:
            container = self.client.containers.get(container_id)
            ports = container.attrs["NetworkSettings"]["Ports"]
            if f"{config_port}/tcp" in ports and ports[f"{config_port}/tcp"]:
                return int(ports[f"{config_port}/tcp"][0]["HostPort"])
        except Exception as e:
            logger.warning(f"Failed to get port for container {container_id}: {e}")
        return config_port

    # ------------------------------------------------------------------
    # 容器生命周期
    # ------------------------------------------------------------------

    def spawn_worker(self, role: AgentRole, config: WorkerConfig) -> str:
        """启动 Agent Worker 容器；使用角色固定端口，与 deploy-agents.sh 保持一致"""
        try:
            # 使用固定命名，方便 _discover_existing_workers 识别
            container_name = f"leia-{role.value}"
            host_port = self.ROLE_PORTS.get(role.value, config.port)

            environment = {
                "AGENT_WORKER_PORT": str(config.grpc_port),
                "REDIS_HOST": os.getenv("REDIS_HOST", "host.docker.internal"),
                "MINIO_ENDPOINT": os.getenv("MINIO_ENDPOINT", "host.docker.internal:9000"),
                "MINIO_ACCESS_KEY": os.getenv("MINIO_ACCESS_KEY", ""),
                "MINIO_SECRET_KEY": os.getenv("MINIO_SECRET_KEY", ""),
                "DASHSCOPE_API_KEY": os.getenv("DASHSCOPE_API_KEY", ""),
            }

            volumes = {}
            if config.skills_volume:
                volumes[config.skills_volume] = {"bind": "/app/skills", "mode": "ro"}
            if config.memory_volume:
                volumes[config.memory_volume] = {"bind": "/app/memory", "mode": "rw"}

            # 先尝试删除已有同名（可能是 exited 状态）的容器
            try:
                old = self.client.containers.get(container_name)
                if old.status != "running":
                    old.remove(force=True)
                    logger.info(f"Removed stale container {container_name}")
            except NotFound:
                pass

            container = self.client.containers.run(
                image=config.image,
                name=container_name,
                detach=True,
                ports={"50051/tcp": host_port},
                environment=environment,
                volumes=volumes,
                mem_limit=config.memory_limit,
                nano_cpus=int(config.cpu_limit * 1e9),
                healthcheck={
                    "test": ["CMD", "python", "-m", "agent_worker.health"],
                    "interval": 30_000_000_000,
                    "timeout": 10_000_000_000,
                    "retries": 3,
                },
            )

            self.containers[container.id] = {
                "role": role.value,
                "config": config,
                "status": "running",
                "created_at": datetime.now(),
            }
            self.last_active[container.id] = datetime.now()

            logger.info(f"Spawned worker {container_name} (id={container.id[:12]}, port={host_port})")
            return container.id

        except DockerException as e:
            logger.error(f"Failed to spawn worker for {role.value}: {e}")
            raise

    async def _wait_for_healthy(self, container_id: str, timeout: int = 90) -> bool:
        """轮询等待容器 health 状态变为 healthy；替代原有 sleep(2) 硬等"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                container = self.client.containers.get(container_id)
                health = (
                    container.attrs["State"]
                    .get("Health", {})
                    .get("Status", "starting")
                )
                if health == "healthy":
                    return True
                if health == "unhealthy":
                    logger.error(f"Container {container_id[:12]} became unhealthy")
                    return False
            except NotFound:
                logger.error(f"Container {container_id[:12]} disappeared while waiting")
                return False
            except Exception as e:
                logger.warning(f"Health check poll error: {e}")
            await asyncio.sleep(3)
        logger.error(f"Container {container_id[:12]} did not become healthy in {timeout}s")
        return False

    async def ensure_worker(self, role: AgentRole, config: WorkerConfig) -> str:
        """
        P3 核心：原子化「查询 → 按需 spawn → 等待 healthy」。
        每个角色有独立 asyncio.Lock，避免并发请求重复启动同一容器。
        """
        if not self.docker_available:
            # 本地模式直接返回占位符
            return f"local-{role.value}"

        async with self._role_locks[role]:
            # 锁内再次检查（其他协程可能已经 spawn）
            worker_id = self.get_healthy_worker(role)
            if worker_id:
                self.mark_active(worker_id)
                return worker_id

            logger.info(f"[{role.value}] No healthy worker, spawning on-demand...")
            worker_id = self.spawn_worker(role, config)

            healthy = await self._wait_for_healthy(worker_id, timeout=90)
            if not healthy:
                # 启动失败，销毁残骸避免端口占用
                self.destroy_worker(worker_id, force=True)
                raise RuntimeError(
                    f"Worker for {role.value} failed health check after spawn"
                )

            self.mark_active(worker_id)
            logger.info(f"[{role.value}] On-demand worker ready: {worker_id[:12]}")
            return worker_id

    def mark_active(self, container_id: str):
        """更新容器最后活跃时间"""
        self.last_active[container_id] = datetime.now()

    def destroy_worker(self, container_id: str, force: bool = False):
        try:
            container = self.client.containers.get(container_id)
            container.stop(timeout=10 if not force else 0)
            container.remove()
            if container_id in self.containers:
                del self.containers[container_id]
            self.last_active.pop(container_id, None)
            logger.info(f"Destroyed worker {container_id[:12]}")
        except NotFound:
            logger.warning(f"Worker {container_id[:12]} not found, skipping cleanup")
            self.containers.pop(container_id, None)
            self.last_active.pop(container_id, None)
        except DockerException as e:
            logger.error(f"Failed to destroy worker: {e}")
            if force:
                raise

    def get_healthy_worker(self, role: AgentRole) -> Optional[str]:
        for cid, info in list(self.containers.items()):
            if info["role"] == role.value and info["status"] == "running":
                try:
                    container = self.client.containers.get(cid)
                    health = (
                        container.attrs["State"]
                        .get("Health", {})
                        .get("Status", "unknown")
                    )
                    if health == "healthy":
                        return cid
                except (NotFound, KeyError):
                    # 容器已消失，从池中移除
                    self.containers.pop(cid, None)
                    self.last_active.pop(cid, None)
        return None

    # ------------------------------------------------------------------
    # P3: 空闲监控后台协程
    # ------------------------------------------------------------------

    async def _idle_monitor(self):
        """后台协程：每隔 LEIA_IDLE_CHECK_INTERVAL 秒检查并销毁空闲容器"""
        logger.info(
            f"Idle monitor started (timeout={self.idle_timeout}s, "
            f"interval={LEIA_IDLE_CHECK_INTERVAL}s)"
        )
        while True:
            await asyncio.sleep(LEIA_IDLE_CHECK_INTERVAL)
            await self._cleanup_idle()

    async def _cleanup_idle(self):
        """销毁超过 idle_timeout 秒没有接收任务的容器"""
        if self.idle_timeout <= 0:
            return
        now = datetime.now()
        for cid in list(self.containers.keys()):
            last = self.last_active.get(cid)
            if last is None:
                continue
            idle_secs = (now - last).total_seconds()
            if idle_secs >= self.idle_timeout:
                info = self.containers.get(cid, {})
                role = info.get("role", "unknown")
                logger.info(
                    f"[{role}] Container {cid[:12]} idle {idle_secs:.0f}s "
                    f"(threshold={self.idle_timeout}s), destroying"
                )
                self.destroy_worker(cid)

    def cleanup_all(self):
        for cid in list(self.containers.keys()):
            self.destroy_worker(cid, force=True)
        logger.info("Cleaned up all workers")

    def idle_status(self) -> List[dict]:
        """返回每个容器的空闲时间（用于 status 命令展示）"""
        now = datetime.now()
        result = []
        for cid, info in self.containers.items():
            last = self.last_active.get(cid)
            idle_secs = int((now - last).total_seconds()) if last else -1
            result.append({
                "id": cid[:12],
                "role": info["role"],
                "status": info["status"],
                "idle_secs": idle_secs,
                "will_destroy_in": (
                    max(0, self.idle_timeout - idle_secs)
                    if self.idle_timeout > 0 and idle_secs >= 0
                    else -1
                ),
            })
        return result


class ContextStore:
    """Redis (metadata) + MinIO (large objects) 上下文存储"""

    def __init__(
        self,
        redis_host: str = "localhost",
        minio_endpoint: str = "localhost:9000",
        minio_access_key: str = "",
        minio_secret_key: str = "",
    ):
        self.contexts: Dict[str, dict] = {}

        try:
            import redis
            self.redis_client = redis.Redis(
                host=redis_host, port=6379, decode_responses=True
            )
            self.redis_client.ping()
            logger.info(f"Connected to Redis at {redis_host}:6379")
            self.redis_available = True
        except Exception as e:
            logger.warning(f"Redis not available, using in-memory storage: {e}")
            self.redis_client = None
            self.redis_available = False

        try:
            from minio import Minio
            self.minio_client = Minio(
                minio_endpoint,
                access_key=minio_access_key or "minioadmin",
                secret_key=minio_secret_key or "minioadmin123",
                secure=False,
            )
            if not self.minio_client.bucket_exists("leia-context"):
                self.minio_client.make_bucket("leia-context")
            logger.info(f"Connected to MinIO at {minio_endpoint}")
            self.minio_available = True
        except Exception as e:
            logger.warning(f"MinIO not available, using in-memory storage: {e}")
            self.minio_client = None
            self.minio_available = False

    def save(self, task_id: str, data: dict) -> str:
        context_key = f"context-{task_id}"
        data_bytes = json.dumps(data).encode("utf-8")

        if self.minio_available and self.minio_client:
            from minio.error import S3Error
            try:
                self.minio_client.put_object(
                    "leia-context", context_key,
                    io.BytesIO(data_bytes), len(data_bytes),
                    content_type="application/json",
                )
                logger.info(f"Saved context {context_key} to MinIO ({len(data_bytes)} bytes)")
            except S3Error as e:
                logger.error(f"Failed to save to MinIO: {e}, falling back to memory")
                self.contexts[context_key] = {"data": data, "created_at": datetime.now(), "size": len(data_bytes)}
        else:
            self.contexts[context_key] = {"data": data, "created_at": datetime.now(), "size": len(data_bytes)}

        if self.redis_available and self.redis_client:
            try:
                self.redis_client.setex(
                    f"meta:{context_key}", 3600,
                    json.dumps({"key": context_key, "size": len(data_bytes), "created_at": datetime.now().isoformat()}),
                )
            except Exception as e:
                logger.warning(f"Failed to save metadata to Redis: {e}")

        return context_key

    def get(self, context_key: str) -> dict:
        if self.minio_available and self.minio_client:
            from minio.error import S3Error
            try:
                response = self.minio_client.get_object("leia-context", context_key)
                data = json.loads(response.read().decode("utf-8"))
                response.close()
                response.release_conn()
                return data
            except S3Error:
                pass

        if context_key in self.contexts:
            return self.contexts[context_key]["data"]

        raise KeyError(f"Context not found: {context_key}")

    def cleanup(self, task_id: str):
        """P0: 任务完成后主动清理，避免 MinIO 存储泄漏"""
        context_key = f"context-{task_id}"
        if self.minio_available and self.minio_client:
            try:
                self.minio_client.remove_object("leia-context", context_key)
            except Exception:
                pass
        if self.redis_available and self.redis_client:
            try:
                self.redis_client.delete(f"meta:{context_key}")
            except Exception:
                pass
        self.contexts.pop(context_key, None)


class MetricsCollector:
    """P2: Redis 基础指标收集器"""

    def __init__(self, redis_client=None):
        self.redis_client = redis_client
        self.enabled = redis_client is not None

    def record(self, role: str, status: str, duration_ms: int):
        if not self.enabled:
            return
        try:
            pipe = self.redis_client.pipeline()
            prefix = f"leia:metrics:{role}"
            pipe.incr(f"{prefix}:total")
            pipe.incrby(f"{prefix}:total_ms", duration_ms)
            if status == "SUCCESS":
                pipe.incr(f"{prefix}:success")
            else:
                pipe.incr(f"{prefix}:fail")
            pipe.incr("leia:metrics:global:total")
            pipe.execute()
        except Exception as e:
            logger.warning(f"Metrics recording failed: {e}")

    def get_stats(self) -> dict:
        if not self.enabled:
            return {"error": "Redis not available"}
        stats = {}
        try:
            for role in ["architect", "coder", "researcher", "reviewer", "global"]:
                prefix = f"leia:metrics:{role}"
                values = self.redis_client.mget(
                    [f"{prefix}:total", f"{prefix}:success", f"{prefix}:fail", f"{prefix}:total_ms"]
                )
                total = int(values[0] or 0)
                success = int(values[1] or 0)
                fail = int(values[2] or 0)
                total_ms = int(values[3] or 0)
                stats[role] = {
                    "total": total,
                    "success": success,
                    "fail": fail,
                    "success_rate": f"{success/total*100:.1f}%" if total > 0 else "N/A",
                    "avg_ms": int(total_ms / total) if total > 0 else 0,
                }
        except Exception as e:
            stats["error"] = str(e)
        return stats


class LeiaOrchestratorV2:
    """
    Leia v2.2 Orchestrator — 真正的按需容器生命周期。

    主要变化（v2.2）：
    - dispatch() 改用 pool.ensure_worker()，空容器时自动 spawn + 等待 healthy
    - 启动后台 idle monitor 协程，超时容器自动销毁
    - status() 展示每个容器的剩余空闲时间
    - LEIA_IDLE_TIMEOUT=0 回退到常驻模式
    """

    def __init__(self, container_pool_size: int = 2):
        self.pool = ContainerPool(
            pool_size=container_pool_size,
            idle_timeout=LEIA_IDLE_TIMEOUT,
        )

        redis_host = os.getenv("REDIS_HOST", "localhost")
        minio_endpoint = os.getenv("MINIO_ENDPOINT", "localhost:9000")
        minio_access_key = os.getenv("MINIO_ACCESS_KEY", "")
        minio_secret_key = os.getenv("MINIO_SECRET_KEY", "")

        self.context_store = ContextStore(
            redis_host=redis_host,
            minio_endpoint=minio_endpoint,
            minio_access_key=minio_access_key,
            minio_secret_key=minio_secret_key,
        )

        self.metrics = MetricsCollector(
            self.context_store.redis_client if self.context_store.redis_available else None
        )

        self.worker_configs = {
            role: WorkerConfig(
                role=role,
                port=ContainerPool.ROLE_PORTS.get(role.value, 50051),
                grpc_port=50051,
                skills_volume=str(Path.home() / ".claude/skills"),
                memory_volume=str(Path.home() / ".config/opencode/memory"),
            )
            for role in AgentRole
        }

        # P3: 后台 idle monitor 任务句柄（在第一次 async 调用时启动）
        self._idle_monitor_task: Optional[asyncio.Task] = None

        self._discover_existing_workers()
        logger.info(
            f"Leia Orchestrator v2.2 initialized "
            f"(idle_timeout={LEIA_IDLE_TIMEOUT}s)"
        )

    def _discover_existing_workers(self):
        """发现并注册已有的 leia-{role} 容器"""
        if not self.pool.docker_available:
            return
        for role in AgentRole:
            name = "leia-" + role.value
            try:
                c = self.pool.client.containers.get(name)
                if c.status == "running":
                    self.pool.containers[c.id] = {
                        "role": role.value,
                        "config": self.worker_configs[role],
                        "status": "running",
                        "created_at": datetime.now(),
                    }
                    self.pool.last_active[c.id] = datetime.now()
                    logger.info(f"Discovered worker: {name} id={c.id[:12]}")
            except Exception:
                pass

    def _ensure_idle_monitor(self):
        """P3: 确保 idle monitor 后台协程在运行（懒启动，避免 __init__ 时无 event loop）"""
        if self.pool.idle_timeout <= 0:
            return  # 常驻模式，不需要监控
        if self._idle_monitor_task is None or self._idle_monitor_task.done():
            try:
                loop = asyncio.get_running_loop()
                self._idle_monitor_task = loop.create_task(self.pool._idle_monitor())
                logger.info("Idle monitor task started")
            except RuntimeError:
                pass  # 没有 running loop（如 status 命令），跳过

    async def dispatch(self, role_str: str, task: str, context: str = "") -> TaskResult:
        """Dispatch a task to an Agent Worker container"""
        # P3: 懒启动 idle monitor
        self._ensure_idle_monitor()

        try:
            role = AgentRole(role_str)
        except ValueError:
            return TaskResult(
                task_id=str(uuid.uuid4()),
                agent_role=role_str,
                status="FAILED",
                output="",
                duration_ms=0,
                error=f"Unknown agent role: {role_str}",
            )

        task_id = str(uuid.uuid4())
        config = self.worker_configs[role]

        logger.info(f"Dispatching task to {role.value} (task_id: {task_id})")
        start_time = time.time()

        try:
            context_data = {"task": task, "context": context, "role": role.value}
            context_key = self.context_store.save(task_id, context_data)

            if not self.pool.docker_available:
                logger.info("Docker not available, using local mode")
                result = await self._process_local(role.value, task_id, context_data)
            else:
                # P3: ensure_worker 替代原有"查询+sleep(2)"逻辑
                worker_id = await self.pool.ensure_worker(role, config)
                worker_port = self.pool._get_worker_port(worker_id, config.port)
                worker_address = f"localhost:{worker_port}"

                result = await self._call_worker(worker_address, task_id, context_key, [])
                result.agent_role = role.value

                # P3: 任务完成后更新活跃时间（延长 idle 计时）
                self.pool.mark_active(worker_id)

            duration_ms = int((time.time() - start_time) * 1000)
            result.duration_ms = duration_ms

            # P0: 清理上下文
            self.context_store.cleanup(task_id)
            # P2: 记录指标
            self.metrics.record(role.value, result.status, duration_ms)

            self._save_result(result)
            logger.info(f"Task {task_id} completed in {duration_ms}ms [{result.status}]")
            return result

        except Exception as e:
            duration_ms = int((time.time() - start_time) * 1000)
            result = TaskResult(
                task_id=task_id,
                agent_role=role.value,
                status="FAILED",
                output="",
                duration_ms=duration_ms,
                error=str(e),
            )
            self.context_store.cleanup(task_id)
            self.metrics.record(role.value, "FAILED", duration_ms)
            self._save_result(result)
            logger.error(f"Task {task_id} failed: {e}")
            return result

    async def _process_local(self, role: str, task_id: str, context_data: dict) -> TaskResult:
        from agent_worker.main import AgentWorkerServicer
        worker = AgentWorkerServicer()
        self.context_store.save(task_id, context_data)
        worker.context_manager = None
        prompt = worker._build_prompt(role, context_data.get("task", ""), context_data.get("context", ""))
        result_text = await worker._process_with_llm(prompt)
        return TaskResult(task_id=task_id, agent_role=role, status="SUCCESS", output=result_text, duration_ms=100)

    async def _call_worker(
        self, worker_address: str, task_id: str, context_key: str, skills: List[str]
    ) -> TaskResult:
        try:
            channel = grpc.aio.insecure_channel(worker_address)
            stub = agent_pb2_grpc.AgentWorkerStub(channel)
            request = agent_pb2.TaskRequest(
                task_id=task_id,
                context_key=context_key,
                skills=skills,
                parameters={},
                timeout_seconds=300,
            )
            response = await stub.ExecuteTask(request, timeout=300)
            await channel.close()
            return TaskResult(
                task_id=response.task_id,
                agent_role="",
                status=response.status,
                output=response.result,
                duration_ms=response.execution_time_ms,
                error=response.error_message if response.status == "FAILED" else None,
            )
        except grpc.RpcError as e:
            raise RuntimeError(f"gRPC error: {e.code()} - {e.details()}")
        except Exception as e:
            raise RuntimeError(f"Worker call failed: {e}")

    async def pipeline(self, task: str, context: str = "") -> Dict[str, TaskResult]:
        """
        P1 并行 Pipeline: Researcher + Architect 并发 → merge → Coder → Reviewer
        """
        results = {}
        logger.info(f"Starting parallel pipeline for task: {task[:50]}...")

        print("\n--- Stage 1/3: Architect + Researcher (parallel) ---")
        arch_result, researcher_result = await asyncio.gather(
            self.dispatch("architect", task, context),
            self.dispatch("researcher", f"Research background for: {task}", context),
        )
        results["architect"] = arch_result
        results["researcher"] = researcher_result

        if arch_result.status != "SUCCESS":
            print("⚠️  Architect failed, aborting pipeline")
            return results

        research_summary = (
            researcher_result.output
            if researcher_result.status == "SUCCESS"
            else "(researcher unavailable)"
        )

        print("\n--- Stage 2/3: Coder ---")
        coder_context = (
            f"{context}\n\n"
            f"## Architect Design\n{arch_result.output}\n\n"
            f"## Research Background\n{research_summary}"
        )
        coder_result = await self.dispatch("coder", f"Implement: {task}", coder_context)
        results["coder"] = coder_result
        if coder_result.status != "SUCCESS":
            print("⚠️  Coder failed, aborting pipeline")
            return results

        print("\n--- Stage 3/3: Reviewer ---")
        review_context = (
            f"## Architect\n{arch_result.output}\n\n"
            f"## Research\n{research_summary}\n\n"
            f"## Coder\n{coder_result.output}"
        )
        review_result = await self.dispatch("reviewer", f"Audit: {task}", review_context)
        results["reviewer"] = review_result

        total_ms = sum(r.duration_ms for r in results.values())
        print(f"\n✅ Pipeline completed in {total_ms}ms")
        print(f"   Roles: {', '.join(f'{k}({v.status})' for k, v in results.items())}")

        self._save_pipeline_report(task, results)
        return results

    def _save_result(self, result: TaskResult):
        ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        filepath = RESULTS_DIR / f"{ts}_{result.agent_role}_{result.task_id[:8]}.json"
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump({
                "task_id": result.task_id,
                "agent_role": result.agent_role,
                "status": result.status,
                "output": result.output,
                "duration_ms": result.duration_ms,
                "error": result.error,
                "timestamp": result.timestamp,
            }, f, indent=2, ensure_ascii=False)

    def _save_pipeline_report(self, task: str, results: Dict[str, TaskResult]):
        ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        filepath = RESULTS_DIR / f"{ts}_pipeline_summary.json"
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump({
                "task": task,
                "timestamp": datetime.now().isoformat(),
                "total_duration_ms": sum(r.duration_ms for r in results.values()),
                "results": {
                    name: {"task_id": r.task_id, "status": r.status, "duration_ms": r.duration_ms, "error": r.error}
                    for name, r in results.items()
                },
            }, f, indent=2, ensure_ascii=False)

    def status(self):
        """展示 Orchestrator 状态，含 P3 idle 时间"""
        print("\n" + "=" * 65)
        print("🌟 Leia Orchestrator v2.2 - Status")
        print("=" * 65)

        mode = (
            f"on-demand (idle_timeout={LEIA_IDLE_TIMEOUT}s)"
            if LEIA_IDLE_TIMEOUT > 0
            else "persistent (idle_timeout=0)"
        )
        print(f"\n🔧 Mode: {mode}")

        print(f"\n📦 Container Pool:")
        print(f"   Pool Size: {self.pool.pool_size}")
        workers = self.pool.idle_status()
        print(f"   Active Workers: {len(workers)}")
        for w in workers:
            idle_info = (
                f"idle {w['idle_secs']}s, destroy_in {w['will_destroy_in']}s"
                if w["will_destroy_in"] >= 0
                else f"idle {w['idle_secs']}s"
            )
            print(f"   - {w['id']} ({w['role']}) [{idle_info}]")

        print(f"\n📂 Context Store:")
        print(f"   Redis: {'✅' if self.context_store.redis_available else '❌'}")
        print(f"   MinIO: {'✅' if self.context_store.minio_available else '❌'}")

        print(f"\n📊 Metrics:")
        stats = self.metrics.get_stats()
        if "error" in stats:
            print(f"   {stats['error']}")
        else:
            for role, s in stats.items():
                if role != "global" and s["total"] > 0:
                    print(f"   {role}: {s['total']} tasks, {s['success_rate']} success, avg {s['avg_ms']}ms")
        print()

    def print_metrics(self):
        print("\n" + "=" * 60)
        print("📊 Leia Metrics Report")
        print("=" * 60)
        stats = self.metrics.get_stats()
        if "error" in stats:
            print(f"  {stats['error']}")
            return
        print(f"\n  Total Tasks: {stats.get('global', {}).get('total', 0)}")
        print(f"\n  {'Role':<12} {'Total':>6} {'Success':>8} {'Fail':>6} {'Rate':>8} {'Avg(ms)':>9}")
        print(f"  {'-'*50}")
        for role in ["architect", "researcher", "coder", "reviewer"]:
            s = stats.get(role, {})
            if s.get("total", 0) > 0:
                print(f"  {role:<12} {s['total']:>6} {s['success']:>8} {s['fail']:>6} {s['success_rate']:>8} {s['avg_ms']:>9}")
        print()


async def main():
    import sys

    orch = LeiaOrchestratorV2()

    if len(sys.argv) < 2:
        print(__doc__)
        return

    cmd = sys.argv[1].lower()

    if cmd == "status":
        orch.status()

    elif cmd == "metrics":
        orch.print_metrics()

    elif cmd == "dispatch" and len(sys.argv) >= 4:
        role = sys.argv[2]
        task = " ".join(sys.argv[3:])
        result = await orch.dispatch(role, task)
        print(f"\n--- Result ---\n{result.output}")

    elif cmd == "pipeline" and len(sys.argv) >= 3:
        task = " ".join(sys.argv[2:])
        await orch.pipeline(task)

    elif cmd == "cleanup":
        orch.pool.cleanup_all()
        print("✅ Cleaned up all containers")

    else:
        print("Unknown command. Use: status, metrics, dispatch, pipeline, cleanup")


if __name__ == "__main__":
    asyncio.run(main())
