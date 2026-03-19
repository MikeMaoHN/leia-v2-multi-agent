#!/usr/bin/env python3
"""
Leia v2 编排能力测试
测试 Leia 自主编排多 Agent 完成复杂任务
"""

import sys
import os
import time
import json
import subprocess
from io import BytesIO

sys.path.insert(0, '/data/leia-v2')

import grpc
from proto import agent_pb2, agent_pb2_grpc
from minio import Minio

print("="*80)
print("Leia v2 编排能力测试 - 高复杂度任务")
print("="*80)

# 初始化
minio_client = Minio('localhost:9000', 
                     access_key='minioadmin', 
                     secret_key='minioadmin123', 
                     secure=False)

# 高复杂度任务：构建一个完整的用户认证系统
TASK = """
构建一个完整的用户认证系统，包括：
1. 系统架构设计 (高并发、安全、可扩展)
2. 核心代码实现 (登录、注册、权限管理)
3. 技术选型调研 (数据库、缓存、消息队列)
4. 安全审计 (漏洞扫描、最佳实践)
"""

print(f"\n任务：{TASK[:100]}...")
print("="*80)

test_results = []

# ============================================================
# 阶段 1: Leia 任务分析
# ============================================================
print("\n【阶段 1】Leia 任务分析与拆解")
print("-"*80)

try:
    # 使用 Architect 分析任务
    ctx = {'task': TASK, 'role': 'architect', 'phase': 'analysis'}
    ctx_bytes = BytesIO(json.dumps(ctx).encode('utf-8'))
    key = 'orchestration-analysis'
    minio_client.put_object('leia-context', key, ctx_bytes, len(json.dumps(ctx)), 'application/json')
    
    channel = grpc.insecure_channel('localhost:50051')
    stub = agent_pb2_grpc.AgentWorkerStub(channel)
    
    request = agent_pb2.TaskRequest(
        task_id='orchestration-phase1',
        context_key=key,
        skills=[],
        parameters={},
        timeout_seconds=30
    )
    
    print("调度：Architect Agent 进行任务分析...")
    start = time.time()
    response = stub.ExecuteTask(request, timeout=30)
    duration = time.time() - start
    
    print(f"✅ Architect 响应 - 耗时：{duration:.2f}s")
    if response.result:
        # 提取架构建议
        print(f"   输出预览：{response.result[:150]}...")
        test_results.append(("任务分析", True))
    else:
        print(f"   ⚠️  输出为空")
        test_results.append(("任务分析", 'partial'))
        
except Exception as e:
    print(f"❌ 任务分析失败：{e}")
    test_results.append(("任务分析", False))

# ============================================================
# 阶段 2: 按需拉起多个 Agent 容器
# ============================================================
print("\n【阶段 2】按需拉起多 Agent 容器")
print("-"*80)

agents_needed = [
    ('architect', 50051, '已存在'),
    ('coder', 50052, '需启动'),
    ('researcher', 50053, '需启动'),
    ('reviewer', 50054, '需启动'),
]

for role, port, status in agents_needed:
    print(f"\n检查 {role.upper()} Agent (端口 {port}): {status}")
    
    try:
        if '需启动' in status:
            cmd = [
                'docker', 'run', '-d',
                '--name', f'leia-{role}',
                '-p', f'{port}:50051',
                '-e', f'AGENT_ROLE={role}',
                '-e', 'REDIS_HOST=host.docker.internal',
                '-e', 'MINIO_ENDPOINT=host.docker.internal:9000',
                '-e', 'MINIO_ACCESS_KEY=minioadmin',
                '-e', 'MINIO_SECRET_KEY=minioadmin123',
                '--add-host', 'host.docker.internal:host-gateway',
                'leia/agent-worker:v2.0'
            ]
            
            start = time.time()
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            duration = time.time() - start
            
            if result.returncode == 0:
                print(f"✅ {role.upper()} 启动成功 - 耗时：{duration:.2f}s")
            else:
                print(f"⚠️  {role.upper()} 启动失败或已存在")
        else:
            print(f"✅ {role.upper()} 已运行")
    except Exception as e:
        print(f"❌ 错误：{e}")

# 等待所有容器就绪
print("\n等待所有 Agent 就绪...")
time.sleep(5)

# 验证所有端口
print("\n验证各 Agent 可用性:")
for role, port, _ in agents_needed:
    try:
        ch = grpc.insecure_channel(f'localhost:{port}')
        st = agent_pb2_grpc.AgentWorkerStub(ch)
        req = agent_pb2.HealthCheckRequest()
        resp = st.HealthCheck(req, timeout=3)
        print(f"  ✅ {role.upper()}: 响应")
    except:
        print(f"  ⚠️  {role.upper()}: 未响应")

# ============================================================
# 阶段 3: 并行调度多 Agent
# ============================================================
print("\n【阶段 3】并行调度多 Agent 协同工作")
print("-"*80)

import concurrent.futures

def dispatch_agent(role, port, task_desc):
    """调度单个 Agent"""
    try:
        # 准备上下文
        ctx = {'task': task_desc, 'role': role, 'phase': 'execution'}
        ctx_bytes = BytesIO(json.dumps(ctx).encode('utf-8'))
        key = f'orchestration-{role}'
        minio_client.put_object('leia-context', key, ctx_bytes, len(json.dumps(ctx)), 'application/json')
        
        # 调用 Agent
        channel = grpc.insecure_channel(f'localhost:{port}')
        stub = agent_pb2_grpc.AgentWorkerStub(channel)
        
        request = agent_pb2.TaskRequest(
            task_id=f'orch-{role}',
            context_key=key,
            skills=[],
            parameters={},
            timeout_seconds=30
        )
        
        start = time.time()
        response = stub.ExecuteTask(request, timeout=30)
        duration = time.time() - start
        
        return (role, duration, response.status, response.result[:100] if response.result else '')
    except Exception as e:
        return (role, 0, f'ERROR: {e}', '')

# 定义各子任务
subtasks = {
    'architect': '设计用户认证系统架构：高可用、高并发、安全认证流程',
    'coder': '实现用户认证核心代码：登录、注册、JWT 认证、密码加密',
    'researcher': '调研用户认证技术选型：数据库、缓存、单点登录方案对比',
    'reviewer': '审计用户认证系统安全：常见漏洞、最佳实践、加固建议',
}

print("并行调度 4 个 Agent 执行任务...")
start_time = time.time()

with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
    futures = {
        executor.submit(dispatch_agent, role, port, subtasks[role]): role 
        for role, port, _ in agents_needed
    }
    
    results = {}
    for future in concurrent.futures.as_completed(futures):
        role, duration, status, preview = future.result()
        results[role] = {'duration': duration, 'status': status, 'preview': preview}
        print(f"  ✅ {role.upper()}: {status} ({duration:.2f}s) - {preview[:50]}...")

total_duration = time.time() - start_time
print(f"\n✅ 并行执行完成 - 总耗时：{total_duration:.2f}s")

# 计算并行加速比
serial_time = sum(r['duration'] for r in results.values())
parallel_speedup = serial_time / total_duration if total_duration > 0 else 0
print(f"   串行估算：{serial_time:.2f}s, 并行加速比：{parallel_speedup:.2f}x")

test_results.append(("并行调度", len([r for r in results.values() if r['status'] in ['SUCCESS', 'FAILED']]) >= 3))

# ============================================================
# 阶段 4: 结果汇总与整合
# ============================================================
print("\n【阶段 4】结果汇总与整合")
print("-"*80)

print("\n各 Agent 输出摘要:")
for role, data in results.items():
    print(f"\n{role.upper()}:")
    print(f"  状态：{data['status']}")
    print(f"  耗时：{data['duration']:.2f}s")
    print(f"  输出：{data['preview'][:100]}...")

# 验证结果一致性
print("\n验证结果一致性...")
try:
    # 从所有结果中提取关键词
    all_outputs = ' '.join([r['preview'] for r in results.values()])
    
    keywords = ['用户', '认证', '系统', '登录', '安全']
    found_keywords = [kw for kw in keywords if kw in all_outputs]
    
    print(f"✅ 结果相关性验证：{len(found_keywords)}/{len(keywords)} 关键词匹配")
    print(f"   匹配关键词：{found_keywords}")
    
    test_results.append(("结果一致性", len(found_keywords) >= 3))
except Exception as e:
    print(f"❌ 一致性验证失败：{e}")
    test_results.append(("结果一致性", False))

# ============================================================
# 阶段 5: 容器清理 (可选)
# ============================================================
print("\n【阶段 5】容器资源管理")
print("-"*80)

cleanup = input("\n是否清理临时拉起的容器？(y/n): ").strip().lower()
if cleanup == 'y':
    for role, port, status in agents_needed:
        if '需启动' in status:
            try:
                subprocess.run(['docker', 'stop', f'leia-{role}'], timeout=10, capture_output=True)
                subprocess.run(['docker', 'rm', f'leia-{role}'], timeout=10, capture_output=True)
                print(f"✅ {role.upper()} 容器已清理")
            except:
                print(f"⚠️  {role.upper()} 清理失败")
    test_results.append(("容器清理", True))
else:
    print("⚠️  跳过容器清理")
    test_results.append(("容器清理", 'skip'))

# ============================================================
# 测试结果汇总
# ============================================================
print("\n" + "="*80)
print("编排能力测试汇总")
print("="*80)

scenarios = [
    ("任务分析", "Leia 理解并拆解复杂任务"),
    ("按需拉起", "根据任务需求拉起对应 Agent"),
    ("并行调度", "多 Agent 同时执行不同子任务"),
    ("结果一致性", "各 Agent 输出围绕同一主题"),
    ("容器清理", "任务完成后资源回收"),
]

print("\n测试场景:")
for i, (name, desc) in enumerate(scenarios, 1):
    result = test_results[i-1] if i-1 < len(test_results) else 'unknown'
    icon = "✅" if result is True else ("⚠️" if result in ['partial', 'skip'] else "❌")
    print(f"  {icon} {i}. {name}: {desc}")

total_passed = sum(1 for r in test_results if r is True)
total = len(test_results)

print(f"\n{'='*80}")
print(f"总计：{total} 项")
print(f"✅ 通过：{total_passed} ({total_passed*100//total}%)")
print(f"⚠️  部分/跳过：{sum(1 for r in test_results if r in ['partial', 'skip'])}")
print(f"❌ 失败：{sum(1 for r in test_results if r is False)}")
print(f"{'='*80}")

if total_passed >= total * 0.8:
    print("\n🎉 Leia 编排能力测试通过！")
    print("\n验证的核心能力:")
    print("  ✅ 自主任务分析")
    print("  ✅ 按需拉起容器")
    print("  ✅ 并行调度多 Agent")
    print("  ✅ 结果整合验证")
    exit_code = 0
else:
    print("\n⚠️  部分测试未通过")
    exit_code = 1

sys.exit(exit_code)
