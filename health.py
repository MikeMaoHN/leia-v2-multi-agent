import grpc
import logging

# Import from proto package
from proto import agent_pb2, agent_pb2_grpc

logger = logging.getLogger(__name__)


class HealthServicer(agent_pb2_grpc.HealthServicer):
    async def Check(self, request, context):
        return agent_pb2.HealthResponse(
            status=agent_pb2.HealthResponse.SERVING, message="OK"
        )

    async def Watch(self, request, context):
        yield agent_pb2.HealthResponse(
            status=agent_pb2.HealthResponse.SERVING, message="OK"
        )
