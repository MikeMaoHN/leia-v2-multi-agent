"""
Agent Worker - 多角色 Agent 容器服务
支持角色：architect, coder, researcher, reviewer
"""

import asyncio
import grpc
import logging
import os
import time
from concurrent import futures
from typing import Dict, Any

import redis
from minio import Minio
from minio.error import S3Error

from proto import agent_pb2_grpc, agent_pb2
from agent_worker.context_manager import ContextManager
from agent_worker.mcp_proxy import MCPProxy
from agent_worker.memory_service import MemoryService
from agent_worker.skill_loader import SkillLoader
from agent_worker.llm_client import get_llm_client, LLMClient
from agent_worker.health import HealthServicer

logging.basicConfig(
    level=logging.INFO, 
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


class AgentWorkerServicer(agent_pb2_grpc.AgentWorkerServicer):
    """Agent Worker 服务"""
    
    def __init__(self):
        # 环境配置
        redis_host = os.getenv("REDIS_HOST", "localhost")
        minio_endpoint = os.getenv("MINIO_ENDPOINT", "localhost:9000")
        minio_access_key = os.getenv("MINIO_ACCESS_KEY", "minioadmin")
        minio_secret_key = os.getenv("MINIO_SECRET_KEY", "minioadmin123")
        
        self.agent_role = os.getenv("AGENT_ROLE", "architect")
        self.dashscope_api_key = os.getenv("DASHSCOPE_API_KEY", "")
        self.skills_dir = os.getenv("SKILLS_DIR", "/app/skills")
        
        # 技能按需挂载
        self.skills_volume = os.getenv("SKILLS_VOLUME", "")  # 格式：/host/path:/app/skills
        
        logger.info(f"Agent Worker 初始化 - 角色：{self.agent_role}")
        logger.info(f"技能目录：{self.skills_dir}")
        
        # 初始化 Redis
        self.redis_client = None
        self.redis_available = False
        try:
            self.redis_client = redis.Redis(host=redis_host, port=6379, decode_responses=True)
            self.redis_client.ping()
            logger.info(f"✅ Redis 已连接：{redis_host}:6379")
            self.redis_available = True
        except Exception as e:
            logger.warning(f"⚠️  Redis 不可用：{e}")
        
        # 初始化 MinIO
        self.minio_client = None
        self.minio_available = False
        try:
            self.minio_client = Minio(
                minio_endpoint,
                access_key=minio_access_key,
                secret_key=minio_secret_key,
                secure=False,
            )
            if not self.minio_client.bucket_exists("leia-context"):
                self.minio_client.make_bucket("leia-context")
            logger.info(f"✅ MinIO 已连接：{minio_endpoint}")
            self.minio_available = True
        except Exception as e:
            logger.warning(f"⚠️  MinIO 不可用：{e}")
        
        # 初始化服务
        self.context_manager = ContextManager(self.minio_client, self.redis_client) if self.minio_available else None
        self.mcp_proxy = MCPProxy()
        self.memory_service = MemoryService()
        self.skill_loader = SkillLoader(self.skills_dir)
        
        # 初始化 LLM 客户端
        self.llm_client = get_llm_client(self.dashscope_api_key)
        
        logger.info(f"✅ Agent Worker ({self.agent_role}) 初始化完成")

    async def ExecuteTask(self, request, context):
        """执行任务"""
        start_time = time.time()
        
        try:
            logger.info(f"收到任务：{request.task_id} (角色：{self.agent_role})")
            
            # 获取上下文
            context_data = {}
            if self.context_manager:
                try:
                    context_data = await self.context_manager.get_context(request.context_key)
                except Exception as e:
                    logger.warning(f"无法获取上下文：{e}")
                    context_data = {"task": request.context_key, "context": ""}
            
            task = context_data.get("task", "")
            context_text = context_data.get("context", "")
            role_context = context_data.get("role", self.agent_role)
            
            # 执行技能 (如果有指定)
            if request.skills:
                logger.info(f"执行技能：{request.skills}")
                results = []
                for skill_name in request.skills:
                    try:
                        result = await self.skill_loader.execute_skill(
                            skill_name=skill_name,
                            parameters=dict(request.parameters),
                            context=context_data,
                            role=self.agent_role
                        )
                        results.append(f"{skill_name}: {str(result)[:200]}")
                    except Exception as e:
                        logger.error(f"技能执行失败 {skill_name}: {e}")
                        results.append(f"{skill_name}: FAILED - {str(e)}")
                
                result_text = "\n".join(results)
            else:
                # 使用 LLM 处理任务
                logger.info(f"使用 LLM 处理任务 (角色：{self.agent_role})")
                result_text = await self.llm_client.generate(
                    role=self.agent_role,
                    prompt=task,
                    context={"context": context_text, "role": role_context}
                )
            
            execution_time_ms = int((time.time() - start_time) * 1000)
            
            response = agent_pb2.TaskResponse(
                task_id=request.task_id,
                status="SUCCESS",
                result=result_text,
                execution_time_ms=execution_time_ms,
            )
            
            logger.info(f"任务完成：{request.task_id} ({execution_time_ms}ms)")
            return response
            
        except Exception as e:
            logger.error(f"任务执行失败：{e}")
            execution_time_ms = int((time.time() - start_time) * 1000)
            return agent_pb2.TaskResponse(
                task_id=request.task_id,
                status="FAILED",
                error_message=str(e),
                execution_time_ms=execution_time_ms,
            )

    async def StreamContext(self, request, context):
        """流式上下文传输"""
        try:
            if self.context_manager:
                async for chunk in self.context_manager.stream_context(
                    request.context_key, request.offset, request.length
                ):
                    yield chunk
            else:
                context.abort(grpc.StatusCode.UNAVAILABLE, "Context manager not available")
        except Exception as e:
            logger.error(f"流式上下文失败：{e}")
            context.abort(grpc.StatusCode.INTERNAL, str(e))

    async def HealthCheck(self, request, context):
        """健康检查"""
        try:
            if self.redis_available:
                self.redis_client.ping()
            if self.minio_available:
                self.minio_client.list_buckets()
            
            return agent_pb2.HealthResponse(
                status=agent_pb2.HealthResponse.SERVING,
                message="All services healthy"
            )
        except Exception as e:
            return agent_pb2.HealthResponse(
                status=agent_pb2.HealthResponse.NOT_SERVING,
                message=str(e)
            )

    async def ExecuteSkill(self, request, context):
        """执行单个技能"""
        try:
            # MCP 权限检查
            if not self.mcp_proxy.is_tool_allowed(request.skill_name):
                return agent_pb2.SkillResponse(
                    success=False,
                    error_message=f"Skill '{request.skill_name}' is not allowed"
                )
            
            result = await self.skill_loader.execute_skill(
                skill_name=request.skill_name,
                parameters=dict(request.parameters),
                context={"context_key": request.context_key},
                role=self.agent_role
            )
            
            return agent_pb2.SkillResponse(
                result=str(result),
                success=True
            )
        except Exception as e:
            return agent_pb2.SkillResponse(
                success=False,
                error_message=str(e)
            )

    async def RetrieveMemory(self, request, context):
        """检索记忆"""
        try:
            items = await self.memory_service.search(
                query=request.query,
                top_k=request.top_k,
                filters=dict(request.filters)
            )
            
            memory_items = [
                agent_pb2.MemoryItem(
                    id=item["id"],
                    content=item["content"],
                    similarity_score=item["similarity_score"],
                    metadata=item.get("metadata", {}),
                )
                for item in items
            ]
            
            return agent_pb2.MemoryResponse(items=memory_items)
        except Exception as e:
            return agent_pb2.MemoryResponse(error_message=str(e))


async def serve():
    """启动服务"""
    server = grpc.aio.server(futures.ThreadPoolExecutor(max_workers=10))
    
    agent_pb2_grpc.add_AgentWorkerServicer_to_server(AgentWorkerServicer(), server)
    agent_pb2_grpc.add_HealthServicer_to_server(HealthServicer(), server)
    
    port = os.getenv("AGENT_WORKER_PORT", "50051")
    server.add_insecure_port(f"[::]:{port}")
    
    logger.info(f"🚀 启动 Agent Worker ({os.getenv('AGENT_ROLE', 'unknown')}) 端口：{port}")
    
    await server.start()
    await server.wait_for_termination()


if __name__ == "__main__":
    asyncio.run(serve())
