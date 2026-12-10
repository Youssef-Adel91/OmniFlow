"""Bot personas: which one an office may use (by plan), how it is chosen, consent for personas that represent a real person.

A persona only changes HOW the assistant speaks. It never changes what is true: facts, prices and listings come from the office's own data.
"""
from src.shared.services.personas.service import (  # noqa: F401
    PersonaError,
    assign_persona,
    available_for,
    confirm_consent,
    create_custom,
    effective_persona,
    plan_persona_tier,
    revoke_consent,
    update_persona,
)
