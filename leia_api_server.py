#!/usr/bin/env python3
"""
Leia API Server v2.2
轻量 HTTP 服务，将 Orchestrator 的 pipeline/dispatch/status/metrics 暴露为 REST API。
由 PM2 管理守护，确保崩溃后自动重启。

Endpoints:
  POST /dispatch   {"role": "...", "task": "...", "context": ""}
  POST /pipeline   {"task": "...", "context": ""}
  GET  /status     容器池 + idle 状态 + 指标
  GET  /metrics    Redis 指标详情
  GET  /health     健康检查
"""

import asyncio
import json
import logging
import os
import time
from aiohttp import web

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

_orchestrator = None

def get_orchestrator():
    global _orchestrator
    if _orchestrator is None:
        from leia_orchestrator_v2 import LeiaOrchestratorV2
        _orchestrator = LeiaOrchestratorV2()
    return _orchestrator


async def handle_health(request):
    return web.json_response({"status": "ok", "version": "2.2", "ts": time.time()})


async def handle_status(request):
    orch = get_orchestrator()
    pool = orch.pool
    # P3: idle_status() 包含 idle_secs 和 will_destroy_in
    workers = pool.idle_status()
    metrics = orch.metrics.get_stats()
    return web.json_response({
        "pool": {
            "pool_size": pool.pool_size,
            "active": len(workers),
            "idle_timeout": pool.idle_timeout,
            "workers": workers,
        },
        "context_store": {
            "redis": orch.context_store.redis_available,
            "minio": orch.context_store.minio_available,
            "in_memory": len(orch.context_store.contexts),
        },
        "metrics": metrics,
    })


async def handle_metrics(request):
    orch = get_orchestrator()
    return web.json_response(orch.metrics.get_stats())


async def handle_dispatch(request):
    try:
        body = await request.json()
    except Exception:
        raise web.HTTPBadRequest(reason="Invalid JSON")

    role = body.get("role", "").strip()
    task = body.get("task", "").strip()
    context = body.get("context", "")

    if not role or not task:
        raise web.HTTPBadRequest(reason="'role' and 'task' are required")

    orch = get_orchestrator()
    logger.info(f"[API] dispatch role={role} task={task[:60]}")
    result = await orch.dispatch(role, task, context)

    return web.json_response({
        "task_id": result.task_id,
        "agent_role": result.agent_role,
        "status": result.status,
        "output": result.output,
        "duration_ms": result.duration_ms,
        "error": result.error,
        "timestamp": result.timestamp,
    })


async def handle_pipeline(request):
    try:
        body = await request.json()
    except Exception:
        raise web.HTTPBadRequest(reason="Invalid JSON")

    task = body.get("task", "").strip()
    context = body.get("context", "")

    if not task:
        raise web.HTTPBadRequest(reason="'task' is required")

    orch = get_orchestrator()
    logger.info(f"[API] pipeline task={task[:60]}")
    results = await orch.pipeline(task, context)

    return web.json_response({
        name: {
            "task_id": r.task_id,
            "status": r.status,
            "output": r.output,
            "duration_ms": r.duration_ms,
            "error": r.error,
        }
        for name, r in results.items()
    })


def create_app():
    app = web.Application()
    app.router.add_get("/health", handle_health)
    app.router.add_get("/status", handle_status)
    app.router.add_get("/metrics", handle_metrics)
    app.router.add_post("/dispatch", handle_dispatch)
    app.router.add_post("/pipeline", handle_pipeline)
    return app


if __name__ == "__main__":
    port = int(os.getenv("LEIA_API_PORT", "8088"))
    logger.info(f"Starting Leia API Server v2.2 on port {port}")
    web.run_app(create_app(), host="0.0.0.0", port=port)
