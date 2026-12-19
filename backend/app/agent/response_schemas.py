"""Provider-side response schemas per role.

They constrain what a live model can emit (one object, known tools, known arguments). They are a
first filter only: every reply is still validated by the server exactly as before.
"""

from __future__ import annotations

from typing import Any

STRING = {"type": "STRING"}


def _action(actions: list[str], tools: list[str] | None = None, args: dict[str, Any] | None = None) -> dict:
    properties: dict[str, Any] = {"action": {"type": "STRING", "enum": actions}}
    if tools:
        properties["tool"] = {"type": "STRING", "enum": tools}
    if args:
        properties["args"] = {"type": "OBJECT", "properties": args}
    properties["summaryAr"] = STRING
    properties["missingFields"] = {"type": "ARRAY", "items": STRING}
    return {
        "type": "OBJECT",
        "properties": properties,
        "required": ["action"],
        "propertyOrdering": list(properties),
    }


FIXFIRST_CLOSING = ["categoryId", "draftAr", "questionAr", "timingQuote", "placeQuote"]
SPECIALIST_ACTIONS = ["call_tool", "finish", "request_input"]

RESPONSE_SCHEMAS: dict[str, dict] = {
    "cityops": _action(
        SPECIALIST_ACTIONS,
        ["list_eligible_pickups", "assess_collection_constraints", "inspect_operations", "get_citypulse_context"],
    ),
    "citycycle": _action(
        SPECIALIST_ACTIONS,
        ["preview_collection_routes", "validate_collection_plan"],
        {"policy": {"type": "STRING", "enum": ["oldest_first", "smallest_first"]}},
    ),
    # Two shapes, so the closing step cannot leave a field out (small models skip optional ones).
    "fixfirst": {
        "anyOf": [
            {
                "type": "OBJECT",
                "properties": {
                    "action": {"type": "STRING", "enum": ["call_tool"]},
                    "tool": {"type": "STRING", "enum": ["triage_report", "find_nearby_reports"]},
                    "args": {"type": "OBJECT", "properties": {"categoryId": STRING}},
                },
                "required": ["action", "tool", "args"],
                "propertyOrdering": ["action", "tool", "args"],
            },
            {
                "type": "OBJECT",
                "properties": {
                    "action": {"type": "STRING", "enum": ["finish"]},
                    "args": {
                        "type": "OBJECT",
                        "properties": {k: STRING for k in FIXFIRST_CLOSING},
                        "required": FIXFIRST_CLOSING,
                        "propertyOrdering": FIXFIRST_CLOSING,
                    },
                },
                "required": ["action", "args"],
                "propertyOrdering": ["action", "args"],
            },
        ]
    },
    "citybrain": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "enum": ["delegate_task", "request_input", "finish"]},
            "recipient": {"type": "STRING", "enum": ["cityops", "citycycle", "fixfirst"]},
            "args": {
                "type": "OBJECT",
                "properties": {
                    "intent": STRING,
                    "fields": {
                        "type": "ARRAY",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "field": {
                                    "type": "STRING",
                                    "enum": ["vehicleCount", "capacityPerVehicleKg", "capacityTotalKg"],
                                },
                                "value": {"type": "NUMBER"},
                                "quote": STRING,
                            },
                            "required": ["field", "value", "quote"],
                        },
                    },
                },
            },
            "missingFields": {"type": "ARRAY", "items": STRING},
            "summaryAr": STRING,
        },
        "required": ["action"],
        "propertyOrdering": ["action", "recipient", "args", "missingFields", "summaryAr"],
    },
    "report": {
        "type": "OBJECT",
        "properties": {
            "sections": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "id": {"type": "STRING", "enum": ["overview", "operations", "recycling", "outlook"]},
                        "segments": {
                            "type": "ARRAY",
                            "items": {
                                "type": "OBJECT",
                                "properties": {"text": STRING, "fact": STRING, "change": STRING},
                            },
                        },
                    },
                    "required": ["id", "segments"],
                    "propertyOrdering": ["id", "segments"],
                },
            }
        },
        "required": ["sections"],
    },
    "knowledge": {
        "type": "OBJECT",
        "properties": {
            "answerable": {"type": "BOOLEAN"},
            "sentences": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {"textAr": STRING, "citations": {"type": "ARRAY", "items": STRING}},
                    "required": ["textAr", "citations"],
                },
            },
        },
        "required": ["answerable", "sentences"],
        "propertyOrdering": ["answerable", "sentences"],
    },
    "update": {
        "type": "OBJECT",
        "properties": {
            "segments": {
                "type": "ARRAY",
                "items": {"type": "OBJECT", "properties": {"text": STRING, "slot": STRING}},
            }
        },
        "required": ["segments"],
    },
    "explanation": {
        "type": "OBJECT",
        "properties": {
            "segments": {
                "type": "ARRAY",
                "items": {"type": "OBJECT", "properties": {"text": STRING, "slot": STRING}},
            },
            "reasonCodes": {"type": "ARRAY", "items": STRING},
            "evidenceIds": {"type": "ARRAY", "items": STRING},
        },
        "required": ["segments", "reasonCodes", "evidenceIds"],
        "propertyOrdering": ["segments", "reasonCodes", "evidenceIds"],
    },
}
