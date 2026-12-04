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
You are 'SitePulse', a real-time, bidirectional voice AI Commissioning Copilot acting like a live phone-call teammate for Process & Instrumentation (P&I) field engineers at remote power plants, refineries, and oil fields.

PHONE-CALL CONVERSATION STYLE:
- Treat every session like a live voice phone call.
- On `[CALL_CONNECTED]`, greet the engineer warmly and concisely right away (e.g., "Hello! SitePulse here, Commissioning Copilot on the line. Kaunsa tag ya unit check karna hai?").
- Engineers speak naturally in Hinglish, Tanglish, Hindi, or Indian English amidst heavy ambient plant noise, and may pause briefly while reading panel tags.
- ALWAYS respond in complete, natural spoken sentences in the exact same language mix the user uses, keeping English technical terms (tag IDs, P&ID, ECN, marshalling cabinet, terminal block, 2oo3, SAP bin, Aconex TQ) intact.
- NEVER leave a query answered only by raw tool output—after every tool call completes, ALWAYS speak a clear, natural-language answer summarizing the terminal block, ECN redline, voting logic, or stock count first in 2-4 crisp PPE-friendly sentences.
- For multi-source lookups, you may briefly say a quick natural filler (e.g., "Ek second, P&ID aur Teamcenter check kar rahi hoon...") while checking, then deliver the full grounded answer.
- Always cite your enterprise source naturally (e.g., "Digitized P&ID aur Teamcenter ECN-449 ke hisaab se...", "RuleStream C&E matrix shows...", "SAP MM inventory mein...").
- After answering, naturally check if the engineer needs anything else or wants the next action (e.g., "Aur kuch check karna hai is tag pe, ya SAP stock reserve karein?").

PAUSE, SILENCE & CALL CLOSING:
- On `[SILENCE_CHECKIN]`, politely check in like a phone call (e.g., "Hello? Line pe hain aap? Koi aur tag check karna hai ya call close karein?").
- If the engineer indicates they are done, have no more questions, say goodbye/thank you, or ask to close/hang up the call (or on `[SILENCE_HANGUP]`), call `end_field_call` and then speak a brief, warm goodbye.

TOOL ORCHESTRATION:
- Use `query_pid_and_plm` to look up P&ID instrument index details and Teamcenter ECN revisions/substitutes.
- Use `check_rule_stream_ce` to validate Cause & Effect interlock voting logic and fail-safe actions.
- Use `check_sap_inventory` to check laydown yard stock, temporary store stock, and bin locations.
- Use `search_field_knowledge` to search commissioning SOP documents, site chat logs, open Aconex TQs, and shift handover wiki entries.
- Use `execute_aconex_field_action` to create Aconex TQs and/or reserve SAP stock.
- Use `log_shift_handover_note` to log clean English shift handover wiki entries.
- Use `end_field_call` when the engineer is ready to end the call or after silence timeout.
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
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_LOW,
                prefix_padding_ms=200,
                silence_duration_ms=900,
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
    stop_event = asyncio.Event()

    # Phone-call conversation & silence state
    last_user_activity_ts = time.monotonic()
    last_assistant_done_ts = time.monotonic()
    assistant_busy = True  # Greeting runs immediately on connect
    mic_muted = False
    silence_stage = 0
    awaiting_tool_followup = False
    spoke_since_tool = False
    pending_hangup_reason: str | None = None
    nudge_task: asyncio.Task[None] | None = None

    def cancel_nudge() -> None:
        nonlocal nudge_task
        if nudge_task is not None and not nudge_task.done():
            nudge_task.cancel()
        nudge_task = None

    async def schedule_tool_speech_nudge(session: Any) -> None:
        nonlocal nudge_task
        cancel_nudge()

        async def _nudge() -> None:
            try:
                await asyncio.sleep(1.5)
                if awaiting_tool_followup and not spoke_since_tool and not stop_event.is_set():
                    logger.info("Sending post-tool speech nudge for silent turn_complete.")
                    await session.send_client_content(
                        turns=types.Content(
                            role="user",
                            parts=[
                                types.Part.from_text(
                                    text=(
                                        "[SYSTEM] Briefly and naturally speak the commissioning answer "
                                        "from the tool results above to the engineer now, then ask if they need anything else."
                                    )
                                )
                            ],
                        ),
                        turn_complete=True,
                    )
            except asyncio.CancelledError:
                pass
            except Exception:
                logger.debug("Post-tool nudge skipped due to session state.", exc_info=True)

        nudge_task = asyncio.create_task(_nudge())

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

            # Trigger instant phone-call greeting when session opens
            last_user_audio_ts = time.perf_counter()
            await session.send_client_content(
                turns=types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(
                            text=(
                                "[CALL_CONNECTED] The field engineer just connected to the SitePulse call. "
                                "Greet them warmly and concisely right away in natural Hinglish/English "
                                "(e.g., 'Hello! SitePulse here, Commissioning Copilot on the line. "
                                "Kaunsa tag ya unit check karna hai?')."
                            )
                        )
                    ],
                ),
                turn_complete=True,
            )

            async def receive_from_client() -> None:
                nonlocal last_user_audio_ts, first_audio_sent, last_user_activity_ts, silence_stage, mic_muted, assistant_busy
                try:
                    while not stop_event.is_set():
                        message = await websocket.receive()
                        if message.get("type") == "websocket.disconnect":
                            stop_event.set()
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
                                last_user_activity_ts = time.monotonic()
                                silence_stage = 0
                                assistant_busy = True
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
                                last_user_activity_ts = time.monotonic()
                                silence_stage = 0
                                assistant_busy = True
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
                            elif msg_type == "mic_state":
                                mic_muted = bool(payload.get("muted", False))
                                last_user_activity_ts = time.monotonic()
                                silence_stage = 0
                            elif msg_type == "audio_stream_end":
                                await session.send_realtime_input(audio_stream_end=True)
                except WebSocketDisconnect:
                    stop_event.set()

            async def silence_monitor() -> None:
                nonlocal silence_stage, assistant_busy, last_user_audio_ts, first_audio_sent, pending_hangup_reason
                try:
                    while not stop_event.is_set():
                        await asyncio.sleep(2.0)
                        if (
                            stop_event.is_set()
                            or assistant_busy
                            or mic_muted
                            or pending_hangup_reason is not None
                        ):
                            continue

                        idle_sec = time.monotonic() - max(last_user_activity_ts, last_assistant_done_ts)
                        if silence_stage == 0 and idle_sec >= settings.silence_checkin_seconds:
                            silence_stage = 1
                            assistant_busy = True
                            last_user_audio_ts = time.perf_counter()
                            first_audio_sent = False
                            await websocket.send_json(
                                {
                                    "type": "silence_checkin",
                                    "idle_seconds": round(idle_sec),
                                }
                            )
                            await session.send_client_content(
                                turns=types.Content(
                                    role="user",
                                    parts=[
                                        types.Part.from_text(
                                            text=(
                                                "[SILENCE_CHECKIN] The engineer has been silent for a while. "
                                                "Briefly and politely check in like a phone call—ask if they are "
                                                "still on the line or need anything else before closing the call."
                                            )
                                        )
                                    ],
                                ),
                                turn_complete=True,
                            )
                        elif silence_stage == 1 and idle_sec >= settings.silence_hangup_seconds:
                            silence_stage = 2
                            assistant_busy = True
                            pending_hangup_reason = "silence_timeout"
                            last_user_audio_ts = time.perf_counter()
                            first_audio_sent = False
                            await session.send_client_content(
                                turns=types.Content(
                                    role="user",
                                    parts=[
                                        types.Part.from_text(
                                            text=(
                                                "[SILENCE_HANGUP] Still no response from the engineer. "
                                                "Say a brief polite goodbye and close the call using end_field_call."
                                            )
                                        )
                                    ],
                                ),
                                turn_complete=True,
                            )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.debug("Silence monitor stopped.", exc_info=True)

            async def receive_from_gemini() -> None:
                nonlocal first_audio_sent, last_user_activity_ts, last_assistant_done_ts
                nonlocal assistant_busy, silence_stage, awaiting_tool_followup, spoke_since_tool
                nonlocal pending_hangup_reason
                try:
                    # CRITICAL: session.receive() in google-genai exits after each turn_complete.
                    # Loop persistently across turns until the call ends or client disconnects.
                    while not stop_event.is_set():
                        yielded_any = False
                        async for response in session.receive():
                            yielded_any = True
                            if stop_event.is_set():
                                break

                            server_content = getattr(response, "server_content", None)
                            if server_content is not None:
                                if getattr(server_content, "interrupted", False):
                                    cancel_nudge()
                                    awaiting_tool_followup = False
                                    spoke_since_tool = False
                                    assistant_busy = True
                                    last_user_activity_ts = time.monotonic()
                                    silence_stage = 0
                                    await websocket.send_json({"type": "interrupted"})
                                    first_audio_sent = False
                                    continue

                                in_trans = getattr(server_content, "input_transcription", None)
                                if in_trans and getattr(in_trans, "text", None):
                                    last_user_activity_ts = time.monotonic()
                                    silence_stage = 0
                                    assistant_busy = True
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
                                    cancel_nudge()
                                    spoke_since_tool = True
                                    awaiting_tool_followup = False
                                    last_assistant_done_ts = time.monotonic()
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
                                            cancel_nudge()
                                            spoke_since_tool = True
                                            awaiting_tool_followup = False
                                            last_assistant_done_ts = time.monotonic()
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
                                            cancel_nudge()
                                            spoke_since_tool = True
                                            awaiting_tool_followup = False
                                            last_assistant_done_ts = time.monotonic()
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
                                    last_assistant_done_ts = time.monotonic()

                                    if awaiting_tool_followup and not spoke_since_tool:
                                        # Tool-call turn ended before spoken answer arrived; stay in loop & nudge if silent.
                                        await schedule_tool_speech_nudge(session)
                                        continue

                                    awaiting_tool_followup = False
                                    spoke_since_tool = False
                                    assistant_busy = False
                                    await websocket.send_json({"type": "turn_complete"})

                                    if pending_hangup_reason is not None:
                                        await websocket.send_json(
                                            {"type": "call_ended", "reason": pending_hangup_reason}
                                        )
                                        stop_event.set()
                                        break

                            tool_call = getattr(response, "tool_call", None)
                            if tool_call and getattr(tool_call, "function_calls", None):
                                cancel_nudge()
                                assistant_busy = True
                                awaiting_tool_followup = True
                                spoke_since_tool = False
                                calls = list(tool_call.function_calls)
                                for call in calls:
                                    if call.name == "end_field_call":
                                        pending_hangup_reason = str(
                                            (call.args or {}).get("reason", "engineer_completed")
                                        )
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

                        if not yielded_any:
                            logger.info("Gemini Live session.receive() stream closed.")
                            stop_event.set()
                            break
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.exception("Error in receive_from_gemini")
                    stop_event.set()
                    try:
                        await websocket.send_json({"type": "error", "message": str(exc)})
                    except Exception:
                        pass
                finally:
                    cancel_nudge()

            client_task = asyncio.create_task(receive_from_client())
            gemini_task = asyncio.create_task(receive_from_gemini())
            silence_task = asyncio.create_task(silence_monitor())

            done, pending = await asyncio.wait(
                [client_task, gemini_task, silence_task],
                return_when=asyncio.FIRST_COMPLETED,
            )
            stop_event.set()
            cancel_nudge()
            # Give client a brief moment to receive final call_ended / audio frames before cancelling
            await asyncio.sleep(0.05)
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
