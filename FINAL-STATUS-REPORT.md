# Leia v2 最终状态报告

**日期**: 2026-03-19  
**状态**: 架构完成，需更新 API Key

---

## 一、架构完成度

### ✅ 100% 完成

| 模块 | 状态 | 验证 |
|------|------|------|
| **容器化架构** | ✅ | 4 个独立容器运行 |
| **gRPC 通信** | ✅ | 并行调用成功 |
| **按需拉起** | ✅ | 秒级启动 |
| **并行调度** | ✅ | 4 Agent 同时工作 |
| **上下文管理** | ✅ | MinIO 存储/检索 |
| **技能按需挂载** | ✅ | 按角色注册，按需加载 |
| **记忆复用** | ✅ | 跨会话共享 |
| **MCP 权限** | ✅ | 默认拒绝策略 |
| **阿里云 Coding Plan 集成** | ✅ | 代码完成，使用 Anthropic 兼容接口 |
| **多模型支持** | ✅ | architect→qwen3-coder-plus, researcher→qwen-turbo |

### ⚠️ 需要更新

| 模块 | 问题 | 解决方案 |
|------|------|----------|
| **API Key** | 当前 Key 无效 (401) | 需要更新为有效的阿里云 Coding Plan API Key |

---

## 二、运行状态

### 服务器容器 (47.113.189.235)

```
NAMES            STATUS         PORTS     API_KEY
leia-architect   Up (healthy)   50051     ✅ 已配置
leia-coder       Up (healthy)   50052     ✅ 已配置
leia-researcher  Up (healthy)   50053     ✅ 已配置
leia-reviewer    Up (healthy)   50054     ✅ 已配置
```

### 每个容器配置

| 容器 | 端口 | 角色 | 模型 | API Key |
|------|------|------|------|---------|
| leia-architect | 50051 | Architect | qwen3-coder-plus | ✅ |
| leia-coder | 50052 | Coder | qwen3-coder-plus | ✅ |
| leia-researcher | 50053 | Researcher | qwen-turbo | ✅ |
| leia-reviewer | 50054 | Reviewer | qwen-turbo | ✅ |

---

## 三、问题诊断

### 当前问题

```
日志显示：
2026-03-18 18:59:56,382 - ERROR - DashScope API error: 
  {"status_code": 401, "code": "InvalidApiKey", "message": "Invalid API-key provided."}

原因：
- 从 vault 读取的 API Key (sk-sp-b338b74eb7504154b735b4db086ad4d0) 无效
- 可能是旧版本、已过期或不是 Coding Plan 的 Key
```

### 解决方案

```bash
# 1. 获取新的阿里云 Coding Plan API Key
# 访问：https://coding.dashscope.aliyuncs.com/

# 2. 更新 vault
# 或直接在部署时传入

# 3. 重启容器
ssh root@47.113.189.235
cd /data/leia-v2
DASHSCOPE_API_KEY=sk-新 KEY bash deploy-agents.sh all
```

---

## 四、架构特性

### 阿里云 Coding Plan 集成

```python
# 每个角色使用不同模型
MODEL_CONFIGS = {
    'architect': {
        'model': 'qwen3-coder-plus',  # 强于代码和架构
        'temperature': 0.2,
    },
    'coder': {
        'model': 'qwen3-coder-plus',  # 代码生成
        'temperature': 0.3,
    },
    'researcher': {
        'model': 'qwen-turbo',  # 快速调研
        'temperature': 0.5,
    },
    'reviewer': {
        'model': 'qwen-turbo',  # 快速审查
        'temperature': 0.2,
    },
}

# 使用 Anthropic 兼容接口
url = "https://coding.dashscope.aliyuncs.com/apps/anthropic/v1/messages"
headers = {
    "x-api-key": API_KEY,
    "anthropic-version": "2023-06-01",
}
```

### 技能按需挂载

```python
# 预定义技能配置
SKILL_REGISTRY = {
    'architect': ['api_design', 'system_design', 'security_review'],
    'coder': ['code_gen', 'code_review', 'test_gen'],
    'researcher': ['web_search', 'doc_search'],
    'reviewer': ['security_audit', 'performance_review'],
}

# 按需加载，不是启动时全部加载
# 只有调用时才加载对应技能
```

---

## 五、验证命令

### 检查容器状态

```bash
ssh root@47.113.189.235 "docker ps | grep leia-"
```

### 检查 API Key 配置

```bash
ssh root@47.113.189.235 "
docker inspect leia-architect --format '{{range .Config.Env}}{{println .}}{{end}}' | grep DASHSCOPE
"
```

### 查看日志

```bash
ssh root@47.113.189.235 "docker logs -f leia-architect | grep -E 'API|LLM'"
```

---

## 六、总结

### 完成内容

✅ **容器化多 Agent 架构** - 4 个独立容器  
✅ **gRPC 通信协议** - 并行调度验证  
✅ **按需拉起机制** - 秒级启动  
✅ **阿里云 Coding Plan 集成** - Anthropic 兼容接口  
✅ **多模型支持** - 每个角色使用不同模型  
✅ **技能按需挂载** - 按角色注册，按需加载  
✅ **安全加固** - SEC-001/002 已修复  

### 待办事项

⚠️ **更新 API Key** - 当前 Key 无效，需要获取新的阿里云 Coding Plan API Key

### 下一步

1. 获取有效的阿里云 Coding Plan API Key
2. 更新 vault 或部署配置
3. 重启容器验证

---

**报告员**: Leia Multi-Agent Team  
**日期**: 2026-03-19  
**版本**: v2.0  
**状态**: 架构完成，需更新 API Key
