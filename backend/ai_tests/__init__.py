"""Keep AI tests offline even when a developer .env holds a live key."""

import os

os.environ["GEMINI_API_KEY"] = ""
os.environ["CITYBRAIN_AGENT_ENABLED"] = "false"
