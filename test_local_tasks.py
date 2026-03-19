#!/usr/bin/env python3
"""
Leia v2 Local Mode Test - 本地模式任务测试

测试在本地环境（无 Docker/Redis/MinIO）下 Leia v2 的功能
"""

import asyncio
import logging
import os
import sys
from pathlib import Path

LEIA_V2_DIR = Path(__file__).parent
sys.path.insert(0, str(LEIA_V2_DIR))

from leia_orchestrator_v2 import LeiaOrchestratorV2, TaskResult

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


async def test_architect_task():
    """测试 Architect 角色任务"""
    print("\n" + "=" * 60)
    print("测试：Architect - 技术方案设计")
    print("=" * 60)

    orch = LeiaOrchestratorV2()

    task = "设计一个用户认证系统，包含登录、注册、权限管理功能"
    result = await orch.dispatch("architect", task)

    print(f"\n任务：{task[:50]}...")
    print(f"状态：{result.status}")
    print(f"耗时：{result.duration_ms}ms")

    if result.status == "SUCCESS":
        print(f"\n输出:\n{result.output[:500]}...")
    elif result.error:
        print(f"\n错误：{result.error}")

    return result.status == "SUCCESS"


async def test_coder_task():
    """测试 Coder 角色任务"""
    print("\n" + "=" * 60)
    print("测试：Coder - 代码实现")
    print("=" * 60)

    orch = LeiaOrchestratorV2()

    task = "编写一个 Python 函数，计算斐波那契数列的前 N 项"
    result = await orch.dispatch("coder", task)

    print(f"\n任务：{task[:50]}...")
    print(f"状态：{result.status}")
    print(f"耗时：{result.duration_ms}ms")

    if result.status == "SUCCESS":
        print(f"\n输出:\n{result.output[:500]}...")
    elif result.error:
        print(f"\n错误：{result.error}")

    return result.status == "SUCCESS"


async def test_researcher_task():
    """测试 Researcher 角色任务"""
    print("\n" + "=" * 60)
    print("测试：Researcher - 技术调研")
    print("=" * 60)

    orch = LeiaOrchestratorV2()

    task = "调研当前主流的向量数据库，对比其性能和特性"
    result = await orch.dispatch("researcher", task)

    print(f"\n任务：{task[:50]}...")
    print(f"状态：{result.status}")
    print(f"耗时：{result.duration_ms}ms")

    if result.status == "SUCCESS":
        print(f"\n输出:\n{result.output[:500]}...")
    elif result.error:
        print(f"\n错误：{result.error}")

    return result.status == "SUCCESS"


async def test_reviewer_task():
    """测试 Reviewer 角色任务"""
    print("\n" + "=" * 60)
    print("测试：Reviewer - 代码审计")
    print("=" * 60)

    orch = LeiaOrchestratorV2()

    task = "审查以下代码的安全性：def login(user, pwd): return check(user, pwd)"
    result = await orch.dispatch("reviewer", task)

    print(f"\n任务：{task[:50]}...")
    print(f"状态：{result.status}")
    print(f"耗时：{result.duration_ms}ms")

    if result.status == "SUCCESS":
        print(f"\n输出:\n{result.output[:500]}...")
    elif result.error:
        print(f"\n错误：{result.error}")

    return result.status == "SUCCESS"


async def test_pipeline():
    """测试完整管线模式"""
    print("\n" + "=" * 60)
    print("测试：完整管线 (Architect → Coder → Reviewer)")
    print("=" * 60)

    orch = LeiaOrchestratorV2()

    task = "实现一个简单的待办事项列表功能"

    print(f"\n任务：{task}")
    print("\n--- Stage 1/3: Architect ---")
    arch_result = await orch.dispatch("architect", task)
    print(f"Architect: {arch_result.status} ({arch_result.duration_ms}ms)")

    print("\n--- Stage 2/3: Coder ---")
    coder_result = await orch.dispatch("coder", f"实现：{task}")
    print(f"Coder: {coder_result.status} ({coder_result.duration_ms}ms)")

    print("\n--- Stage 3/3: Reviewer ---")
    review_result = await orch.dispatch("reviewer", f"审计：{task}")
    print(f"Reviewer: {review_result.status} ({review_result.duration_ms}ms)")

    total_ms = (
        arch_result.duration_ms + coder_result.duration_ms + review_result.duration_ms
    )
    print(f"\n管线总计：{total_ms}ms")

    return arch_result.status == "SUCCESS"


async def main():
    print("\n" + "=" * 60)
    print("Leia v2 本地模式任务测试")
    print("=" * 60)
    print("\n注意：当前运行在降级模式（无 Docker/Redis/MinIO）")
    print("系统将使用内存存储和本地调用")

    tests = [
        ("Architect 任务", test_architect_task),
        ("Coder 任务", test_coder_task),
        ("Researcher 任务", test_researcher_task),
        ("Reviewer 任务", test_reviewer_task),
        ("完整管线", test_pipeline),
    ]

    results = []
    for name, test_func in tests:
        try:
            result = await test_func()
            results.append((name, result))
        except Exception as e:
            print(f"\n❌ {name}: 异常 - {e}")
            results.append((name, False))

    # 总结
    print("\n" + "=" * 60)
    print("测试总结")
    print("=" * 60)

    passed = sum(1 for _, r in results if r)
    total = len(results)

    for name, result in results:
        status = "✅ 通过" if result else "❌ 失败"
        print(f"  {status}: {name}")

    print(f"\n总计：{passed}/{total} 测试通过")

    if passed == total:
        print("\n🎉 所有测试通过！Leia v2 可以在本地模式运行！")
        return 0
    else:
        print(f"\n⚠️  {total - passed} 测试失败")
        return 1


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
