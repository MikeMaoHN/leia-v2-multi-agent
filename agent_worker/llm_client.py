"""
LLM 客户端 - 使用阿里云 Coding Plan (Anthropic 兼容接口)
每个 Agent 对应 V1 Orchestrator 相同的模型配置：
  Architect  → qwen3.5-plus   (架构/产品/战略)
  Coder      → qwen3-coder-plus (全栈/运维/数据库)
  Researcher → kimi-k2.5      (调研/文档/数据分析)
  Reviewer   → glm-5          (质量/安全/合规), 失败时 fallback 到 qwen3-coder-plus
"""

import os
import logging
import httpx
from typing import Optional

logger = logging.getLogger(__name__)

# 阿里云 Coding Plan (Anthropic 兼容接口)
CODING_PLAN_BASE = "https://coding.dashscope.aliyuncs.com/apps/anthropic/v1"

# 每个 Agent 角色的模型与参数，与 V1 Orchestrator 保持一致
MODEL_CONFIGS = {
    'architect': {
        'model': 'qwen3.5-plus',
        'system_prompt': (
            '你是一位资深架构师，擅长系统架构设计、技术选型、安全架构和产品规划。'
            '产出必须标注 Grade A/B/C 证据等级，涉及架构变更须列回滚方案。'
        ),
        'max_tokens': 4096,
        'temperature': 0.3,
    },
    'coder': {
        'model': 'qwen3-coder-plus',
        'system_prompt': (
            '你是一位全栈工程师，擅长后端（Node.js/Python）、前端（Vue/React）、'
            'DevOps 和数据库开发。代码必须有错误处理，禁止硬编码密钥。'
        ),
        'max_tokens': 4096,
        'temperature': 0.2,
    },
    'researcher': {
        'model': 'kimi-k2.5',
        'system_prompt': (
            '你是一位研究员，擅长技术调研、竞品分析和文档编写。'
            '所有信息必须标注信息来源和 Grade 等级；Grade C 必须注明风险。'
        ),
        'max_tokens': 4096,
        'temperature': 0.5,
    },
    'reviewer': {
        'model': 'glm-5',
        'fallback_model': 'qwen3-coder-plus',  # P0: GLM-5 失败时的备用模型
        'system_prompt': (
            '你是一位审计员，擅长代码审查、安全分析和合规检查。'
            '请提供批判性、建设性的审计意见，明确列出问题等级（Critical/High/Medium/Low）。'
        ),
        'max_tokens': 4096,
        'temperature': 0.2,
    },
}


class LLMClient:
    """LLM 客户端 - 使用阿里云 Coding Plan，支持 Reviewer 主/备模型 fallback"""

    def __init__(self, api_key: str = None):
        self.api_key = api_key or os.getenv('DASHSCOPE_API_KEY', '')
        self.base_url = CODING_PLAN_BASE
        self.initialized = bool(self.api_key)

        if self.initialized:
            logger.info("LLM Client initialized with Coding Plan API")
        else:
            logger.warning("No DASHSCOPE_API_KEY configured, running in mock mode")

    async def generate(self, role: str, prompt: str, context: dict = None) -> str:
        """调用 LLM 生成回复；reviewer 角色失败时自动 fallback 到备用模型"""
        config = MODEL_CONFIGS.get(role, MODEL_CONFIGS['architect'])

        # 拼接上下文
        full_prompt = prompt
        if context:
            parts = []
            if context.get('context'):
                parts.append(f"背景上下文：\n{context['context']}")
            if parts:
                full_prompt = "\n\n".join(parts) + "\n\n" + prompt

        if not self.initialized:
            return self._mock_response(role, prompt)

        # 主模型调用
        try:
            result = await self._call_api(
                model=config['model'],
                system_prompt=config['system_prompt'],
                user_message=full_prompt,
                max_tokens=config['max_tokens'],
                temperature=config['temperature'],
            )
            if result:
                return result
        except Exception as e:
            logger.error(f"LLM generation failed for {role} [{config['model']}]: {type(e).__name__}: {repr(e)}")

        # P0: Fallback 逻辑 — 仅在配置了 fallback_model 时触发
        fallback_model = config.get('fallback_model')
        if fallback_model:
            logger.warning(f"[{role}] Primary model {config['model']} failed, retrying with fallback {fallback_model}")
            try:
                result = await self._call_api(
                    model=fallback_model,
                    system_prompt=config['system_prompt'],
                    user_message=full_prompt,
                    max_tokens=config['max_tokens'],
                    temperature=config['temperature'],
                )
                if result:
                    logger.info(f"[{role}] Fallback to {fallback_model} succeeded")
                    return result
            except Exception as e:
                logger.error(f"[{role}] Fallback model {fallback_model} also failed: {type(e).__name__}: {repr(e)}")

        return self._mock_response(role, prompt)

    async def _call_api(
        self,
        model: str,
        system_prompt: str,
        user_message: str,
        max_tokens: int = 4096,
        temperature: float = 0.3,
    ) -> Optional[str]:
        """调用阿里云 Coding Plan Anthropic 兼容接口"""
        url = f"{self.base_url}/messages"
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_message}],
        }

        async with httpx.AsyncClient(timeout=300.0) as client:
            resp = await client.post(url, headers=headers, json=body)

        if resp.status_code != 200:
            logger.error(f"API error [{model}]: {resp.status_code} - {resp.text[:300]}")
            raise RuntimeError(f"[{model}] API 调用失败：{resp.status_code}")

        data = resp.json()
        for block in data.get("content", []):
            if block.get("type") == "text":
                return block["text"]

        logger.warning(f"No text block in response from {model}: {data}")
        return None

    def _mock_response(self, role: str, prompt: str) -> str:
        """API Key 未配置或所有模型均失败时的降级回复"""
        roles = {
            'architect': '架构师', 'coder': '工程师',
            'researcher': '研究员', 'reviewer': '审计员',
        }
        models = {r: c['model'] for r, c in MODEL_CONFIGS.items()}
        return (
            f"[{role.upper()} / {models.get(role, '?')}] "
            f"{roles.get(role, '助手')} 收到任务：{prompt[:80]}...\n"
            f"⚠️ 请配置 DASHSCOPE_API_KEY 以启用真实 LLM 调用。"
        )


_llm_client: Optional[LLMClient] = None


def get_llm_client(api_key: str = None) -> LLMClient:
    """获取全局 LLM 客户端单例"""
    global _llm_client
    if _llm_client is None:
        _llm_client = LLMClient(api_key)
    return _llm_client
