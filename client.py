import grpc
import logging
from typing import AsyncGenerator

from proto import agent_pb2, agent_pb2_grpc

logger = logging.getLogger(__name__)


class AgentWorkerClient:
    def __init__(self, address: str = "localhost:50051"):
        self.address = address
        self.channel = None
        self.stub = None

    async def connect(self):
        try:
            self.channel = grpc.aio.insecure_channel(self.address)
            self.stub = agent_pb2_grpc.AgentWorkerStub(self.channel)
            logger.info(f"Connected to Agent Worker at {self.address}")
        except Exception as e:
            logger.error(f"Failed to connect to Agent Worker: {e}")
            raise

    async def disconnect(self):
        if self.channel:
            await self.channel.close()

    async def execute_task(
        self,
        task_id: str,
        context_key: str,
        skills: list,
        parameters: dict = None,
        timeout: int = 30,
    ):
        if not self.stub:
            await self.connect()

        try:
            request = agent_pb2.TaskRequest(
                task_id=task_id,
                context_key=context_key,
                skills=skills,
                parameters=parameters or {},
                timeout_seconds=timeout,
            )

            response = await self.stub.ExecuteTask(request, timeout=timeout)
            return response

        except grpc.RpcError as e:
            logger.error(
                f"gRPC error during task execution: {e.code()} - {e.details()}"
            )
            raise
        except Exception as e:
            logger.error(f"Task execution failed: {e}")
            raise

    async def health_check(self):
        if not self.stub:
            await self.connect()

        try:
            request = agent_pb2.HealthRequest()
            response = await self.stub.HealthCheck(request, timeout=5)
            return response
        except Exception as e:
            logger.error(f"Health check failed: {e}")
            raise

    async def stream_context(
        self, context_key: str, offset: int = 0, length: int = 1024
    ):
        if not self.stub:
            await self.connect()

        try:
            request = agent_pb2.ContextRequest(
                context_key=context_key, offset=offset, length=length
            )

            async for chunk in self.stub.StreamContext(request):
                yield chunk

        except Exception as e:
            logger.error(f"Context streaming failed: {e}")
            raise

    async def retrieve_memory(self, query: str, top_k: int = 5, filters: dict = None):
        if not self.stub:
            await self.connect()

        try:
            request = agent_pb2.MemoryRequest(
                query=query, top_k=top_k, filters=filters or {}
            )

            response = await self.stub.RetrieveMemory(request)
            return response.items

        except Exception as e:
            logger.error(f"Memory retrieval failed: {e}")
            raise

    async def execute_skill(
        self, skill_name: str, parameters: dict = None, context_key: str = ""
    ):
        if not self.stub:
            await self.connect()

        try:
            request = agent_pb2.SkillRequest(
                skill_name=skill_name,
                parameters=parameters or {},
                context_key=context_key,
            )

            response = await self.stub.ExecuteSkill(request)
            return response

        except Exception as e:
            logger.error(f"Skill execution failed: {e}")
            raise
