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

if __name__ == '__main__':
    import sys
    import socket
    try:
        s = socket.socket()
        s.settimeout(5)
        s.connect(('localhost', 50051))
        s.close()
        sys.exit(0)
    except Exception as e:
        print(f'Health check failed: {e}', file=sys.stderr)
        sys.exit(1)
