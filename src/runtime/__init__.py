"""J.A.R.V.I.S. core runtime configuration, tool registry, dispatcher, and orchestrator."""

from .app_tools import register_app_tools
from .approval import APPROVAL_PROMPT, always_deny_approval_handler, make_terminal_approval_handler
from .config import RuntimeConfig, build_provider, load_dotenv
from .desktop_tools import register_desktop_tools
from .dispatcher import ToolDispatcher
from .env_tools import register_environment_tools
from .memory_tools import register_memory_tools
from .orchestrator import JarvisOrchestrator, TurnResult
from .system_assembly import JarvisSystem, assemble_jarvis_system
from .tools import RegisteredTool, ToolExecutionResult, ToolRegistry
from .web_tools import register_web_tools

__all__ = [
    "APPROVAL_PROMPT",
    "JarvisOrchestrator",
    "JarvisSystem",
    "RegisteredTool",
    "RuntimeConfig",
    "ToolDispatcher",
    "ToolExecutionResult",
    "ToolRegistry",
    "TurnResult",
    "always_deny_approval_handler",
    "assemble_jarvis_system",
    "build_provider",
    "load_dotenv",
    "make_terminal_approval_handler",
    "register_app_tools",
    "register_desktop_tools",
    "register_environment_tools",
    "register_memory_tools",
    "register_web_tools",
]
