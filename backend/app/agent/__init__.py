"""CityBrain multi-agent layer: CityBrain (coordinator), CityOps, CityCycle and FixFirst.

The roles are bounded wrappers around existing services. Every number a user sees is derived by the
server from tool results; model output is untrusted and validated before it is used. See
``docs/agent-status.md`` for what is implemented, simulated and unverified.
"""

POLICY_VERSION = "policies-v1"
PROMPT_VERSION = "prompts-v4"
