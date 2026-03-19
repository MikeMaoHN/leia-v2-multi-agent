"""
技能加载器 - 按需挂载技能
支持：
1. 从 Volume 挂载的技能目录加载
2. 按需加载指定技能
3. 技能缓存
4. 安全验证
"""

import importlib.util
import logging
import os
import re
import sys
from pathlib import Path
from typing import Dict, Any, Optional, Callable, List
from dataclasses import dataclass, field
from datetime import datetime

logger = logging.getLogger(__name__)


@dataclass
class SkillConfig:
    """技能配置"""
    name: str
    file: str
    description: str
    required: bool = False  # 是否必需
    loaded: bool = False


# 预定义技能配置 (按需加载)
SKILL_REGISTRY = {
    'architect': [
        SkillConfig('api_design', 'api_design.py', 'RESTful/GraphQL API 设计', required=True),
        SkillConfig('system_design', 'system_design.py', '系统架构设计', required=True),
        SkillConfig('security_review', 'security_review.py', '安全架构审查', required=False),
    ],
    'coder': [
        SkillConfig('code_gen', 'code_gen.py', '代码生成', required=True),
        SkillConfig('code_review', 'code_review.py', '代码审查', required=True),
        SkillConfig('debug', 'debug.py', '调试助手', required=False),
        SkillConfig('test_gen', 'test_gen.py', '测试生成', required=False),
    ],
    'researcher': [
        SkillConfig('web_search', 'web_search.py', '网络搜索', required=True),
        SkillConfig('doc_search', 'doc_search.py', '文档检索', required=True),
        SkillConfig('competitor_analysis', 'competitor_analysis.py', '竞品分析', required=False),
    ],
    'reviewer': [
        SkillConfig('security_audit', 'security_audit.py', '安全审计', required=True),
        SkillConfig('performance_review', 'performance_review.py', '性能审查', required=True),
        SkillConfig('compliance_check', 'compliance_check.py', '合规检查', required=False),
    ],
}


class SkillLoader:
    """技能加载器"""

    def __init__(self, skills_dir: str = "/app/skills"):
        self.skills_dir = Path(skills_dir)
        self.loaded_skills: Dict[str, Callable] = {}
        self.skill_configs: Dict[str, SkillConfig] = {}
        self._register_skills()

    def _register_skills(self):
        """注册技能配置"""
        for role, configs in SKILL_REGISTRY.items():
            for config in configs:
                key = f"{role}:{config.name}"
                self.skill_configs[key] = config
                logger.info(f"Registered skill: {key} ({config.description})")

    def compute_file_hash(self, file_path: Path) -> str:
        """计算文件哈希"""
        import hashlib
        try:
            with open(file_path, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        except Exception as e:
            logger.error(f"Failed to compute hash: {e}")
            return ""

    def validate_skill_name(self, skill_name: str) -> bool:
        """验证技能名安全性"""
        if not skill_name:
            return False
        
        # 阻止路径遍历
        if ".." in skill_name or skill_name.startswith("/") or "\\" in skill_name:
            logger.error(f"Invalid skill name (path traversal): {skill_name}")
            return False
        
        # 只允许字母、数字、下划线、连字符
        if not re.match(r'^[a-zA-Z0-9_-]+$', skill_name):
            logger.error(f"Invalid skill name (invalid chars): {skill_name}")
            return False
        
        return True

    def load_skill(self, skill_name: str, role: str = None) -> Optional[Callable]:
        """
        按需加载技能
        
        Args:
            skill_name: 技能名称
            role: 可选，指定角色以缩小搜索范围
        
        Returns:
            技能执行函数，失败返回 None
        """
        # 安全检查
        if not self.validate_skill_name(skill_name):
            return None
        
        # 检查缓存
        cache_key = f"{role}:{skill_name}" if role else skill_name
        if cache_key in self.loaded_skills:
            logger.info(f"Skill already loaded: {cache_key}")
            return self.loaded_skills[cache_key]
        
        # 查找技能文件
        skill_path = self._find_skill_file(skill_name, role)
        if not skill_path:
            logger.warning(f"Skill not found: {skill_name} (role: {role})")
            return None
        
        # 验证路径安全
        try:
            skill_path.resolve().relative_to(self.skills_dir.resolve())
        except ValueError:
            logger.error(f"Skill path escapes skills directory: {skill_path}")
            return None
        
        # 动态加载
        try:
            spec = importlib.util.spec_from_file_location(skill_name, skill_path)
            if not spec or not spec.loader:
                logger.error(f"Failed to load skill spec: {skill_name}")
                return None
            
            module = importlib.util.module_from_spec(spec)
            sys.modules[skill_name] = module
            spec.loader.exec_module(module)
            
            execute_func = getattr(module, "execute", None)
            if not execute_func:
                logger.error(f"Skill missing 'execute' function: {skill_name}")
                return None
            
            self.loaded_skills[cache_key] = execute_func
            logger.info(f"Loaded skill: {cache_key}")
            return execute_func
            
        except Exception as e:
            logger.error(f"Failed to load skill {skill_name}: {e}")
            return None

    def _find_skill_file(self, skill_name: str, role: str = None) -> Optional[Path]:
        """查找技能文件"""
        # 如果指定了角色，优先在角色子目录查找
        if role:
            role_path = self.skills_dir / role / f"{skill_name}.py"
            if role_path.exists():
                return role_path
        
        # 在根目录查找
        root_path = self.skills_dir / f"{skill_name}.py"
        if root_path.exists():
            return root_path
        
        # 递归查找
        for skill_file in self.skills_dir.rglob(f"{skill_name}.py"):
            return skill_file
        
        return None

    async def execute_skill(
        self, 
        skill_name: str, 
        parameters: Dict[str, Any] = None, 
        context: Dict = None,
        role: str = None
    ) -> Any:
        """
        执行技能
        
        Args:
            skill_name: 技能名称
            parameters: 技能参数
            context: 上下文
            role: 角色 (用于按需加载)
        
        Returns:
            技能执行结果
        """
        execute_func = self.load_skill(skill_name, role)
        if not execute_func:
            raise ValueError(f"Skill not found or failed to load: {skill_name}")
        
        try:
            import asyncio
            if asyncio.iscoroutinefunction(execute_func):
                result = await execute_func(**(parameters or {}), context=context or {})
            else:
                result = execute_func(**(parameters or {}), context=context or {})
            
            logger.info(f"Skill executed: {skill_name}")
            return result
            
        except Exception as e:
            logger.error(f"Skill execution failed: {skill_name} - {e}")
            raise

    def get_available_skills(self, role: str = None) -> List[Dict[str, str]]:
        """获取可用技能列表"""
        skills = []
        
        # 从注册表获取
        if role and role in SKILL_REGISTRY:
            for config in SKILL_REGISTRY[role]:
                skills.append({
                    'name': config.name,
                    'description': config.description,
                    'required': config.required,
                    'loaded': config.loaded,
                })
        else:
            # 扫描文件系统
            if self.skills_dir.exists():
                for skill_file in self.skills_dir.rglob("*.py"):
                    if not skill_file.name.startswith("_"):
                        skills.append({
                            'name': skill_file.stem,
                            'path': str(skill_file.relative_to(self.skills_dir)),
                        })
        
        return skills

    def list_loaded_skills(self) -> List[str]:
        """列出已加载的技能"""
        return list(self.loaded_skills.keys())
