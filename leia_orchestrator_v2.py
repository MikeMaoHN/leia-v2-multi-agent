#!/usr/bin/env python3
"""
Leia Orchestrator v2.0 - Container-Native Multi-Agent Orchestration

Architecture:
- Leia Orchestrator (常驻) + Agent Workers (按需拉起的容器)
- gRPC 通信协议
- Redis + MinIO 用于上下文传递
- Docker SDK 动态管理容器生命周期

Usage:
    python3 leia_orchestrator_v2.py dispatch architect "task"
    python3 leia_orchestrator_v2.py pipeline "task"
    python3 leia_orchestrator_v2.py status
"""

import asyncio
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

# Import gRPC stubs
from proto import agent_pb2, agent_pb2_grpc
import grpc

# Paths
LEIA_V2_DIR = Path(__file__).parent
LOGS_DIR = LEIA_V2_DIR / "logs"
RESULTS_DIR = LEIA_V2_DIR / "results"

for d in [LOGS_DIR, RESULTS_DIR]:
    d.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


class AgentRole(Enum):
    ARCHITECT = "architect"
    CODER = "coder"
    RESEARCHER = "researcher"
    REVIEWER = "reviewer"


@dataclass
class WorkerConfig:
    """Configuration for an Agent Worker container"""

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
    status: str  # SUCCESS, FAILED, TIMEOUT
    output: str
    duration_ms: int
    error: Optional[str] = None
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())


class ContainerPool:
    """
    Manages a pool of Agent Worker containers.
    Supports:
    - On-demand spawning
    - Warm pool (pre-warmed containers)
    - Health checking
    - Auto-cleanup
    - Fallback to local mode (no Docker)
    """

    def __init__(self, pool_size: int = 2):
        self.pool_size = pool_size
        self.containers: Dict[str, dict] = {}  # container_id -> info
        self.docker_available = False

        # Try to initialize Docker
        try:
            self.client = docker.from_env()
            self.client.ping()
            self.docker_available = True
            logger.info("Docker is available")
        except Exception as e:
            logger.warning(f"Docker not available, using local mode: {e}")
            self.client = None

        self.warm_pool: List[dict] = []

    def _get_worker_port(self, container_id: str, config_port: int) -> int:
        """Get the mapped host port for the container's gRPC port"""
        if not self.docker_available:
            return config_port  # Local mode uses default port

        try:
            container = self.client.containers.get(container_id)
            ports = container.attrs["NetworkSettings"]["Ports"]
            if f"{config_port}/tcp" in ports and ports[f"{config_port}/tcp"]:
                return int(ports[f"{config_port}/tcp"][0]["HostPort"])
        except Exception as e:
            logger.warning(f"Failed to get port for container {container_id}: {e}")
        return config_port

    def spawn_worker(self, role: AgentRole, config: WorkerConfig) -> str:
        """Spawn a new Agent Worker container"""
        try:
            container_id = f"worker-{role.value}-{uuid.uuid4().hex[:8]}"

            environment = {
                "AGENT_WORKER_PORT": str(config.port),
                "REDIS_HOST": os.getenv("REDIS_HOST", "host.docker.internal"),
                "MINIO_ENDPOINT": os.getenv(
                    "MINIO_ENDPOINT", "host.docker.internal:9000"
                ),
                "MINIO_ACCESS_KEY": os.getenv("MINIO_ACCESS_KEY", ""),
                "MINIO_SECRET_KEY": os.getenv("MINIO_SECRET_KEY", ""),
            }

            volumes = {}
            if config.skills_volume:
                volumes[config.skills_volume] = {"bind": "/app/skills", "mode": "ro"}
            if config.memory_volume:
                volumes[config.memory_volume] = {"bind": "/app/memory", "mode": "rw"}

            container = self.client.containers.run(
                image=config.image,
                name=container_id,
                detach=True,
                ports={"50051/tcp": config.port},
                environment=environment,
                volumes=volumes,
                mem_limit=config.memory_limit,
                cpus=str(config.cpu_limit),
                healthcheck={
                    "test": ["CMD", "python", "-m", "agent_worker.health"],
                    "interval": 30000000000,  # 30s
                    "timeout": 10000000000,  # 10s
                    "retries": 3,
                },
            )

            self.containers[container.id] = {
                "role": role.value,
                "config": config,
                "status": "running",
                "created_at": datetime.now(),
            }

            logger.info(f"Spawned worker {container_id} for role {role.value}")
            return container.id

        except DockerException as e:
            logger.error(f"Failed to spawn worker: {e}")
            raise

    def destroy_worker(self, container_id: str, force: bool = False):
        """Destroy an Agent Worker container"""
        try:
            container = self.client.containers.get(container_id)
            container.stop(timeout=10 if not force else 0)
            container.remove()

            if container_id in self.containers:
                del self.containers[container_id]

            logger.info(f"Destroyed worker {container_id}")

        except NotFound:
            logger.warning(f"Worker {container_id} not found, skipping cleanup")
        except DockerException as e:
            logger.error(f"Failed to destroy worker: {e}")
            if force:
                raise

    def get_healthy_worker(self, role: AgentRole) -> Optional[str]:
        """Get a healthy worker for the given role"""
        for cid, info in self.containers.items():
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
                    continue
        return None

    def cleanup_all(self):
        """Destroy all managed containers"""
        for cid in list(self.containers.keys()):
            self.destroy_worker(cid, force=True)
        logger.info("Cleaned up all workers")


class ContextStore:
    """
    Manages context storage using Redis (metadata) + MinIO (large objects).
    """

    def __init__(
        self,
        redis_host: str = "localhost",
        minio_endpoint: str = "localhost:9000",
        minio_access_key: str = "",
        minio_secret_key: str = "",
    ):
        self.contexts: Dict[str, dict] = {}

        # Try to initialize Redis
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

        # Try to initialize MinIO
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
            # Store in MinIO
            from minio.error import S3Error

            try:
                self.minio_client.put_object(
                    "leia-context",
                    context_key,
                    data_bytes,
                    len(data_bytes),
                    content_type="application/json",
                )
                logger.info(
                    f"Saved context {context_key} to MinIO ({len(data_bytes)} bytes)"
                )
            except S3Error as e:
                logger.error(f"Failed to save to MinIO: {e}, falling back to memory")
                self.contexts[context_key] = {
                    "data": data,
                    "created_at": datetime.now(),
                    "size": len(data_bytes),
                }
        else:
            # Fallback to in-memory
            self.contexts[context_key] = {
                "data": data,
                "created_at": datetime.now(),
                "size": len(data_bytes),
            }
            logger.info(
                f"Saved context {context_key} to memory ({len(data_bytes)} bytes)"
            )

        # Store metadata in Redis
        if self.redis_available and self.redis_client:
            try:
                self.redis_client.setex(
                    f"meta:{context_key}",
                    3600,
                    json.dumps(
                        {
                            "key": context_key,
                            "size": len(data_bytes),
                            "created_at": datetime.now().isoformat(),
                        }
                    ),
                )
            except Exception as e:
                logger.warning(f"Failed to save metadata to Redis: {e}")

        return context_key

    def get(self, context_key: str) -> dict:
        # Try MinIO first
        if self.minio_available and self.minio_client:
            from minio.error import S3Error

            try:
                response = self.minio_client.get_object("leia-context", context_key)
                data = json.loads(response.read().decode("utf-8"))
                response.close()
                response.release_conn()
                logger.info(f"Retrieved context {context_key} from MinIO")
                return data
            except S3Error:
                pass

        # Fallback to memory
        if context_key in self.contexts:
            logger.info(f"Retrieved context {context_key} from memory")
            return self.contexts[context_key]["data"]

        raise KeyError(f"Context not found: {context_key}")

    def cleanup(self, task_id: str):
        context_key = f"context-{task_id}"

        # Remove from MinIO
        if self.minio_available and self.minio_client:
            try:
                self.minio_client.remove_object("leia-context", context_key)
                logger.info(f"Removed context {context_key} from MinIO")
            except Exception:
                pass

        # Remove from Redis
        if self.redis_available and self.redis_client:
            try:
                self.redis_client.delete(f"meta:{context_key}")
            except Exception:
                pass

        # Remove from memory
        if context_key in self.contexts:
            del self.contexts[context_key]
            logger.info(f"Cleaned up context {context_key} from memory")


class LeiaOrchestratorV2:
    """
    Leia v2 Orchestrator with container-native scheduling.

    Features:
    - On-demand container spawning
    - gRPC communication with Agent Workers
    - Context management via Redis/MinIO
    - Skill and Memory integration
    - MCP Gateway proxy
    """

    def __init__(self, container_pool_size: int = 2):
        self.pool = ContainerPool(pool_size=container_pool_size)

        # Get configuration from environment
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

        self.worker_configs = {
            AgentRole.ARCHITECT: WorkerConfig(
                role=AgentRole.ARCHITECT,
                skills_volume=str(Path.home() / ".claude/skills"),
                memory_volume=str(Path.home() / ".config/opencode/memory"),
            ),
            AgentRole.CODER: WorkerConfig(
                role=AgentRole.CODER,
                skills_volume=str(Path.home() / ".claude/skills"),
                memory_volume=str(Path.home() / ".config/opencode/memory"),
            ),
            AgentRole.RESEARCHER: WorkerConfig(
                role=AgentRole.RESEARCHER,
                skills_volume=str(Path.home() / ".claude/skills"),
                memory_volume=str(Path.home() / ".config/opencode/memory"),
            ),
            AgentRole.REVIEWER: WorkerConfig(
                role=AgentRole.REVIEWER,
                skills_volume=str(Path.home() / ".claude/skills"),
                memory_volume=str(Path.home() / ".config/opencode/memory"),
            ),
        }

        logger.info("Leia Orchestrator v2.0 initialized")

    async def dispatch(self, role_str: str, task: str, context: str = "") -> TaskResult:
        """Dispatch a task to an Agent Worker container"""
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
            # 1. Save context to store
            context_data = {"task": task, "context": context, "role": role.value}
            context_key = self.context_store.save(task_id, context_data)

            # 2. Check if Docker is available
            if not self.pool.docker_available:
                # Local mode: process directly without container
                logger.info("Docker not available, using local mode")
                result = await self._process_local(role.value, task_id, context_data)
            else:
                # Container mode
                worker_id = self.pool.get_healthy_worker(role)
                if not worker_id:
                    logger.info(f"No healthy worker for {role.value}, spawning new one...")
                    worker_id = self.pool.spawn_worker(role, config)
                    await asyncio.sleep(2)

                worker_port = self.pool._get_worker_port(worker_id, config.port)
                worker_address = f"localhost:{worker_port}"

                result = await self._call_worker(worker_address, task_id, context_key, ["search_web"])
                result.agent_role = role.value

            duration_ms = int((time.time() - start_time) * 1000)
            self._save_result(result)
            logger.info(f"Task {task_id} completed in {duration_ms}ms")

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
            self._save_result(result)
            logger.error(f"Task {task_id} failed: {e}")
            return result

    async def _process_local(self, role: str, task_id: str, context_data: dict) -> TaskResult:
        """Process task locally without container (fallback mode)"""
        from agent_worker.main import AgentWorkerServicer
        
        # Create a local worker instance
        worker = AgentWorkerServicer()
        
        # Mock gRPC request
        from proto import agent_pb2
        
        request = agent_pb2.TaskRequest(
            task_id=task_id,
            context_key=context_data.get("task", "")[:100],  # Use task as key in local mode
            skills=[],
            parameters={},
            timeout_seconds=30,
        )
        
        class MockContext:
            pass
        
        # Store context in memory for local worker to retrieve
        self.context_store.save(task_id, context_data)
        
        # Mock context manager to use in-memory data
        worker.context_manager = None
        
        # Process directly
        prompt = worker._build_prompt(role, context_data.get("task", ""), context_data.get("context", ""))
        result_text = await worker._process_with_llm(prompt)
        
        return TaskResult(
            task_id=task_id,
            agent_role=role,
            status="SUCCESS",
            output=result_text,
            duration_ms=100,
        )


    async def _call_worker(
        self, worker_address: str, task_id: str, context_key: str, skills: List[str]
    ) -> TaskResult:
        """Call worker via gRPC"""
        try:
            channel = grpc.aio.insecure_channel(worker_address)
            stub = agent_pb2_grpc.AgentWorkerStub(channel)

            request = agent_pb2.TaskRequest(
                task_id=task_id,
                context_key=context_key,
                skills=skills,
                parameters={},
                timeout_seconds=30,
            )

            response = await stub.ExecuteTask(request, timeout=30)

            await channel.close()

            return TaskResult(
                task_id=response.task_id,
                agent_role="",  # Will be filled by caller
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
        Standard pipeline: Architect -> Coder -> Reviewer
        """
        results = {}

        logger.info(f"Starting pipeline for task: {task[:50]}...")

        # Stage 1: Architect
        print("\n--- Stage 1/3: Architect ---")
        arch_result = await self.dispatch("architect", task, context)
        results["architect"] = arch_result
        if arch_result.status != "SUCCESS":
            print("⚠️  Architect failed, aborting pipeline")
            return results

        # Stage 2: Coder
        print("\n--- Stage 2/3: Coder ---")
        coder_context = f"{context}\n\n## Architect Output\n{arch_result.output}"
        coder_result = await self.dispatch("coder", f"Implement: {task}", coder_context)
        results["coder"] = coder_result
        if coder_result.status != "SUCCESS":
            print("⚠️  Coder failed, aborting pipeline")
            return results

        # Stage 3: Reviewer
        print("\n--- Stage 3/3: Reviewer ---")
        review_context = (
            f"## Architect\n{arch_result.output}\n\n## Coder\n{coder_result.output}"
        )
        review_result = await self.dispatch(
            "reviewer", f"Audit: {task}", review_context
        )
        results["reviewer"] = review_result

        # Summary
        total_ms = sum(r.duration_ms for r in results.values())
        print(f"\n✅ Pipeline completed in {total_ms}ms")

        self._save_pipeline_report(task, results)
        return results

    def _save_result(self, result: TaskResult):
        """Save result to file"""
        ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        filename = f"{ts}_{result.agent_role}_{result.task_id[:8]}.json"
        filepath = RESULTS_DIR / filename

        data = {
            "task_id": result.task_id,
            "agent_role": result.agent_role,
            "status": result.status,
            "output": result.output,
            "duration_ms": result.duration_ms,
            "error": result.error,
            "timestamp": result.timestamp,
        }

        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

        logger.info(f"Saved result to {filepath}")

    def _save_pipeline_report(self, task: str, results: Dict[str, TaskResult]):
        """Save pipeline summary report"""
        ts = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        filepath = RESULTS_DIR / f"{ts}_pipeline_summary.json"

        data = {
            "task": task,
            "timestamp": datetime.now().isoformat(),
            "total_duration_ms": sum(r.duration_ms for r in results.values()),
            "results": {
                name: {
                    "task_id": r.task_id,
                    "status": r.status,
                    "duration_ms": r.duration_ms,
                    "error": r.error,
                }
                for name, r in results.items()
            },
        }

        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

        logger.info(f"Saved pipeline report to {filepath}")

    def status(self):
        """Show orchestrator status"""
        print("\n" + "=" * 60)
        print("🌟 Leia Orchestrator v2.0 - Status")
        print("=" * 60)

        print(f"\n📦 Container Pool:")
        print(f"   Pool Size: {self.pool.pool_size}")
        print(f"   Active Workers: {len(self.pool.containers)}")

        for cid, info in self.pool.containers.items():
            print(f"   - {cid[:12]} ({info['role']}, {info['status']})")

        print(f"\n📂 Context Store:")
        print(f"   Active Contexts: {len(self.context_store.contexts)}")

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
        print("Unknown command. Use: status, dispatch, pipeline, cleanup")


if __name__ == "__main__":
    asyncio.run(main())
