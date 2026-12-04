"""Tool declarations, parallel router, and strict write-back guardrail for SitePulse."""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from google.genai import types

from backend.db import DatabaseManager

# Phrases representing explicit verbal confirmation from the field engineer (Hinglish, Tanglish, Marathi/Hindi, English).
_AFFIRMATIVE_PATTERNS = [
    re.compile(r"\b(haan|ha|han|ho|yes|yeah|yep|confirm(?:ed)?|okay|ok|approved|bilkul|theek hai|aama|aamaam|sari|seri)\b.*\b(kar\s*do|kardo|karo|kara|raise|reserve|execute|proceed|go\s*ahead|confirm|do\s*it|pannunga|pannidunga|pannu)\b", re.IGNORECASE),
    re.compile(r"^\s*(haan|ha|han|ho|yes|yeah|yep|confirm|confirmed|go\s*ahead|proceed|theek\s*hai|ok\s*kar\s*do|haan\s*kar\s*do|aama\s*pannunga|sari\s*pannunga)[!.,\s]*$", re.IGNORECASE),
    re.compile(r"\bhaan[,.\s]+kar\s*do\b", re.IGNORECASE),
    re.compile(r"\b(aama|sari|seri)[,.\s]+(pannunga|pannidunga|confirm)\b", re.IGNORECASE),
    re.compile(r"\byes[,.\s]+confirm\b", re.IGNORECASE),
]

_CANCELLATION_PATTERNS = [
    re.compile(r"\b(nahi|nahin|no|cancel|mat\s*karo|mat\s*kar|stop|ruko|abort|don'?t|venda|vendam|venam|niruthu)\b", re.IGNORECASE),
]


@dataclass
class ConfirmationGate:
    """Enforces mandatory verbal read-back confirmation before any Aconex/SAP write-back."""

    pending_action: dict[str, Any] | None = None
    readback_prompted: bool = False
    explicit_confirmation_received: bool = False
    confirmed_phrase: str | None = None
    utterance_buffer: str = ""
    _recent_confirmations: list[str] = field(default_factory=list)

    def reset_utterance(self) -> None:
        self.utterance_buffer = ""

    def clear_all(self) -> None:
        self.pending_action = None
        self.readback_prompted = False
        self.explicit_confirmation_received = False
        self.confirmed_phrase = None
        self.utterance_buffer = ""

    def record_model_text(self, text: str) -> None:
        """Detect when the AI assistant performs a verbal read-back asking for confirmation."""
        if not text:
            return
        lower = text.lower()
        if any(
            cue in lower
            for cue in (
                "confirm",
                "kar do",
                "read back",
                "read-back",
                "shall i",
                "should i",
                "kya main",
                "bataiye",
                "proceed",
                "pannunga",
                "pannalama",
            )
        ):
            self.readback_prompted = True

    def record_user_text(self, text: str) -> dict[str, Any]:
        """Track user speech/text and detect explicit confirmation or cancellation."""
        if not text:
            return {"confirmed": self.explicit_confirmation_received, "cancelled": False}

        self.utterance_buffer = f"{self.utterance_buffer} {text}".strip()
        # Keep buffer bounded to the latest turn window
        if len(self.utterance_buffer) > 300:
            self.utterance_buffer = self.utterance_buffer[-300:]

        candidate = text.strip()
        combined = self.utterance_buffer.strip()

        # Check cancellation first if pending action exists
        if self.pending_action or self.readback_prompted:
            for pat in _CANCELLATION_PATTERNS:
                if pat.search(candidate):
                    self.clear_all()
                    return {"confirmed": False, "cancelled": True, "phrase": candidate}

        # Only accept confirmation if a read-back/pending action was already staged,
        # OR if the utterance is an unambiguous short confirmation phrase like "Haan, kar do".
        for check_str in (candidate, combined):
            for pat in _AFFIRMATIVE_PATTERNS:
                if pat.search(check_str):
                    # Guard against initial multi-clause requests like "Ek substitute reserve kar do"
                    # when no read-back has happened yet and there is no explicit "haan"/"yes"/"confirm".
                    has_explicit_yes = bool(
                        re.search(r"\b(haan|ha|han|ho|yes|yeah|yep|confirm(?:ed)?|theek hai|approved|bilkul|aama|aamaam|sari|seri)\b", check_str, re.IGNORECASE)
                    )
                    if has_explicit_yes and (self.readback_prompted or self.pending_action is not None or len(check_str.split()) <= 8):
                        self.explicit_confirmation_received = True
                        self.confirmed_phrase = check_str
                        self._recent_confirmations.append(check_str)
                        return {"confirmed": True, "cancelled": False, "phrase": check_str}

        return {"confirmed": self.explicit_confirmation_received, "cancelled": False}

    def confirm_from_ui(self, phrase: str = "Haan, kar do (UI Confirmed)") -> None:
        self.readback_prompted = True
        self.explicit_confirmation_received = True
        self.confirmed_phrase = phrase

    def stage_pending(self, action_payload: dict[str, Any]) -> dict[str, Any]:
        staged = dict(action_payload)
        staged["confirmation_id"] = f"CONF-{uuid.uuid4().hex[:5].upper()}"
        self.pending_action = staged
        self.readback_prompted = True
        return staged

    def check_and_consume(self, confirmed_by_engineer: bool) -> tuple[bool, str | None]:
        """Verify both LLM flag AND explicit user confirmation phrase before committing."""
        if not confirmed_by_engineer or not self.explicit_confirmation_received:
            return False, None
        phrase = self.confirmed_phrase or "Haan, kar do"
        self.clear_all()
        return True, phrase


# ==============================================================================
# GEMINI LIVE PARALLEL TOOL DECLARATIONS
# ==============================================================================

SITEPULSE_TOOLS = [
    types.Tool(
        function_declarations=[
            types.FunctionDeclaration(
                name="query_pid_and_plm",
                description=(
                    "Search digitized P&ID instrument index (tag_id, system_unit, terminal_block, "
                    "calibrated_range) and Siemens Teamcenter PLM Engineering Change Notices "
                    "(ecn_id, revision_label, deviation_details, approved_substitute)."
                ),
                parameters_json_schema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Instrument tag ID (e.g. '104-PT-402B'), ECN ID (e.g. 'ECN-449'), system unit, or substitute model.",
                        }
                    },
                    "required": ["query"],
                },
            ),
            types.FunctionDeclaration(
                name="check_rule_stream_ce",
                description=(
                    "Validate Cause & Effect (C&E) safety interlock voting logic (e.g., 2oo3, 1oo2), "
                    "trip setpoints, and fail-safe actions from RuleStream C&E matrices."
                ),
                parameters_json_schema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Instrument tag ID (e.g. '104-PT-402B') or interlock ID (e.g. 'CE-INT-01').",
                        }
                    },
                    "required": ["query"],
                },
            ),
            types.FunctionDeclaration(
                name="check_sap_inventory",
                description=(
                    "Check SAP MM site laydown yard stock (on_site_qty), temperature-controlled store "
                    "stock (temp_store_qty), and exact bin_location for a tag or material code."
                ),
                parameters_json_schema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Material code (e.g. 'MAT-YOKO-EJA110E-HP'), instrument tag ID (e.g. '104-PT-402B'), or bin location.",
                        }
                    },
                    "required": ["query"],
                },
            ),
            types.FunctionDeclaration(
                name="execute_aconex_field_action",
                description=(
                    "Create an Aconex Technical Query (TQ) and/or reserve SAP MM warehouse stock. "
                    "STRICT GUARDRAIL: Never call with confirmed_by_engineer=true until you have performed "
                    "a verbal read-back of the exact parameters and heard the engineer say 'Haan, kar do' or 'Yes, confirm'."
                ),
                parameters_json_schema={
                    "type": "object",
                    "properties": {
                        "action_type": {
                            "type": "string",
                            "enum": ["RAISE_TQ", "RESERVE_SAP_STOCK", "RESERVE_AND_RAISE_TQ"],
                            "description": "Type of field action to execute.",
                        },
                        "tag_id": {
                            "type": "string",
                            "description": "Instrument tag ID (e.g. '104-PT-402B').",
                        },
                        "summary_english": {
                            "type": "string",
                            "description": "Clean English engineering summary for the Aconex TQ or SAP reservation.",
                        },
                        "material_code": {
                            "type": "string",
                            "description": "SAP material code when reserving stock (e.g. 'MAT-YOKO-EJA110E-HP').",
                        },
                        "quantity": {
                            "type": "integer",
                            "description": "Quantity of material to reserve (default 1).",
                        },
                        "priority": {
                            "type": "string",
                            "enum": ["HIGH", "MEDIUM", "LOW"],
                            "description": "Aconex TQ priority (default HIGH).",
                        },
                        "confirmed_by_engineer": {
                            "type": "boolean",
                            "description": "Must ONLY be true after the engineer explicitly confirmed the read-back ('Haan, kar do').",
                        },
                    },
                    "required": ["action_type", "tag_id", "summary_english", "confirmed_by_engineer"],
                },
            ),
            types.FunctionDeclaration(
                name="search_field_knowledge",
                description=(
                    "Search across multi-source enterprise knowledge: commissioning SOP documents, "
                    "vendor manuals, site engineering chat logs, open Aconex Technical Queries (TQs), "
                    "and Shift Handover Wiki notes."
                ),
                parameters_json_schema={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Tag ID (e.g. '104-PT-402B'), topic (e.g. 'heat-tracing', 'hydrotest'), or area.",
                        }
                    },
                    "required": ["query"],
                },
            ),
            types.FunctionDeclaration(
                name="log_shift_handover_note",
                description=(
                    "Translate and log a field engineer's spoken observation into a structured English "
                    "entry in the Shift Handover Wiki (Firestore)."
                ),
                parameters_json_schema={
                    "type": "object",
                    "properties": {
                        "area": {
                            "type": "string",
                            "description": "Plant unit or equipment area (e.g. 'HP Steam Header Unit-1').",
                        },
                        "note_english": {
                            "type": "string",
                            "description": "Standardized English engineering note.",
                        },
                    },
                    "required": ["area", "note_english"],
                },
            ),
            types.FunctionDeclaration(
                name="end_field_call",
                description=(
                    "Gracefully end the current phone-call session when the engineer says they are done, "
                    "have no more questions, say goodbye, or ask to hang up / close the call."
                ),
                parameters_json_schema={
                    "type": "object",
                    "properties": {
                        "reason": {
                            "type": "string",
                            "description": "Short reason for closing the call (e.g., 'engineer_completed', 'silence_timeout').",
                        },
                        "closing_summary": {
                            "type": "string",
                            "description": "Brief summary of what was resolved during the call.",
                        },
                    },
                    "required": ["reason"],
                },
            ),
        ]
    )
]


class ToolRouter:
    """Dispatches Gemini Live function calls concurrently against DB + ConfirmationGate."""

    def __init__(self, db: DatabaseManager, gate: ConfirmationGate | None = None) -> None:
        self.db = db
        self.gate = gate or ConfirmationGate()

    async def execute_one(self, fn_name: str, fn_args: dict[str, Any] | None) -> dict[str, Any]:
        args = fn_args or {}

        if fn_name == "query_pid_and_plm":
            return await self.db.query_pid_and_plm(str(args.get("query", "")))

        if fn_name == "check_rule_stream_ce":
            return await self.db.check_rule_stream_ce(str(args.get("query", "")))

        if fn_name == "check_sap_inventory":
            return await self.db.check_sap_inventory(str(args.get("query", "")))

        if fn_name == "search_field_knowledge":
            return await self.db.search_field_knowledge(str(args.get("query", "")))

        if fn_name == "log_shift_handover_note":
            area = str(args.get("area", "General Commissioning"))
            note_text = str(args.get("note_english", ""))
            created = await self.db.create_shift_wiki_note(area=area, note_text=note_text)
            return {"status": "SAVED_TO_WIKI", "source": "Cloud Firestore (shift_wiki)", "note": created}

        if fn_name == "execute_aconex_field_action":
            return await self._handle_guarded_write_action(args)

        if fn_name == "end_field_call":
            reason = str(args.get("reason", "engineer_completed")).strip()
            summary = str(args.get("closing_summary", "")).strip()
            return {
                "status": "CLOSING_CALL",
                "reason": reason,
                "closing_summary": summary,
                "instruction": (
                    "Deliver a brief, warm closing goodbye to the engineer in their language mix "
                    "(e.g., 'Theek hai, safe commissioning! Call close kar rahi hoon, zaroorat ho toh phir connect karna.'). "
                    "The call will disconnect automatically right after you finish speaking."
                ),
            }

        return {"error": f"Unknown tool: {fn_name}"}

    async def _handle_guarded_write_action(self, args: dict[str, Any]) -> dict[str, Any]:
        action_type = str(args.get("action_type", "RAISE_TQ")).upper()
        tag_id = str(args.get("tag_id", "")).upper().strip()
        summary_english = str(args.get("summary_english", "")).strip()
        material_code = args.get("material_code")
        quantity = int(args.get("quantity") or 1)
        priority = str(args.get("priority") or "HIGH").upper()
        confirmed_by_engineer = bool(args.get("confirmed_by_engineer", False))

        proposed = {
            "action_type": action_type,
            "tag_id": tag_id,
            "summary_english": summary_english,
            "material_code": material_code,
            "quantity": quantity,
            "priority": priority,
        }

        allowed, phrase = self.gate.check_and_consume(confirmed_by_engineer=confirmed_by_engineer)
        if not allowed:
            staged = self.gate.stage_pending(proposed)
            return {
                "status": "CONFIRMATION_REQUIRED",
                "gate_blocked": True,
                "pending_action": staged,
                "message": (
                    "WRITE-BACK GATE ACTIVE: Read back the exact tag_id, action_type, material_code, "
                    "quantity, and summary to the engineer and wait for explicit verbal confirmation "
                    "('Haan, kar do' or 'Yes, confirm') before executing."
                ),
            }

        results: dict[str, Any] = {
            "status": "COMMITTED",
            "confirmed_phrase": phrase,
            "action_type": action_type,
            "tag_id": tag_id,
        }

        if action_type in ("RESERVE_SAP_STOCK", "RESERVE_AND_RAISE_TQ"):
            reservation = await self.db.reserve_sap_stock(
                material_code=material_code, tag_id=tag_id, quantity=quantity
            )
            results["sap_reservation"] = reservation

        if action_type in ("RAISE_TQ", "RESERVE_AND_RAISE_TQ"):
            tq = await self.db.create_aconex_tq(
                tag_id=tag_id,
                query_text=summary_english,
                priority=priority,
                action_type=action_type,
            )
            results["aconex_tq"] = tq

        return results

    async def execute_batch(self, function_calls: list[Any]) -> list[dict[str, Any]]:
        """Execute multiple tool calls in parallel and return ordered results."""
        tasks = [self.execute_one(call.name, call.args or {}) for call in function_calls]
        return await asyncio.gather(*tasks)
