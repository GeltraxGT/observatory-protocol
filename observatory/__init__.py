"""Observatory Protocol: scarce instrument scheduling simulation."""

from .core import (
    SCENARIOS,
    SCHEDULERS,
    Conditions,
    Proposal,
    generate_proposals,
    simulate,
    weather_series,
)

__all__ = [
    "SCENARIOS",
    "SCHEDULERS",
    "Conditions",
    "Proposal",
    "generate_proposals",
    "simulate",
    "weather_series",
]
