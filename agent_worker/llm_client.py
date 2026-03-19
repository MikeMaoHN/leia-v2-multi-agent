"""
LLM 客户端 - 使用阿里云 Coding Plan (Anthropic 兼容接口)
每个 Agent 调用不同的模型
"""

import os
import json
import logging
import httpx
from typing import Optional

logger = logging.getLogger(__name__)

# 阿里云 Coding Plan 配置
CODING_PLAN_BASE = "https://coding.dashscope.aliyuncs.com/apps/anthropic/v1"

# 每个 Agent 角色对应一个模型配置（使用支持的模型）
MODEL_CONFIGS = {
    'architect': {
        'model': 'qwen3-coder-plus',
        'system_prompt': '你是一位资深架构师，擅长系统架构设计、技术选型和方案规划。请提供专业、详细的技术方案。',
        'max_tokens': 4096,
        'temperature': 0.2,
    },
    'coder': {
        'model': 'qwen3-coder-plus',
        'system_prompt': '你是一位全栈工程师，擅长编写高质量代码。请提供可运行、有注释、遵循最佳实践的代码。',
        'max_tokens': 4096,
        'temperature': 0.3,
    },
    'researcher': {
        'model': 'qwen3-coder-plus',  # 改为支持的模型
        'system_prompt': '你是一位研究员，擅长技术调研和信息整理。请提供准确、全面、有依据的调研报告。',
        'max_tokens': 4096,
        'temperature': 0.5,
    },
    'reviewer': {
        'model': 'qwen3-coder-plus',  # 改为支持的模型
        'system_prompt': '你是一位审计员，擅长代码审查和安全分析。请提供批判性、建设性的审计意见。',
        'max_tokens': 4096,
        'temperature': 0.2,
    },
}


class LLMClient:
    """LLM 客户端 - 使用阿里云 Coding Plan"""
    
    def __init__(self, api_key: str = None):
        self.api_key = api_key or os.getenv('DASHSCOPE_API_KEY', '')
        self.base_url = CODING_PLAN_BASE
        self.initialized = bool(self.api_key)
        
        if self.initialized:
            logger.info(f"LLM Client initialized with Coding Plan API")
        else:
            logger.warning("No DASHSCOPE_API_KEY configured")
    
    async def generate(self, role: str, prompt: str, context: dict = None) -> str:
        """生成回复"""
        config = MODEL_CONFIGS.get(role, MODEL_CONFIGS['architect'])
        
        # 构建完整 prompt
        full_prompt = prompt
        if context:
            parts = []
            if context.get('context'):
                parts.append(f"上下文：{context['context']}")
            if context.get('role'):
                parts.append(f"角色：{context['role']}")
            if parts:
                full_prompt += "\n\n" + "\n".join(parts)
        
        if not self.initialized:
            return self._mock_response(role, prompt)
        
        try:
            response = await self._call_api(
                model=config['model'],
                system_prompt=config['system_prompt'],
                user_message=full_prompt,
                max_tokens=config['max_tokens'],
                temperature=config['temperature'],
            )
            return response if response else self._mock_response(role, prompt)
        except Exception as e:
            logger.error(f"LLM generation failed: {e}")
            return self._mock_response(role, prompt)
    
    async def _call_api(self, model: str, system_prompt: str, user_message: str,
                        max_tokens: int = 4096, temperature: float = 0.2) -> Optional[str]:
        """调用阿里云 Coding Plan API"""
        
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
        
        async with httpx.AsyncClient(timeout=120.0) as client:
            response = await client.post(url, headers=headers, json=body)
            
            if response.status_code != 200:
                logger.error(f"API error: {response.status_code} - {response.text[:200]}")
                return f"[{model}] API 调用失败：{response.status_code}"
            
            result = response.json()
            
            # 提取文本
            contents = result.get("content", [])
            for block in contents:
                if block.get("type") == "text":
                    return block["text"]
            
            logger.warning(f"No text content in response: {result}")
            return None
    
    def _mock_response(self, role: str, prompt: str) -> str:
        """降级模式"""
        roles = {'architect': '架构师', 'coder': '工程师', 'researcher': '研究员', 'reviewer': '审计员'}
        return f"[{role.upper()}] {roles.get(role, '助手')} 收到：{prompt[:50]}... (需配置 API Key)"


_llm_client = None

def get_llm_client(api_key: str = None) -> LLMClient:
    """获取 LLM 客户端单例"""
    global _llm_client
    if _llm_client is None:
        _llm_client = LLMClient(api_key)
    return _llm_client
