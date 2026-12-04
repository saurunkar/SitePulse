"""Tests for database seed queries, parallel tool routing, and write-back confirmation gate."""

from __future__ import annotations

from types import SimpleNamespace
import pytest
import pytest_asyncio

from backend.config import Settings
from backend.db import DatabaseManager
from backend.tools import ConfirmationGate, ToolRouter


@pytest_asyncio.fixture
async def db():
    mgr = DatabaseManager(Settings(database_url="", use_firestore=False, allow_local_fallback=True))
    await mgr.initialize()
    try:
        yield mgr
    finally:
        await mgr.close()


@pytest.mark.asyncio
async def test_parallel_read_tools_return_seeded_data(db: DatabaseManager):
    router = ToolRouter(db=db)

    calls = [
        SimpleNamespace(name="query_pid_and_plm", args={"query": "104-PT-402B"}),
        SimpleNamespace(name="check_rule_stream_ce", args={"query": "104-PT-402B"}),
        SimpleNamespace(name="check_sap_inventory", args={"query": "104-PT-402B"}),
    ]
    pid_res, ce_res, sap_res = await router.execute_batch(calls)

    assert pid_res["found"] is True
    assert pid_res["records"][0]["terminal_block"] == "PLC-CAB-04 TB-14"
    assert pid_res["records"][0]["ecn_id"] == "ECN-449"
    assert pid_res["records"][0]["approved_substitute"] == "Yokogawa EJA110E-HP"

    assert ce_res["found"] is True
    assert ce_res["interlocks"][0]["interlock_id"] == "CE-INT-01"
    assert "58.5 bar(g)" in ce_res["interlocks"][0]["voting_logic"]

    assert sap_res["found"] is True
    assert sap_res["inventory"][0]["material_code"] == "MAT-YOKO-EJA110E-HP"
    assert sap_res["inventory"][0]["temp_store_qty"] == 3
    assert sap_res["inventory"][0]["bin_location"] == "Temp-Store-2/Bin-19"


@pytest.mark.asyncio
async def test_multi_source_search_field_knowledge(db: DatabaseManager):
    router = ToolRouter(db=db)
    res = await router.execute_one("search_field_knowledge", {"query": "104-PT-402B"})

    assert res["found"] is True
    assert len(res["sop_documents"]) >= 1
    assert res["sop_documents"][0]["doc_id"] == "SOP-LOOP-104"
    assert len(res["site_chat_logs"]) >= 1
    assert res["site_chat_logs"][0]["chat_id"] == "CHAT-101"
    assert len(res["aconex_tqs"]) >= 1
    assert res["aconex_tqs"][0]["tq_id"] == "TQ-2026-094"


@pytest.mark.asyncio
async def test_tanglish_confirmation_and_cancellation_gate(db: DatabaseManager):
    gate = ConfirmationGate()
    router = ToolRouter(db=db, gate=gate)

    staged = await router.execute_one(
        "execute_aconex_field_action",
        {
            "action_type": "RAISE_TQ",
            "tag_id": "201-FT-101A",
            "priority": "MEDIUM",
            "summary_english": "Verify Hastelloy C flange torque.",
            "confirmed_by_engineer": False,
        },
    )
    assert staged["status"] == "CONFIRMATION_REQUIRED"

    # Tanglish cancel
    cancelled = gate.record_user_text("Venda, niruthu")
    assert cancelled["cancelled"] is True
    assert gate.pending_action is None

    # Re-stage and confirm in Tanglish
    await router.execute_one(
        "execute_aconex_field_action",
        {
            "action_type": "RAISE_TQ",
            "tag_id": "201-FT-101A",
            "priority": "MEDIUM",
            "summary_english": "Verify Hastelloy C flange torque.",
            "confirmed_by_engineer": False,
        },
    )
    confirmed = gate.record_user_text("Aama, pannunga")
    assert confirmed["confirmed"] is True

    committed = await router.execute_one(
        "execute_aconex_field_action",
        {
            "action_type": "RAISE_TQ",
            "tag_id": "201-FT-101A",
            "priority": "MEDIUM",
            "summary_english": "Verify Hastelloy C flange torque.",
            "confirmed_by_engineer": True,
        },
    )
    assert committed["status"] == "COMMITTED"
    assert committed["aconex_tq"]["tag_id"] == "201-FT-101A"


@pytest.mark.asyncio
async def test_write_back_guardrail_blocks_without_explicit_confirmation(db: DatabaseManager):
    gate = ConfirmationGate()
    router = ToolRouter(db=db, gate=gate)

    # Initial user request (contains "kar do", must NOT bypass confirmation gate)
    initial_state = gate.record_user_text(
        "Ek MAT-YOKO-EJA110E-HP reserve kar do aur 104-PT-402B ke liye TQ raise kar do."
    )
    assert initial_state["confirmed"] is False

    # Even if LLM attempts confirmed_by_engineer=True prematurely, gate blocks it!
    res_blocked = await router.execute_one(
        "execute_aconex_field_action",
        {
            "action_type": "RESERVE_AND_RAISE_TQ",
            "tag_id": "104-PT-402B",
            "material_code": "MAT-YOKO-EJA110E-HP",
            "quantity": 1,
            "priority": "HIGH",
            "summary_english": "Reserve 1x Yokogawa EJA110E-HP and raise TQ for zero drift.",
            "confirmed_by_engineer": True,
        },
    )
    assert res_blocked["status"] == "CONFIRMATION_REQUIRED"
    assert res_blocked["gate_blocked"] is True

    # Verify DB stock and Aconex TQs were NOT modified
    sap_check = await db.check_sap_inventory("MAT-YOKO-EJA110E-HP")
    assert sap_check["inventory"][0]["temp_store_qty"] == 3
    tqs_before = await db.list_aconex_tqs()
    assert len(tqs_before) == 1

    # Engineer cancels -> clears staged action
    cancel_state = gate.record_user_text("Nahi, ruko cancel karo")
    assert cancel_state["cancelled"] is True
    assert gate.pending_action is None


@pytest.mark.asyncio
async def test_write_back_guardrail_commits_after_haan_kar_do(db: DatabaseManager):
    gate = ConfirmationGate()
    router = ToolRouter(db=db, gate=gate)

    # Step 1: Stage read-back
    staged = await router.execute_one(
        "execute_aconex_field_action",
        {
            "action_type": "RESERVE_AND_RAISE_TQ",
            "tag_id": "104-PT-402B",
            "material_code": "MAT-YOKO-EJA110E-HP",
            "quantity": 1,
            "priority": "HIGH",
            "summary_english": "Reserve 1x Yokogawa EJA110E-HP from Bin-19 and raise TQ.",
            "confirmed_by_engineer": False,
        },
    )
    assert staged["status"] == "CONFIRMATION_REQUIRED"

    # Step 2: Explicit verbal confirmation
    conf = gate.record_user_text("Haan, kar do")
    assert conf["confirmed"] is True

    # Step 3: Execute confirmed write
    committed = await router.execute_one(
        "execute_aconex_field_action",
        {
            "action_type": "RESERVE_AND_RAISE_TQ",
            "tag_id": "104-PT-402B",
            "material_code": "MAT-YOKO-EJA110E-HP",
            "quantity": 1,
            "priority": "HIGH",
            "summary_english": "Reserve 1x Yokogawa EJA110E-HP from Bin-19 and raise TQ.",
            "confirmed_by_engineer": True,
        },
    )
    assert committed["status"] == "COMMITTED"
    assert committed["sap_reservation"]["reserved"] is True
    assert committed["sap_reservation"]["reservation"]["remaining_temp_store_qty"] == 2
    assert committed["aconex_tq"]["tag_id"] == "104-PT-402B"

    tqs_after = await db.list_aconex_tqs()
    assert len(tqs_after) == 2


@pytest.mark.asyncio
async def test_end_field_call_tool_returns_closing_instruction(db: DatabaseManager):
    router = ToolRouter(db=db)
    res = await router.execute_one(
        "end_field_call",
        {"reason": "engineer_completed", "closing_summary": "Verified 104-PT-402B and raised TQ."},
    )
    assert res["status"] == "CLOSING_CALL"
    assert res["reason"] == "engineer_completed"
    assert "goodbye" in res["instruction"].lower()
