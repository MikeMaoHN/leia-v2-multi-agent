import logging
import yaml
from pathlib import Path

logger = logging.getLogger(__name__)


class MCPProxy:
    def __init__(self, config_path: str = "mcp_policy.yaml"):
        self.allowed_tools = set()
        self.denied_tools = set()
        self.audit_log = False

        try:
            config_file = Path(config_path)
            if config_file.exists():
                with open(config_file, "r") as f:
                    config = yaml.safe_load(f)
                    self.allowed_tools = set(config.get("allowed_tools", []))
                    self.denied_tools = set(config.get("denied_tools", []))
                    self.audit_log = config.get("audit_log", False)
            else:
                logger.warning(f"MCP policy config not found: {config_path}")
        except Exception as e:
            logger.error(f"Failed to load MCP policy: {e}")

    def is_tool_allowed(self, tool_name: str) -> bool:
        # SEC-001 FIX: Deny by Default - 默认拒绝所有工具
        if tool_name in self.denied_tools:
            if self.audit_log:
                logger.warning(f"Tool '{tool_name}' is denied by policy")
            return False

        if self.allowed_tools:
            allowed = tool_name in self.allowed_tools
            if not allowed and self.audit_log:
                logger.warning(f"Tool '{tool_name}' is not in allowed list")
            return allowed

        # FIX: 默认拒绝 (原为 return True - 安全风险)
        if self.audit_log:
            logger.warning(
                f"Tool '{tool_name}' denied: empty allowed list (deny by default)"
            )
        return False

    def log_tool_call(self, tool_name: str, parameters: dict, success: bool):
        if self.audit_log:
            status = "SUCCESS" if success else "FAILED"
            logger.info(
                f"[MCP AUDIT] Tool: {tool_name}, Params: {parameters}, Status: {status}"
            )
