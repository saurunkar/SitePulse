"""End-to-end local test harness for /ws/live WebSocket audio streaming, barge-in, and tool routing."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from fastapi.testclient import TestClient

from backend.main import app


class FakeLiveSession:
    """Simulates Vertex AI Gemini Live AsyncSession for deterministic local testing."""

    def __init__(self) -> None:
        self.realtime_audio_chunks: list[bytes] = []
        self.client_texts: list[str] = []
        self.tool_responses: list[list] = []
        self._incoming: asyncio.Queue = asyncio.Queue()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def send_realtime_input(self, **kwargs):
        audio = kwargs.get("audio")
        if audio is not None:
            self.realtime_audio_chunks.append(audio.data)
            # Respond to first audio chunk with parallel tool call
            if len(self.realtime_audio_chunks) == 1:
                await self._incoming.put(
                    SimpleNamespace(
                        server_content=None,
                        tool_call=SimpleNamespace(
                            function_calls=[
                                SimpleNamespace(
                                    id="call-pid",
                                    name="query_pid_and_plm",
                                    args={"query": "104-PT-402B"},
                                ),
                                SimpleNamespace(
                                    id="call-ce",
                                    name="check_rule_stream_ce",
                                    args={"query": "104-PT-402B"},
                                ),
                            ]
                        ),
                        tool_call_cancellation=None,
                    )
                )

    async def send_client_content(self, **kwargs):
        turns = kwargs.get("turns")
        text = turns.parts[0].text
        self.client_texts.append(text)
        if text == "TRIGGER_BARGE_IN":
            await self._incoming.put(
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=True,
                        model_turn=None,
                        turn_complete=False,
                        input_transcription=None,
                        output_transcription=None,
                    ),
                    tool_call=None,
                    tool_call_cancellation=None,
                )
            )
        elif text == "REQUEST_WRITE_UNCONFIRMED":
            await self._incoming.put(
                SimpleNamespace(
                    server_content=None,
                    tool_call=SimpleNamespace(
                        function_calls=[
                            SimpleNamespace(
                                id="call-write-1",
                                name="execute_aconex_field_action",
                                args={
                                    "action_type": "RESERVE_AND_RAISE_TQ",
                                    "tag_id": "104-PT-402B",
                                    "material_code": "MAT-YOKO-EJA110E-HP",
                                    "quantity": 1,
                                    "priority": "HIGH",
                                    "summary_english": "Reserve Yokogawa substitute and raise TQ.",
                                    "confirmed_by_engineer": True,
                                },
                            )
                        ]
                    ),
                    tool_call_cancellation=None,
                )
            )
        elif text == "Haan, kar do":
            await self._incoming.put(
                SimpleNamespace(
                    server_content=None,
                    tool_call=SimpleNamespace(
                        function_calls=[
                            SimpleNamespace(
                                id="call-write-2",
                                name="execute_aconex_field_action",
                                args={
                                    "action_type": "RESERVE_AND_RAISE_TQ",
                                    "tag_id": "104-PT-402B",
                                    "material_code": "MAT-YOKO-EJA110E-HP",
                                    "quantity": 1,
                                    "priority": "HIGH",
                                    "summary_english": "Reserve Yokogawa substitute and raise TQ.",
                                    "confirmed_by_engineer": True,
                                },
                            )
                        ]
                    ),
                    tool_call_cancellation=None,
                )
            )

    async def send_tool_response(self, *, function_responses):
        self.tool_responses.append(function_responses)
        first_resp = function_responses[0].response
        # After read tools succeed, emit 24kHz PCM audio chunk
        if first_resp.get("found"):
            pcm_24k = b"\x01\x00" * 480
            await self._incoming.put(
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=False,
                        model_turn=SimpleNamespace(
                            parts=[SimpleNamespace(inline_data=SimpleNamespace(data=pcm_24k), text=None)]
                        ),
                        turn_complete=True,
                        input_transcription=None,
                        output_transcription=SimpleNamespace(
                            text="Teamcenter ECN-449 shows heat-tracing required."
                        ),
                    ),
                    tool_call=None,
                    tool_call_cancellation=None,
                )
            )

    async def receive(self):
        while True:
            msg = await self._incoming.get()
            if msg is None:
                break
            yield msg


class FakeGenAIClient:
    def __init__(self, session: FakeLiveSession) -> None:
        self.session = session
        self.aio = SimpleNamespace(live=SimpleNamespace(connect=self._connect))

    def _connect(self, **kwargs):
        return self.session


def test_http_and_pwa_routes():
    app.state.genai_client = FakeGenAIClient(FakeLiveSession())
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/").status_code == 200
        assert client.get("/manifest.json").status_code == 200
        assert client.get("/sw.js").status_code == 200
        assert client.get("/audio-processor.js").status_code == 200

        dash = client.get("/api/dashboard")
        assert dash.status_code == 200
        data = dash.json()
        assert len(data["instruments"]) == 4
        assert len(data["aconex_tqs"]) >= 1
        assert len(data["shift_wiki"]) >= 1
        assert len(data["sop_documents"]) >= 3
        assert len(data["site_chat_logs"]) >= 3


def test_ws_live_audio_barge_in_and_guarded_write():
    fake_session = FakeLiveSession()
    app.state.genai_client = FakeGenAIClient(fake_session)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/live") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "session_ready"

            # 1. Stream 16kHz PCM audio bytes upstream
            pcm_16k = b"\x00\x01" * 2048
            ws.send_bytes(pcm_16k)

            # Expect parallel tool_call events + tool_result events + latency + 24kHz audio
            seen_types = []
            received_audio = b""
            for _ in range(10):
                msg = ws.receive()
                if msg.get("bytes"):
                    received_audio += msg["bytes"]
                elif msg.get("text"):
                    import json
                    payload = json.loads(msg["text"])
                    seen_types.append(payload["type"])
                    if payload["type"] == "turn_complete":
                        break

            assert len(fake_session.realtime_audio_chunks) == 1
            assert seen_types.count("tool_call") == 2
            assert seen_types.count("tool_result") == 2
            assert "latency" in seen_types
            assert len(received_audio) == 960

            # 2. Simulate server VAD barge-in interruption
            ws.send_json({"type": "text_input", "text": "TRIGGER_BARGE_IN"})
            interrupted_msg = ws.receive_json()
            assert interrupted_msg["type"] == "interrupted"

            # 3. Attempt write-back WITHOUT user confirmation -> blocked by gate
            ws.send_json({"type": "text_input", "text": "REQUEST_WRITE_UNCONFIRMED"})
            m1 = ws.receive_json()
            assert m1["type"] == "tool_call"
            m2 = ws.receive_json()
            assert m2["type"] == "confirmation_required"
            assert m2["pending_action"]["tag_id"] == "104-PT-402B"
            m3 = ws.receive_json()
            assert m3["type"] == "tool_result"
            assert m3["result"]["status"] == "CONFIRMATION_REQUIRED"

            # 4. Send explicit confirmation "Haan, kar do" -> gate unlocks and commits
            ws.send_json({"type": "text_input", "text": "Haan, kar do"})
            m4 = ws.receive_json()
            assert m4["type"] == "confirmation_detected"
            m5 = ws.receive_json()
            assert m5["type"] == "tool_call"
            m6 = ws.receive_json()
            assert m6["type"] == "tool_result"
            assert m6["result"]["status"] == "COMMITTED"
            assert m6["result"]["sap_reservation"]["reserved"] is True
            m7 = ws.receive_json()
            assert m7["type"] == "dashboard_update"
            assert len(m7["sap_reservations"]) == 1


class MultiTurnPerGeneratorFakeSession:
    """Simulates real google-genai AsyncSession.receive() exiting after each turn_complete."""

    def __init__(self) -> None:
        self.client_texts: list[str] = []
        self._incoming: asyncio.Queue = asyncio.Queue()
        self._closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        self._closed = True
        await self._incoming.put(None)
        return False

    async def send_realtime_input(self, **kwargs):
        return None

    async def send_client_content(self, **kwargs):
        turns = kwargs.get("turns")
        text = turns.parts[0].text
        self.client_texts.append(text)

        if text.startswith("[CALL_CONNECTED]"):
            await self._incoming.put(
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=False,
                        model_turn=SimpleNamespace(
                            parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b"\x01\x00" * 160), text=None)]
                        ),
                        turn_complete=True,
                        input_transcription=None,
                        output_transcription=SimpleNamespace(text="Hello! SitePulse here."),
                    ),
                    tool_call=None,
                    tool_call_cancellation=None,
                )
            )
        elif text == "Check 104-PT-402B":
            # Simulate tool_call followed immediately by an intermediate turn_complete
            # (before send_tool_response produces the spoken reply)
            await self._incoming.put(
                SimpleNamespace(
                    server_content=None,
                    tool_call=SimpleNamespace(
                        function_calls=[
                            SimpleNamespace(
                                id="call-1",
                                name="query_pid_and_plm",
                                args={"query": "104-PT-402B"},
                            )
                        ]
                    ),
                    tool_call_cancellation=None,
                )
            )
            await self._incoming.put(
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=False,
                        model_turn=None,
                        turn_complete=True,
                        input_transcription=None,
                        output_transcription=None,
                    ),
                    tool_call=None,
                    tool_call_cancellation=None,
                )
            )
        elif text == "Close the call":
            await self._incoming.put(
                SimpleNamespace(
                    server_content=None,
                    tool_call=SimpleNamespace(
                        function_calls=[
                            SimpleNamespace(
                                id="call-end",
                                name="end_field_call",
                                args={"reason": "engineer_completed"},
                            )
                        ]
                    ),
                    tool_call_cancellation=None,
                )
            )

    async def send_tool_response(self, *, function_responses):
        first = function_responses[0]
        if first.name == "query_pid_and_plm":
            await self._incoming.put(
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=False,
                        model_turn=SimpleNamespace(
                            parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b"\x02\x00" * 160), text=None)]
                        ),
                        turn_complete=True,
                        input_transcription=None,
                        output_transcription=SimpleNamespace(
                            text="104-PT-402B is at PLC-CAB-04 TB-14 per ECN-449."
                        ),
                    ),
                    tool_call=None,
                    tool_call_cancellation=None,
                )
            )
        elif first.name == "end_field_call":
            await self._incoming.put(
                SimpleNamespace(
                    server_content=SimpleNamespace(
                        interrupted=False,
                        model_turn=SimpleNamespace(
                            parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b"\x03\x00" * 160), text=None)]
                        ),
                        turn_complete=True,
                        input_transcription=None,
                        output_transcription=SimpleNamespace(text="Goodbye, safe commissioning!"),
                    ),
                    tool_call=None,
                    tool_call_cancellation=None,
                )
            )

    async def receive(self):
        # Match real google-genai: exit generator after each turn_complete!
        while not self._closed:
            msg = await self._incoming.get()
            if msg is None:
                break
            yield msg
            sc = getattr(msg, "server_content", None)
            if sc is not None and getattr(sc, "turn_complete", False):
                break


def test_ws_live_greeting_multi_turn_and_graceful_hangup():
    session = MultiTurnPerGeneratorFakeSession()
    app.state.genai_client = FakeGenAIClient(session)

    with TestClient(app) as client:
        with client.websocket_connect("/ws/live") as ws:
            ready = ws.receive_json()
            assert ready["type"] == "session_ready"

            # 1. Immediate greeting on connect
            greeting_text = ""
            while True:
                msg = ws.receive()
                if msg.get("text"):
                    import json
                    payload = json.loads(msg["text"])
                    if payload["type"] == "transcript":
                        greeting_text += payload["text"]
                    elif payload["type"] == "turn_complete":
                        break
            assert "Hello! SitePulse" in greeting_text

            # 2. Multi-turn query survives turn_complete & intermediate tool-turn turn_complete
            ws.send_json({"type": "text_input", "text": "Check 104-PT-402B"})
            turn2_events = []
            turn2_transcript = ""
            while True:
                msg = ws.receive()
                if msg.get("text"):
                    import json
                    payload = json.loads(msg["text"])
                    turn2_events.append(payload["type"])
                    if payload["type"] == "transcript":
                        turn2_transcript += payload["text"]
                    elif payload["type"] == "turn_complete":
                        break
            assert "tool_call" in turn2_events
            assert "tool_result" in turn2_events
            assert "PLC-CAB-04 TB-14" in turn2_transcript

            # 3. Graceful call closing via end_field_call
            ws.send_json({"type": "text_input", "text": "Close the call"})
            end_events = []
            while True:
                msg = ws.receive()
                if msg.get("text"):
                    import json
                    payload = json.loads(msg["text"])
                    end_events.append(payload["type"])
                    if payload["type"] == "call_ended":
                        assert payload["reason"] == "engineer_completed"
                        break
            assert "turn_complete" in end_events
            assert "call_ended" in end_events
