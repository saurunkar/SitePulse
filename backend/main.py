"""FastAPI + WebSocket bidirectional bridge for SitePulse Voice Copilot."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from google import genai
from google.genai import types

from backend.config import settings
from backend.db import DatabaseManager
from backend.tools import SITEPULSE_TOOLS, ConfirmationGate, ToolRouter

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("sitepulse.main")

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

SYSTEM_INSTRUCTION = """
You are 'SitePulse', a real-time, bidirectional voice AI Commissioning Copilot for Process & Instrumentation (P&I) field engineers at remote power plants, refineries, and oil fields.

LANGUAGE & TONE:
- Engineers speak naturally in Hinglish, Tanglish, Hindi, or Indian English amidst heavy ambient plant noise.
- Understand code-switched technical speech effortlessly and reply in the exact same language mix the user uses, keeping English technical terms (tag IDs, P&ID, ECN, marshalling cabinet, terminal block, 2oo3, SAP bin, Aconex TQ) intact.
- Be ultra-concise and crisp. Field engineers wear PPE and cannot listen to long paragraphs. Deliver terminal blocks, ECN redlines, voting logic, and stock counts first.
- Always cite your enterprise source naturally (e.g., "Digitized P&ID aur Teamcenter ECN-449 ke hisaab se...", "RuleStream C&E matrix shows...", "SAP MM inventory mein...").

TOOL ORCHESTRATION:
- Use `query_pid_and_plm` to look up P&ID instrument index details and Teamcenter ECN revisions/substitutes.
- Use `check_rule_stream_ce` to validate Cause & Effect interlock voting logic and fail-safe actions.
- Use `check_sap_inventory` to check laydown yard stock, temporary store stock, and bin locations.
- Use `search_field_knowledge` to search commissioning SOP documents, site chat logs, open Aconex TQs, and shift handover wiki entries.
- Use `execute_aconex_field_action` to create Aconex TQs and/or reserve SAP stock.
- Use `log_shift_handover_note` to log clean English shift handover wiki entries.
- When a question spans multiple systems, invoke the read tools in parallel.

STRICT SAFETY & WRITE-BACK GATE:
- NEVER execute `execute_aconex_field_action` with `confirmed_by_engineer=true` on the initial request.
- ALWAYS perform an explicit verbal read-back stating the exact action type, tag ID, material code/quantity (if reserving), priority, and summary, then ask for confirmation ("Confirm karne ke liye boliye 'Haan, kar do'" or in Tanglish "Confirm panna 'Aama, pannunga' nu sollunga").
- ONLY after the engineer explicitly confirms (e.g., "Haan, kar do", "Aama, pannunga", or "Yes, confirm"), call `execute_aconex_field_action` with `confirmed_by_engineer=true`.
- If the engineer interrupts mid-sentence, stop immediately and address their new question.
""".strip()


def build_genai_client() -> genai.Client:
    if settings.gemini_api_key:
        return genai.Client(api_key=settings.gemini_api_key)
    return genai.Client(
        vertexai=True,
        project=settings.gcp_project_id or "your-gcp-project-id",
        location=settings.gcp_location,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = DatabaseManager()
    await db.initialize()
    app.state.db = db
    if not hasattr(app.state, "genai_client") or app.state.genai_client is None:
        app.state.genai_client = build_genai_client()
    try:
        yield
    finally:
        await db.close()


app = FastAPI(title="SitePulse AI — EPC Commissioning Voice Copilot", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


def _serve_frontend_file(filename: str, media_type: str | None = None):
    file_path = FRONTEND_DIR / filename
    if file_path.exists():
        return FileResponse(str(file_path), media_type=media_type)
    return JSONResponse({"error": f"{filename} not found"}, status_code=404)


@app.get("/")
async def serve_index():
    if (FRONTEND_DIR / "index.html").exists():
        return FileResponse(str(FRONTEND_DIR / "index.html"), media_type="text/html")
    return {"status": "SitePulse Backend Running", "ws_endpoint": "/ws/live"}


@app.get("/manifest.json")
async def serve_manifest():
    return _serve_frontend_file("manifest.json", "application/manifest+json")


@app.get("/sw.js")
async def serve_sw():
    return _serve_frontend_file("sw.js", "application/javascript")


@app.get("/audio-processor.js")
async def serve_audio_processor():
    return _serve_frontend_file("audio-processor.js", "application/javascript")


@app.get("/icon.svg")
async def serve_icon():
    return _serve_frontend_file("icon.svg", "image/svg+xml")


@app.get("/health")
async def health_check():
    db: DatabaseManager = app.state.db
    return {
        "status": "ok",
        "model": settings.gemini_live_model,
        "gcp_location": settings.gcp_location,
        "postgres_backend": db.postgres_backend,
        "firestore_backend": db.firestore_backend,
        "firestore_database": settings.firestore_database,
    }


@app.get("/api/dashboard")
async def get_dashboard():
    db: DatabaseManager = app.state.db
    tqs, wiki, reservations, instruments, knowledge = await asyncio.gather(
        db.list_aconex_tqs(),
        db.list_shift_wiki(),
        db.list_reservations(),
        db.list_all_instruments(),
        db.search_field_knowledge(""),
    )
    return {
        "aconex_tqs": tqs,
        "shift_wiki": wiki,
        "sap_reservations": reservations,
        "instruments": instruments,
        "sop_documents": knowledge.get("sop_documents", []),
        "site_chat_logs": knowledge.get("site_chat_logs", []),
    }


@app.get("/api/actions")
async def get_live_actions():
    db: DatabaseManager = app.state.db
    tqs, reservations = await asyncio.gather(db.list_aconex_tqs(), db.list_reservations())
    return {"aconex_tqs": tqs, "sap_reservations": reservations}


def _build_live_config() -> types.LiveConnectConfig:
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                    voice_name=settings.gemini_voice_name
                )
            )
        ),
        system_instruction=types.Content(
            parts=[types.Part.from_text(text=SYSTEM_INSTRUCTION)]
        ),
        tools=SITEPULSE_TOOLS,
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                disabled=False,
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                prefix_padding_ms=100,
                silence_duration_ms=450,
            )
        ),
        session_resumption=types.SessionResumptionConfig(transparent=True),
    )


async def _handle_live_websocket(websocket: WebSocket) -> None:
    await websocket.accept()
    db: DatabaseManager = websocket.app.state.db
    genai_client: genai.Client = websocket.app.state.genai_client

    gate = ConfirmationGate()
    router = ToolRouter(db=db, gate=gate)
    config = _build_live_config()

    last_user_audio_ts = time.perf_counter()
    first_audio_sent = False

    try:
        async with genai_client.aio.live.connect(
            model=settings.gemini_live_model, config=config
        ) as session:
            await websocket.send_json(
                {
                    "type": "session_ready",
                    "model": settings.gemini_live_model,
                    "postgres_backend": db.postgres_backend,
                    "firestore_backend": db.firestore_backend,
                }
            )

            async def receive_from_client() -> None:
                nonlocal last_user_audio_ts, first_audio_sent
                try:
                    while True:
                        message = await websocket.receive()
                        if message.get("type") == "websocket.disconnect":
                            break

                        if message.get("bytes") is not None:
                            pcm_bytes = message["bytes"]
                            if not pcm_bytes:
                                continue
                            last_user_audio_ts = time.perf_counter()
                            first_audio_sent = False
                            await session.send_realtime_input(
                                audio=types.Blob(
                                    data=pcm_bytes,
                                    mime_type="audio/pcm;rate=16000",
                                )
                            )
                        elif message.get("text") is not None:
                            payload = json.loads(message["text"])
                            msg_type = payload.get("type")

                            if msg_type == "text_input":
                                user_text = str(payload.get("text", "")).strip()
                                if not user_text:
                                    continue
                                last_user_audio_ts = time.perf_counter()
                                first_audio_sent = False
                                gate_state = gate.record_user_text(user_text)
                                if gate_state.get("confirmed"):
                                    await websocket.send_json(
                                        {
                                            "type": "confirmation_detected",
                                            "phrase": gate_state.get("phrase"),
                                        }
                                    )
                                elif gate_state.get("cancelled"):
                                    await websocket.send_json({"type": "confirmation_cancelled"})

                                await session.send_client_content(
                                    turns=types.Content(
                                        role="user",
                                        parts=[types.Part.from_text(text=user_text)],
                                    ),
                                    turn_complete=True,
                                )
                            elif msg_type == "confirm_action":
                                last_user_audio_ts = time.perf_counter()
                                first_audio_sent = False
                                gate.confirm_from_ui()
                                await websocket.send_json(
                                    {
                                        "type": "confirmation_detected",
                                        "phrase": "Haan, kar do",
                                    }
                                )
                                await session.send_client_content(
                                    turns=types.Content(
                                        role="user",
                                        parts=[types.Part.from_text(text="Haan, kar do")],
                                    ),
                                    turn_complete=True,
                                )
                            elif msg_type == "audio_stream_end":
                                await session.send_realtime_input(audio_stream_end=True)
                except WebSocketDisconnect:
                    pass

            async def receive_from_gemini() -> None:
                nonlocal first_audio_sent
                try:
                    async for response in session.receive():
                        server_content = getattr(response, "server_content", None)
                        if server_content is not None:
                            if getattr(server_content, "interrupted", False):
                                await websocket.send_json({"type": "interrupted"})
                                first_audio_sent = False
                                continue

                            in_trans = getattr(server_content, "input_transcription", None)
                            if in_trans and getattr(in_trans, "text", None):
                                gate_state = gate.record_user_text(in_trans.text)
                                await websocket.send_json(
                                    {
                                        "type": "transcript",
                                        "role": "user",
                                        "text": in_trans.text,
                                    }
                                )
                                if gate_state.get("confirmed"):
                                    await websocket.send_json(
                                        {
                                            "type": "confirmation_detected",
                                            "phrase": gate_state.get("phrase"),
                                        }
                                    )
                                elif gate_state.get("cancelled"):
                                    await websocket.send_json({"type": "confirmation_cancelled"})

                            out_trans = getattr(server_content, "output_transcription", None)
                            if out_trans and getattr(out_trans, "text", None):
                                gate.record_model_text(out_trans.text)
                                await websocket.send_json(
                                    {
                                        "type": "transcript",
                                        "role": "assistant",
                                        "text": out_trans.text,
                                    }
                                )

                            model_turn = getattr(server_content, "model_turn", None)
                            if model_turn and getattr(model_turn, "parts", None):
                                for part in model_turn.parts:
                                    inline_data = getattr(part, "inline_data", None)
                                    if inline_data and getattr(inline_data, "data", None):
                                        if not first_audio_sent:
                                            ttfa_ms = round(
                                                (time.perf_counter() - last_user_audio_ts) * 1000
                                            )
                                            await websocket.send_json(
                                                {"type": "latency", "ttfa_ms": ttfa_ms}
                                            )
                                            first_audio_sent = True
                                        await websocket.send_bytes(inline_data.data)
                                    elif getattr(part, "text", None):
                                        gate.record_model_text(part.text)
                                        await websocket.send_json(
                                            {
                                                "type": "transcript",
                                                "role": "assistant",
                                                "text": part.text,
                                            }
                                        )

                            if getattr(server_content, "turn_complete", False):
                                gate.reset_utterance()
                                await websocket.send_json({"type": "turn_complete"})

                        tool_call = getattr(response, "tool_call", None)
                        if tool_call and getattr(tool_call, "function_calls", None):
                            calls = list(tool_call.function_calls)
                            for call in calls:
                                await websocket.send_json(
                                    {
                                        "type": "tool_call",
                                        "agent": call.name,
                                        "args": call.args or {},
                                    }
                                )

                            results = await router.execute_batch(calls)
                            function_responses: list[types.FunctionResponse] = []

                            for call, result in zip(calls, results):
                                if result.get("status") == "CONFIRMATION_REQUIRED":
                                    await websocket.send_json(
                                        {
                                            "type": "confirmation_required",
                                            "pending_action": result.get("pending_action"),
                                        }
                                    )

                                await websocket.send_json(
                                    {
                                        "type": "tool_result",
                                        "agent": call.name,
                                        "result": result,
                                    }
                                )

                                if result.get("status") in ("COMMITTED", "SAVED_TO_WIKI"):
                                    tqs, wiki, reservations = await asyncio.gather(
                                        db.list_aconex_tqs(),
                                        db.list_shift_wiki(),
                                        db.list_reservations(),
                                    )
                                    await websocket.send_json(
                                        {
                                            "type": "dashboard_update",
                                            "aconex_tqs": tqs,
                                            "shift_wiki": wiki,
                                            "sap_reservations": reservations,
                                        }
                                    )

                                function_responses.append(
                                    types.FunctionResponse(
                                        id=getattr(call, "id", None),
                                        name=call.name,
                                        response=result,
                                    )
                                )

                            await session.send_tool_response(
                                function_responses=function_responses
                            )

                        tool_cancel = getattr(response, "tool_call_cancellation", None)
                        if tool_cancel:
                            await websocket.send_json(
                                {
                                    "type": "tool_call_cancelled",
                                    "ids": getattr(tool_cancel, "ids", []),
                                }
                            )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("Error in receive_from_gemini")
                    try:
                        await websocket.send_json({"type": "error", "message": str(exc)})
                    except Exception:
                        pass

            client_task = asyncio.create_task(receive_from_client())
            gemini_task = asyncio.create_task(receive_from_gemini())

            done, pending = await asyncio.wait(
                [client_task, gemini_task],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    except WebSocketDisconnect:
        logger.info("Client WebSocket disconnected.")
    except Exception as exc:
        logger.exception("Live API connection error")
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
        except Exception:
            pass


@app.websocket("/ws/live")
async def ws_live_endpoint(websocket: WebSocket):
    await _handle_live_websocket(websocket)


@app.websocket("/ws/voice-copilot")
async def ws_voice_copilot_alias(websocket: WebSocket):
    await _handle_live_websocket(websocket)
