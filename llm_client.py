"""
LLM 客户端 - 使用 opencode 已有的阿里云配置
支持多个模型，按需调用
"""

import os
import logging

logger = logging.getLogger(__name__)

# 阿里云 DashScope 模型配置
MODEL_CONFIGS = {
    'architect': {
        'model': 'qwen-turbo',
        'system_prompt': '你是一位资深架构师，擅长系统架构设计、技术选型和方案规划。请提供专业、详细的技术方案。',
        'max_tokens': 2000,
        'temperature': 0.7,
    },
    'coder': {
        'model': 'qwen-coder-plus',
        'system_prompt': '你是一位全栈工程师，擅长编写高质量代码。请提供可运行、有注释、遵循最佳实践的代码。',
        'max_tokens': 3000,
        'temperature': 0.3,
    },
    'researcher': {
        'model': 'qwen-turbo',
        'system_prompt': '你是一位研究员，擅长技术调研和信息整理。请提供准确、全面、有依据的调研报告。',
        'max_tokens': 2500,
        'temperature': 0.5,
    },
    'reviewer': {
        'model': 'qwen-turbo',
        'system_prompt': '你是一位审计员，擅长代码审查和安全分析。请提供批判性、建设性的审计意见。',
        'max_tokens': 2000,
        'temperature': 0.4,
    },
}


class LLMClient:
    """LLM 客户端 - 使用阿里云 DashScope"""
    
    def __init__(self, api_key: str = None):
        self.api_key = api_key or os.getenv('DASHSCOPE_API_KEY', '')
        self.initialized = False
        
        if self.api_key:
            try:
                import dashscope
                dashscope.api_key = self.api_key
                self.initialized = True
                logger.info(f"LLM Client initialized with DashScope")
            except Exception as e:
                logger.warning(f"Failed to initialize DashScope: {e}")
        else:
            logger.warning("No DASHSCOPE_API_KEY configured, using mock mode")
    
    async def generate(self, role: str, prompt: str, context: dict = None) -> str:
        """
        生成回复
        
        Args:
            role: Agent 角色 (architect/coder/researcher/reviewer)
            prompt: 用户提示
            context: 上下文信息
        
        Returns:
            LLM 生成的回复
        """
        config = MODEL_CONFIGS.get(role, MODEL_CONFIGS['architect'])
        
        # 构建完整 prompt
        full_prompt = self._build_prompt(config['system_prompt'], prompt, context)
        
        if not self.initialized or not self.api_key:
            return self._mock_response(role, prompt, context)
        
        try:
            import dashscope
            from dashscope import Generation
            
            response = Generation.call(
                model=config['model'],
                messages=[
                    {"role": "system", "content": config['system_prompt']},
                    {"role": "user", "content": full_prompt}
                ],
                max_tokens=config['max_tokens'],
                temperature=config['temperature'],
            )
            
            if response.status_code == 200:
                return response.output.choices[0].message.content
            else:
                logger.error(f"DashScope API error: {response.code} - {response.message}")
                return f"[{role.upper()}] API 调用失败：{response.message}"
                
        except Exception as e:
            logger.error(f"LLM generation failed: {e}")
            return self._mock_response(role, prompt, context)
    
    def _build_prompt(self, system_prompt: str, user_prompt: str, context: dict) -> str:
        """构建完整提示"""
        prompt = f"{user_prompt}"
        
        if context:
            prompt += f"\n\n上下文信息:\n"
            for key, value in context.items():
                if value:
                    prompt += f"- {key}: {value}\n"
        
        return prompt
    
    def _mock_response(self, role: str, prompt: str, context: dict) -> str:
        """降级模式：模拟回复"""
        role_names = {
            'architect': '架构师',
            'coder': '工程师',
            'researcher': '研究员',
            'reviewer': '审计员',
        }
        
        return f"""[{role.upper()}] {role_names.get(role, '助手')} 收到任务

任务内容: {prompt[:200]}...

⚠️ 当前为降级模式，未配置真实 LLM API

配置方法:
1. 获取阿里云 DashScope API Key: https://dashscope.console.aliyun.com/apiKey
2. 启动容器时添加环境变量: -e DASHSCOPE_API_KEY=sk-xxx

配置后我将提供智能回复。
"""


# 全局客户端实例
_llm_client = None


def get_llm_client(api_key: str = None) -> LLMClient:
    """获取 LLM 客户端单例"""
    global _llm_client
    if _llm_client is None:
        _llm_client = LLMClient(api_key)
    return _llm_client
