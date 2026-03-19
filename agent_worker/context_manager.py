import io
import io
import json
import logging
from typing import Optional, AsyncGenerator

import redis
from minio import Minio
from minio.error import S3Error

from proto import agent_pb2

logger = logging.getLogger(__name__)


class ContextManager:
    def __init__(self, minio_client: Minio, redis_client: redis.Redis):
        self.minio = minio_client
        self.redis = redis_client
        self.bucket_name = "leia-context"

    async def save_context(self, task_id: str, data: dict):
        object_name = f"contexts/{task_id}.json"

        try:
            data_bytes = json.dumps(data).encode("utf-8")
            self.minio.put_object(
                self.bucket_name,
                object_name,
                data_bytes,
                len(data_bytes),
                content_type="application/json",
            )

            self.redis.setex(
                f"meta:{task_id}",
                3600,
                json.dumps({"key": object_name, "size": len(data_bytes)}),
            )

            logger.info(f"Saved context for task {task_id}")

        except Exception as e:
            logger.error(f"Failed to save context: {e}")
            raise

    async def get_context(self, context_key: str) -> dict:
        try:
            response = self.minio.get_object(self.bucket_name, context_key)
            data = json.loads(response.read().decode("utf-8"))
            response.close()
            response.release_conn()

            logger.info(f"Retrieved context: {context_key}")
            return data

        except S3Error as e:
            logger.error(f"Failed to retrieve context from MinIO: {e}")
            raise
        except Exception as e:
            logger.error(f"Failed to parse context: {e}")
            raise

    async def get_context_fragment(self, task_id: str, key: str):
        cached = self.redis.get(f"frag:{task_id}:{key}")
        if cached:
            return json.loads(cached)

        try:
            context_data = await self.get_context(self.redis.get(f"meta:{task_id}"))
            fragment = context_data.get(key)

            if fragment:
                self.redis.setex(f"frag:{task_id}:{key}", 300, json.dumps(fragment))

            return fragment

        except Exception as e:
            logger.error(f"Failed to get context fragment: {e}")
            raise

    async def stream_context(
        self, context_key: str, offset: int = 0, length: int = 1024
    ) -> AsyncGenerator[agent_pb2.ContextChunk, None]:
        try:
            response = self.minio.get_object(self.bucket_name, context_key)

            buffer = response.read(length)
            current_offset = offset

            while buffer:
                chunk = agent_pb2.ContextChunk(
                    data=buffer,
                    offset=current_offset,
                    is_last_chunk=len(buffer) < length,
                )
                yield chunk

                if chunk.is_last_chunk:
                    break

                buffer = response.read(length)
                current_offset += len(buffer)

            response.close()
            response.release_conn()

        except Exception as e:
            logger.error(f"Failed to stream context: {e}")
            raise

    async def cleanup_context(self, task_id: str):
        try:
            meta = self.redis.get(f"meta:{task_id}")
            if meta:
                meta_data = json.loads(meta)
                object_key = meta_data.get("key")

                if object_key:
                    self.minio.remove_object(self.bucket_name, object_key)

                self.redis.delete(f"meta:{task_id}")

            logger.info(f"Cleaned up context for task {task_id}")

        except Exception as e:
            logger.error(f"Failed to cleanup context: {e}")
