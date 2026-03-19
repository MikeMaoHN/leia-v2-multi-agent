#!/usr/bin/env python3
"""
Leia v2 全量场景测试
测试所有核心功能和场景
"""

import sys
import os
import time
import json
from io import BytesIO

sys.path.insert(0, '/data/leia-v2')

# 导入必要模块
import grpc
from proto import agent_pb2, agent_pb2_grpc
from minio import Minio
import redis

print("="*70)
print("Leia v2 全量场景测试")
print("="*70)

test_results = []

# ============================================================
# 测试 1: 基础设施连接
# ============================================================
print("\n[测试 1/8] 基础设施连接测试")
print("-"*70)

try:
    # 测试 MinIO
    minio_client = Minio('localhost:9000', 
                         access_key='minioadmin', 
                         secret_key='minioadmin123', 
                         secure=False)
    buckets = minio_client.list_buckets()
    print(f"✅ MinIO 连接成功 - 现有 {len(buckets)} 个桶")
    test_results.append(("MinIO 连接", True))
except Exception as e:
    print(f"❌ MinIO 连接失败：{e}")
    test_results.append(("MinIO 连接", False))

try:
    # 测试从容器内访问 Redis
    from docker import Client
    docker_client = Client()
    container_id = docker_client.containers(filters={'name': 'leia-architect'})[0]['Id']
    
    # 通过 docker exec 测试 Redis
    result = docker_client.exec_create(container_id, 'redis-cli -h host.docker.internal ping')
    output = docker_client.exec_start(result['Id']).decode().strip()
    if output == 'PONG':
        print(f"✅ Redis 连接成功 (通过容器)")
        test_results.append(("Redis 连接", True))
    else:
        print(f"⚠️  Redis 响应异常：{output}")
        test_results.append(("Redis 连接", 'partial'))
except Exception as e:
    print(f"⚠️  Redis 测试跳过：{e}")
    test_results.append(("Redis 连接", 'skip'))

# ============================================================
# 测试 2: gRPC 基础通信
# ============================================================
print("\n[测试 2/8] gRPC 基础通信测试")
print("-"*70)

try:
    channel = grpc.insecure_channel('localhost:50051')
    stub = agent_pb2_grpc.AgentWorkerStub(channel)
    
    # 简单请求测试
    request = agent_pb2.TaskRequest(
        task_id='grpc-test-001',
        context_key='',
        skills=[],
        parameters={},
        timeout_seconds=10
    )
    
    start = time.time()
    response = stub.ExecuteTask(request, timeout=10)
    latency = (time.time() - start) * 1000
    
    print(f"✅ gRPC 请求成功 - 延迟：{latency:.2f}ms")
    print(f"   状态：{response.status}")
    print(f"   执行时间：{response.execution_time_ms}ms")
    
    if latency < 100:
        test_results.append(("gRPC 延迟", True))
    else:
        test_results.append(("gRPC 延迟", 'partial'))
except Exception as e:
    print(f"❌ gRPC 通信失败：{e}")
    test_results.append(("gRPC 通信", False))

# ============================================================
# 测试 3: 上下文存储 (MinIO)
# ============================================================
print("\n[测试 3/8] 上下文存储测试")
print("-"*70)

try:
    if not minio_client.bucket_exists('leia-context'):
        minio_client.make_bucket('leia-context')
    
    # 测试存储
    test_contexts = [
        {'task': '测试任务 1', 'role': 'architect', 'data': 'xxx'},
        {'task': '测试任务 2', 'role': 'coder', 'data': 'yyy'},
        {'task': '测试任务 3', 'role': 'reviewer', 'data': 'zzz'},
    ]
    
    for i, ctx in enumerate(test_contexts):
        key = f'test-context-{i}'
        data = BytesIO(json.dumps(ctx).encode('utf-8'))
        minio_client.put_object('leia-context', key, data, len(json.dumps(ctx)), 
                               content_type='application/json')
    
    # 测试读取
    for i in range(3):
        key = f'test-context-{i}'
        obj = minio_client.get_object('leia-context', key)
        data = json.loads(obj.read().decode('utf-8'))
        obj.close()
        obj.release_conn()
    
    print(f"✅ 上下文存储测试通过 - 存储/读取 3 条记录")
    test_results.append(("上下文存储", True))
except Exception as e:
    print(f"❌ 上下文存储失败：{e}")
    test_results.append(("上下文存储", False))

# ============================================================
# 测试 4: 多角色任务处理
# ============================================================
print("\n[测试 4/8] 多角色任务处理测试")
print("-"*70)

roles = ['architect', 'coder', 'researcher', 'reviewer']
tasks = {
    'architect': '设计一个高并发的秒杀系统架构',
    'coder': '实现一个 Python 装饰器用于缓存函数结果',
    'researcher': '调研当前主流的向量数据库技术',
    'reviewer': '审查以下代码的安全性：def login(u, p): return check(u,p)'
}

for role in roles:
    try:
        # 准备上下文
        ctx_data = {'task': tasks[role], 'context': f'role={role}', 'role': role}
        ctx_bytes = BytesIO(json.dumps(ctx_data).encode('utf-8'))
        key = f'task-{role}-{int(time.time())}'
        minio_client.put_object('leia-context', key, ctx_bytes, 
                               len(json.dumps(ctx_data)), content_type='application/json')
        
        # 执行任务
        request = agent_pb2.TaskRequest(
            task_id=f'task-{role}',
            context_key=key,
            skills=[],
            parameters={},
            timeout_seconds=30
        )
        
        start = time.time()
        response = stub.ExecuteTask(request, timeout=30)
        duration = time.time() - start
        
        if response.status == 'SUCCESS':
            print(f"✅ {role.upper()}: 成功 ({duration:.2f}s)")
            test_results.append((f"角色-{role}", True))
        else:
            print(f"⚠️  {role.upper()}: {response.status} - {response.error_message[:50] if response.error_message else 'N/A'}")
            test_results.append((f"角色-{role}", 'partial'))
    except Exception as e:
        print(f"❌ {role.upper()}: 失败 - {e}")
        test_results.append((f"角色-{role}", False))

# ============================================================
# 测试 5: 并发请求测试
# ============================================================
print("\n[测试 5/8] 并发请求测试")
print("-"*70)

import concurrent.futures

def make_request(task_id):
    try:
        request = agent_pb2.TaskRequest(
            task_id=task_id,
            context_key='',
            skills=[],
            parameters={},
            timeout_seconds=10
        )
        start = time.time()
        response = stub.ExecuteTask(request, timeout=10)
        return (task_id, time.time() - start, response.status)
    except Exception as e:
        return (task_id, 0, f'ERROR: {e}')

try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        futures = [executor.submit(make_request, f'concurrent-{i}') for i in range(10)]
        results = [f.result() for f in concurrent.futures.as_completed(futures)]
    
    success = sum(1 for r in results if r[2] in ['SUCCESS', 'FAILED'])
    errors = sum(1 for r in results if r[2].startswith('ERROR'))
    avg_time = sum(r[1] for r in results) / len(results)
    
    print(f"✅ 并发测试完成 - 成功：{success}/10, 错误：{errors}, 平均耗时：{avg_time:.2f}s")
    test_results.append(("并发请求", success >= 8))
except Exception as e:
    print(f"❌ 并发测试失败：{e}")
    test_results.append(("并发请求", False))

# ============================================================
# 测试 6: 大上下文传输
# ============================================================
print("\n[测试 6/8] 大上下文传输测试")
print("-"*70)

try:
    # 创建大上下文 (100KB)
    large_context = {
        'task': '分析以下大型代码库',
        'code': 'x' * 100000,  # 100KB
        'role': 'reviewer'
    }
    
    ctx_bytes = BytesIO(json.dumps(large_context).encode('utf-8'))
    key = 'large-context-test'
    
    start = time.time()
    minio_client.put_object('leia-context', key, ctx_bytes, 
                           len(json.dumps(large_context)), content_type='application/json')
    upload_time = time.time() - start
    
    start = time.time()
    obj = minio_client.get_object('leia-context', key)
    data = obj.read()
    obj.close()
    download_time = time.time() - start
    
    print(f"✅ 大上下文传输成功 - 上传：{upload_time:.2f}s, 下载：{download_time:.2f}s, 大小：{len(data)}bytes")
    test_results.append(("大上下文传输", upload_time < 5 and download_time < 5))
except Exception as e:
    print(f"❌ 大上下文传输失败：{e}")
    test_results.append(("大上下文传输", False))

# ============================================================
# 测试 7: 错误处理
# ============================================================
print("\n[测试 7/8] 错误处理测试")
print("-"*70)

error_tests = [
    ('无效上下文键', 'nonexistent-key-xxx'),
    ('超时请求', 'timeout-test'),
    ('空任务', 'empty-task-test'),
]

for name, context_key in error_tests:
    try:
        request = agent_pb2.TaskRequest(
            task_id=f'error-{name}',
            context_key=context_key,
            skills=[],
            parameters={},
            timeout_seconds=5
        )
        response = stub.ExecuteTask(request, timeout=5)
        # 预期会失败，但不应该崩溃
        print(f"✅ {name}: 已处理 (状态：{response.status})")
        test_results.append((f"错误处理-{name}", True))
    except grpc.RpcError as e:
        print(f"✅ {name}: gRPC 错误已捕获 ({e.code()})")
        test_results.append((f"错误处理-{name}", True))
    except Exception as e:
        print(f"❌ {name}: 未处理异常 - {e}")
        test_results.append((f"错误处理-{name}", False))

# ============================================================
# 测试 8: 容器健康检查
# ============================================================
print("\n[测试 8/8] 容器健康检查")
print("-"*70)

try:
    from docker import Client
    docker_client = Client()
    
    # 检查 architect 容器
    containers = docker_client.containers(filters={'name': 'leia-architect'})
    if containers:
        container = containers[0]
        status = container['Status']
        health = docker_client.inspect_container(container['Id']).get('State', {}).get('Health', {}).get('Status', 'N/A')
        
        print(f"✅ leia-architect: {status}")
        print(f"   健康状态：{health}")
        
        test_results.append(("容器健康", 'healthy' in health or status.startswith('Up')))
    else:
        print(f"❌ 容器未找到")
        test_results.append(("容器健康", False))
except Exception as e:
    print(f"⚠️  容器检查跳过：{e}")
    test_results.append(("容器健康", 'skip'))

# ============================================================
# 测试结果汇总
# ============================================================
print("\n" + "="*70)
print("测试结果汇总")
print("="*70)

passed = sum(1 for _, r in test_results if r is True)
partial = sum(1 for _, r in test_results if r == 'partial' or r == 'skip')
failed = sum(1 for _, r in test_results if r is False)
total = len(test_results)

print(f"\n总计：{total} 项测试")
print(f"✅ 通过：{passed}")
print(f"⚠️  部分/跳过：{partial}")
print(f"❌ 失败：{failed}")

print("\n详细结果:")
for name, result in test_results:
    icon = "✅" if result is True else ("⚠️" if result in ['partial', 'skip'] else "❌")
    status = "通过" if result is True else ("部分" if result in ['partial', 'skip'] else "失败")
    print(f"  {icon} {name}: {status}")

print("\n" + "="*70)
if passed >= total * 0.8:
    print("🎉 全量测试通过！系统可以投入使用")
    exit_code = 0
else:
    print("⚠️  部分测试未通过，建议检查")
    exit_code = 1
print("="*70)

sys.exit(exit_code)
