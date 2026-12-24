"""Generic scoped specialist delegation reusing AgentLoop and PermissionPolicy."""

from .delegator import (
    DEFAULT_SPECIALISTS,
    SpecialistDelegator,
    discover_external_coding_clis,
    register_specialist_tools,
)
from .models import DelegationResult, SpecialistProfile

__all__ = [
    "DEFAULT_SPECIALISTS",
    "DelegationResult",
    "SpecialistDelegator",
    "SpecialistProfile",
    "discover_external_coding_clis",
    "register_specialist_tools",
]
