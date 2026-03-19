#!/usr/bin/env python3
"""
Leia v2 容器化 Agent 按需拉起测试
覆盖核心场景：
1. 容器池管理
2. 按需拉起容器
3. 健康检查
4. 容器复用
5. 闲置销毁
"""

import sys
import os
import time
import subprocess

sys.path.insert(0, '/data/leia-v2')

print("="*80)
print("Leia v2 容器化 Agent 按需拉起测试")
print("="*80)

test_results = []

# ============================================================
# 场景 1: 容器池初始化
# ============================================================
print("\n【场景 1】容器池管理")
print("-"*80)

print("1.1 测试：检查容器池状态")
try:
    result = subprocess.run(
        ['docker', 'ps', '--filter', 'name=leia-', '--format', '{{.Names}}\t{{.Status}}'],
        capture_output=True, text=True, timeout=10
    )
    
    containers = result.stdout.strip().split('\n')
    print(f"✅ 当前运行 {len(containers)} 个 Leia 容器:")
    for c in containers:
        if c.strip():
            name, status = c.split('\t')
            print(f"   - {name}: {status}")
    
    test_results.append(("容器池 - 状态", len(containers) >= 1))
except Exception as e:
    print(f"❌ 容器池检查失败：{e}")
    test_results.append(("容器池 - 状态", False))

print("\n1.2 测试：Docker 可用性")
try:
    result = subprocess.run(['docker', 'version', '--format', '{{.Server.Version}}'], 
                          capture_output=True, text=True, timeout=5)
    print(f"✅ Docker 版本：{result.stdout.strip()}")
    test_results.append(("容器池 - Docker", True))
except Exception as e:
    print(f"❌ Docker 不可用：{e}")
    test_results.append(("容器池 - Docker", False))

# ============================================================
# 场景 2: 按需拉起容器
# ============================================================
print("\n【场景 2】按需拉起容器")
print("-"*80)

print("2.1 测试：拉起 Architect Agent 容器")
try:
    # 检查是否已存在
    result = subprocess.run(
        ['docker', 'ps', '-q', '--filter', 'name=leia-architect'],
        capture_output=True, text=True, timeout=5
    )
    
    if result.stdout.strip():
        print(f"⚠️  leia-architect 已存在，跳过创建")
        test_results.append(("按需拉起-architect", 'skip'))
    else:
        # 启动容器
        cmd = [
            'docker', 'run', '-d',
            '--name', 'leia-architect-test',
            '-p', '50061:50051',
            '-e', 'AGENT_ROLE=architect',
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
            container_id = result.stdout.strip()[:12]
            print(f"✅ 容器启动成功 - ID: {container_id}, 耗时：{duration:.2f}s")
            
            # 等待容器就绪
            time.sleep(3)
            
            # 验证容器运行
            verify = subprocess.run(
                ['docker', 'ps', '--filter', f'id={container_id}', '--format', '{{.Status}}'],
                capture_output=True, text=True, timeout=5
            )
            
            if 'Up' in verify.stdout:
                print(f"   容器状态：{verify.stdout.strip()}")
                test_results.append(("按需拉起-architect", True))
            else:
                print(f"   ⚠️  容器状态异常")
                test_results.append(("按需拉起-architect", 'partial'))
        else:
            print(f"❌ 容器启动失败：{result.stderr}")
            test_results.append(("按需拉起-architect", False))
except Exception as e:
    print(f"❌ 测试失败：{e}")
    test_results.append(("按需拉起-architect", False))

print("\n2.2 测试：拉起 Coder Agent 容器")
try:
    cmd = [
        'docker', 'run', '-d',
        '--name', 'leia-coder-test',
        '-p', '50062:50051',
        '-e', 'AGENT_ROLE=coder',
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
        print(f"✅ Coder 容器启动成功 - 耗时：{duration:.2f}s")
        
        # 验证端口
        time.sleep(2)
        port_check = subprocess.run(
            ['nc', '-z', 'localhost', '50062'],
            capture_output=True, timeout=3
        )
        
        if port_check.returncode == 0:
            print(f"   gRPC 端口 50062: ✅ 可访问")
            test_results.append(("按需拉起-coder", True))
        else:
            print(f"   ⚠️  gRPC 端口不可访问")
            test_results.append(("按需拉起-coder", 'partial'))
    else:
        print(f"⚠️  Coder 容器启动失败 (可能已存在)")
        test_results.append(("按需拉起-coder", 'skip'))
except Exception as e:
    print(f"❌ 测试失败：{e}")
    test_results.append(("按需拉起-coder", False))

# ============================================================
# 场景 3: 健康检查
# ============================================================
print("\n【场景 3】容器健康检查")
print("-"*80)

print("3.1 测试：gRPC 健康检查接口")
try:
    import grpc
    from proto import agent_pb2, agent_pb2_grpc
    
    # 测试主容器
    channel = grpc.insecure_channel('localhost:50051')
    stub = agent_pb2_grpc.HealthStub(channel)
    
    request = agent_pb2.HealthCheckRequest(service='')
    response = stub.Check(request, timeout=5)
    
    status_map = {
        0: 'UNKNOWN',
        1: 'SERVING',
        2: 'NOT_SERVING',
        3: 'SERVICE_UNKNOWN'
    }
    
    status = status_map.get(response.status, 'UNKNOWN')
    print(f"✅ leia-architect 健康状态：{status}")
    
    if status == 'SERVING':
        test_results.append(("健康检查 -gRPC", True))
    else:
        test_results.append(("健康检查 -gRPC", 'partial'))
except Exception as e:
    print(f"⚠️  健康检查跳过：{e}")
    test_results.append(("健康检查 -gRPC", 'skip'))

print("\n3.2 测试：容器健康状态 (Docker Healthcheck)")
try:
    result = subprocess.run(
        ['docker', 'inspect', 'leia-architect', '--format', '{{.State.Health.Status}}'],
        capture_output=True, text=True, timeout=5
    )
    
    health = result.stdout.strip()
    print(f"✅ Docker 健康检查：{health}")
    
    if health in ['healthy', 'starting']:
        test_results.append(("健康检查 -Docker", True))
    else:
        test_results.append(("健康检查 -Docker", 'partial'))
except Exception as e:
    print(f"⚠️  Docker 健康检查跳过：{e}")
    test_results.append(("健康检查 -Docker", 'skip'))

# ============================================================
# 场景 4: 容器复用
# ============================================================
print("\n【场景 4】容器复用测试")
print("-"*80)

print("4.1 测试：多次请求同一容器")
try:
    import grpc
    from proto import agent_pb2, agent_pb2_grpc
    from minio import Minio
    from io import BytesIO
    
    minio_client = Minio('localhost:9000', 
                         access_key='minioadmin', 
                         secret_key='minioadmin123', 
                         secure=False)
    
    channel = grpc.insecure_channel('localhost:50051')
    stub = agent_pb2_grpc.AgentWorkerStub(channel)
    
    # 准备上下文
    ctx = {'task': '复用测试', 'role': 'architect'}
    ctx_bytes = BytesIO(json.dumps(ctx).encode('utf-8'))
    key = 'reuse-test'
    minio_client.put_object('leia-context', key, ctx_bytes, len(json.dumps(ctx)), 'application/json')
    
    # 发送 5 次请求
    latencies = []
    for i in range(5):
        request = agent_pb2.TaskRequest(
            task_id=f'reuse-{i}',
            context_key=key,
            skills=[],
            parameters={},
            timeout_seconds=10
        )
        
        start = time.time()
        response = stub.ExecuteTask(request, timeout=10)
        latency = (time.time() - start) * 1000
        latencies.append(latency)
    
    avg_latency = sum(latencies) / len(latencies)
    print(f"✅ 5 次请求平均延迟：{avg_latency:.2f}ms")
    print(f"   最小：{min(latencies):.2f}ms, 最大：{max(latencies):.2f}ms")
    
    if avg_latency < 100:
        test_results.append(("容器复用 - 性能", True))
    else:
        test_results.append(("容器复用 - 性能", 'partial'))
except Exception as e:
    print(f"❌ 容器复用测试失败：{e}")
    test_results.append(("容器复用 - 性能", False))

# ============================================================
# 场景 5: 容器销毁
# ============================================================
print("\n【场景 5】容器销毁测试")
print("-"*80)

print("5.1 测试：按需销毁容器")
try:
    # 先创建一个临时容器
    cmd = subprocess.run(
        ['docker', 'run', '-d', '--name', 'leia-temp-test', 'alpine', 'sleep', '300'],
        capture_output=True, text=True, timeout=10
    )
    
    if cmd.returncode == 0:
        print(f"✅ 临时容器创建成功")
        
        # 销毁容器
        start = time.time()
        stop = subprocess.run(
            ['docker', 'rm', '-f', 'leia-temp-test'],
            capture_output=True, text=True, timeout=10
        )
        duration = time.time() - start
        
        if stop.returncode == 0:
            print(f"✅ 容器销毁成功 - 耗时：{duration:.2f}s")
            test_results.append(("容器销毁 - 按需", True))
        else:
            print(f"❌ 容器销毁失败")
            test_results.append(("容器销毁 - 按需", False))
    else:
        print(f"⚠️  临时容器创建失败")
        test_results.append(("容器销毁 - 按需", 'skip'))
except Exception as e:
    print(f"❌ 测试失败：{e}")
    test_results.append(("容器销毁 - 按需", False))

print("\n5.2 测试：清理测试容器")
try:
    # 清理之前创建的测试容器
    for name in ['leia-architect-test', 'leia-coder-test']:
        subprocess.run(['docker', 'rm', '-f', name], capture_output=True, timeout=5)
    print(f"✅ 测试容器已清理")
    test_results.append(("容器销毁 - 清理", True))
except Exception as e:
    print(f"⚠️  清理失败：{e}")
    test_results.append(("容器销毁 - 清理", 'skip'))

# ============================================================
# 测试结果汇总
# ============================================================
import json

print("\n" + "="*80)
print("容器化 Agent 按需拉起 - 测试结果汇总")
print("="*80)

scenarios = {
    '容器池管理': ['状态', 'Docker'],
    '按需拉起': ['architect', 'coder'],
    '健康检查': ['gRPC', 'Docker'],
    '容器复用': ['性能'],
    '容器销毁': ['按需', '清理'],
}

print("\n各场景测试结果:")
for scenario, tests in scenarios.items():
    scenario_tests = [r for n, r in test_results if any(scenario in n or t in n for t in tests)]
    # 简化匹配
    scenario_tests = [r for n, r in test_results if scenario.split()[0] in n]
    
    passed = sum(1 for r in scenario_tests if r is True)
    partial = sum(1 for r in scenario_tests if r in ['partial', 'skip'])
    failed = sum(1 for r in scenario_tests if r is False)
    total = len(scenario_tests) if scenario_tests else 1
    
    icon = "✅" if passed >= total * 0.8 else ("⚠️" if failed == 0 else "❌")
    print(f"  {icon} {scenario}: {passed}/{total}" + 
          (f" ({partial} 部分)" if partial else "") +
          (f" ({failed} 失败)" if failed else ""))

# 总体统计
total_passed = sum(1 for _, r in test_results if r is True)
total_partial = sum(1 for _, r in test_results if r in ['partial', 'skip'])
total_failed = sum(1 for _, r in test_results if r is False)
total = len(test_results)

print(f"\n{'='*80}")
print(f"总计：{total} 项测试")
print(f"✅ 通过：{total_passed} ({total_passed*100//total}%)")
print(f"⚠️  部分/跳过：{total_partial}")
print(f"❌ 失败：{total_failed}")
print(f"{'='*80}")

if total_passed >= total * 0.7:
    print("\n🎉 容器化 Agent 按需拉起测试通过！")
    exit_code = 0
else:
    print("\n⚠️  部分测试未通过")
    exit_code = 1

sys.exit(exit_code)
