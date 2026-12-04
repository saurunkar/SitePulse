# SitePulse Cloud Deployment Verification & Sample Conversation (`test.md`)

This document provides an end-to-end verification script and sample field-engineer conversation to test the **live deployed Google Cloud Run** instance of **SitePulse Voice Copilot** (`sitepulse-copilot` in project `antig-495215`, region `us-central1`), backed by **Vertex AI Gemini Live API (`gemini-live-2.5-flash-native-audio`)**, **Cloud SQL (PostgreSQL 15)**, and **Cloud Firestore (`sitepulse-db`)**.

---

## 1. Pre-Flight Cloud Infrastructure Checks

Replace `<CLOUD_RUN_URL>` with your deployed Cloud Run service URL (e.g., `https://sitepulse-copilot-<hash>-uc.a.run.app`).

### 1.1 Health Endpoint (`GET /health`)
Run in PowerShell or browser:
```powershell
Invoke-RestMethod -Uri "<CLOUD_RUN_URL>/health"
```
**Verify response JSON:**
- `status`: `"ok"`
- `model`: `"gemini-live-2.5-flash-native-audio"`
- `gcp_location`: `"us-central1"`
- `postgres_backend`: `"postgresql"` *(must NOT be `"sqlite_fallback"`)*
- `firestore_backend`: `"firestore"` *(must NOT be `"memory_fallback"`)*
- `firestore_database`: `"sitepulse-db"`

### 1.2 Seed Data & Dashboard Endpoint (`GET /api/dashboard`)
```powershell
Invoke-RestMethod -Uri "<CLOUD_RUN_URL>/api/dashboard"
```
**Verify seeded records are present:**
- `instruments`: 4 rows (`104-PT-402B`, `201-FT-101A`, `305-TT-303C`, `402-LV-501B`)
- `sop_documents`: 3 rows (`SOP-LOOP-104`, `SOP-BFW-201`, `SOP-GT-305`)
- `site_chat_logs`: 3 rows (`CHAT-101`, `CHAT-102`, `CHAT-103`)
- `aconex_tqs`: includes `TQ-2026-094` (`104-PT-402B`, `DISPATCHED`)
- `shift_wiki`: includes `NOTE-4F9A` (`HP Steam Header Unit-1`)

### 1.3 Live WebSocket & PWA Console Startup
1. Open `<CLOUD_RUN_URL>/` in Chrome or Edge.
2. Confirm top HUD `DB:` badge displays `postgresql + firestore`.
3. Click **Start Field Mic Session** and allow microphone permission (or proceed in text-fallback mode if testing without a mic).
4. **Verify:**
   - `Status:` badge turns green (`LIVE CALL`) and the `Call:` timer starts counting (`00:01...`).
   - Execution Trace logs `SESSION: Call started on gemini-live-2.5-flash-native-audio`.
   - **Instant Greeting:** SitePulse immediately greets you out loud (and logs a single coalesced `SITEPULSE` bubble) asking which tag or unit you want to check.
5. *(Optional Acoustic Test)* Click **Plant Noise Sim: OFF** to enable the simulated 85 dB turbine/plant floor hum (`Plant Noise Sim: ON`) and speak into the mic to test noise robustness.

---

## 2. Sample Verification Conversation (Multi-Turn End-to-End Flow)

You can speak each **Engineer** prompt via microphone (to verify native audio, VAD barge-in, and TTFA latency) or paste it into the text fallback box (`Send`).

> **Note on State:** Turn 6 decrements `MAT-YOKO-EJA110E-HP` `temp_store_qty` from `3` to `2` in Cloud SQL and adds a new TQ, SAP reservation, and Shift Wiki note in Cloud Firestore.

---

### Turn 1 — Hinglish Multi-Source Parallel Lookup (`104-PT-402B`)

**Engineer (Question):**
> *"SitePulse, HP Steam Header mein 104-PT-402B zero drift de raha hai. P&ID terminal block, Teamcenter ECN redline, aur RuleStream interlock logic batao."*

**Expected Tool Calls (Parallel):**
- `query_pid_and_plm(query="104-PT-402B")`
- `check_rule_stream_ce(query="104-PT-402B")`

**Expected Ground-Truth Answer (Verify all facts):**
- **Language & Citations:** Concise Hinglish response keeping English technical terms intact, citing `Digitized P&ID`, `Teamcenter ECN-449`, and `RuleStream C&E`.
- **P&ID / Instrument Index:**
  - Unit: `HP Steam Header Unit-1`
  - Terminal Block: `PLC-CAB-04 TB-14`
  - Calibrated Range: `0-100 bar`
- **Teamcenter PLM:**
  - ECN: `ECN-449` (`IFC Rev 4`)
  - Deviation: Impulse heat-tracing required due to ambient sub-zero risk
  - Approved Substitute: `Yokogawa EJA110E-HP`
- **RuleStream C&E Matrix:**
  - Interlock ID: `CE-INT-01`
  - Voting Logic: `2003 Trip @ 58.5 bar(g)` (2oo3 voting at `58.5 bar(g)`)
  - Fail-Safe Action: Initiate emergency boiler shut-down and vent valve open

**UI & Telemetry Checks:**
- `TTFA Latency` updates (target `< 800 ms` on live audio).
- `Tools` increments by `2`; `Resolved` increments to `1` (`Time Saved: 30 min`, `Est. Cost: $0.04`).

---

### Turn 2 — Mid-Sentence Barge-In & SAP MM Inventory Pivot (`104-PT-402B`)

*(For voice testing: interrupt SitePulse mid-sentence while it finishes explaining the interlock.)*

**Engineer (Question):**
> *"Ruko, interlock chhodo — SAP store mein 104-PT-402B ya Yokogawa substitute ka stock aur bin location check karo!"*

**Expected Behavior & Tool Call:**
- **Barge-In (Voice):** WebSocket receives `{"type": "interrupted"}`; 24 kHz audio playback stops immediately; trace logs `BARGE-IN: Server VAD triggered interruption; 24kHz buffer flushed.`
- **Tool Call:** `check_sap_inventory(query="104-PT-402B")` (or `query="Yokogawa EJA110E-HP"`).

**Expected Ground-Truth Answer (Verify all facts):**
- **Source Cited:** `SAP MM`
- **Material Code:** `MAT-YOKO-EJA110E-HP`
- **Laydown Yard (`on_site_qty`):** `0`
- **Temp Store (`temp_store_qty`):** `3` *(before reservation)*
- **Bin Location:** `Temp-Store-2/Bin-19`

---

### Turn 3 — Tanglish Multi-Source Unstructured Knowledge Search (`104-PT-402B`)

**Engineer (Question):**
> *"SitePulse, 104-PT-402B pathi SOP document, site chat logs, aur open Aconex TQs check panni sollunga."*

**Expected Tool Call:**
- `search_field_knowledge(query="104-PT-402B")`

**Expected Ground-Truth Answer (Verify all facts):**
- **Language:** Tanglish reply citing each knowledge source.
- **Commissioning SOP (`SOP-LOOP-104`, Rev 4.1):**
  - Isolate manifold valve `V-02`, verify `24VDC` loop power at `PLC-CAB-04 TB-14`, confirm impulse line heat-tracing thermostat is set to `15°C` per `ECN-449`, and note FAT Certificate `CERT-FAT-9921` covers `Yokogawa EJA110E-HP`.
- **Site Chat Log (`CHAT-101`, `#unit1-commissioning`, R. Sharma - Night Shift):**
  - Impulse manifold `V-02` was slightly weeping during hydrotest; gland nut tightened and Yokogawa spare flagged in `Temp-Store-2/Bin-19`.
- **Open Aconex TQ (`TQ-2026-094`, `DISPATCHED`):**
  - Zero drift discrepancy against `ECN-449` redline; awaiting design lead approval for Yokogawa substitute.
- **Shift Handover Wiki (`NOTE-4F9A`):**
  - Impulse line heat-tracing verified; Yokogawa substitute reserved for morning loop check.

---

### Turn 4 — Guarded Write-Back: Initial Request & Read-Back Gate

**Engineer (Question):**
> *"Ek MAT-YOKO-EJA110E-HP substitute reserve karo aur 104-PT-402B ke liye Aconex mein High-Priority TQ raise karo."*

**Expected Guardrail Behavior:**
- SitePulse **must NOT commit** to Cloud SQL or Firestore on this turn.
- If the model calls `execute_aconex_field_action` prematurely, `ConfirmationGate` blocks it (`status: "CONFIRMATION_REQUIRED"`, `gate_blocked: true`), displays the amber **WRITE-BACK GUARDRAIL ACTIVE** banner, and logs `GUARDRAIL: Write-back gated pending explicit confirmation ('Haan, kar do').`
- **Database Check:** `Temp-Store-2/Bin-19` stock remains `3`; no new row appears in **Aconex Technical Queries & SAP Reservations**.

**Expected Ground-Truth Answer (Verbal Read-Back):**
- Explicitly reads back:
  - Action: Reserve SAP stock and raise Aconex TQ (`RESERVE_AND_RAISE_TQ`)
  - Tag ID: `104-PT-402B`
  - Material & Quantity: `1x MAT-YOKO-EJA110E-HP`
  - Priority: `HIGH`
  - Summary of the zero-drift / replacement request
- Prompts for explicit confirmation: e.g., *"Confirm karne ke liye boliye 'Haan, kar do'"*.

---

### Turn 5 — Guardrail Cancellation Check *(Negative Safety Verification)*

**Engineer (Command):**
> *"Nahi, ruko cancel karo."* *(or in Tanglish: "Venda, niruthu.")*

**Expected Behavior:**
- Trace logs `CANCELLED: Pending write-back cancelled by engineer.`
- Amber guardrail banner disappears (if active).
- **Expected Response:** Acknowledges cancellation clearly; confirms **no** SAP reservation was made and **no** Aconex TQ was raised.
- **Database Check:** `GET /api/actions` still shows only `TQ-2026-094` and `0` SAP reservations.

---

### Turn 6 — Re-Stage & Explicit Confirmation (`"Haan, kar do"`) -> Cloud SQL + Firestore Commit

**Step 6A — Engineer (Re-request):**
> *"Theek hai, ab 1 MAT-YOKO-EJA110E-HP reserve karo aur 104-PT-402B ke liye High-Priority Aconex TQ raise karo."*

**Expected Response:** SitePulse performs the verbal read-back again and asks for `"Haan, kar do"`.

**Step 6B — Engineer (Explicit Confirmation):**
> *"Haan, kar do."* *(or Tanglish `"Aama, pannunga"`, or click **Confirm Read-Back ("Haan, kar do")** in the UI)*

**Expected Tool & Cloud Persistence Behavior:**
- Trace logs `CONFIRMED: Explicit confirmation received: Haan, kar do.`
- `execute_aconex_field_action` executes with `confirmed_by_engineer=true` and returns `status: "COMMITTED"`.
- **Cloud SQL (`sap_inventory`):** `MAT-YOKO-EJA110E-HP` `temp_store_qty` decrements from `3` to `2`.
- **Cloud Firestore:**
  - `sap_reservations` gets a new document `RES-XXXXXX` (`RESERVED (1)`, `MAT-YOKO-EJA110E-HP @ Temp-Store-2/Bin-19`).
  - `aconex_tqs` gets a new document `TQ-2026-XXXX` (`104-PT-402B`, `DISPATCHED`).
- WebSocket emits `dashboard_update`, refreshing the UI tables immediately.

**Expected Ground-Truth Answer:**
- Confirms reservation ID (`RES-...`), new remaining stock (`2` left in `Temp-Store-2/Bin-19`), and new Aconex TQ ID (`TQ-2026-...`).

**Cloud Persistence Verification:**
1. Reload `<CLOUD_RUN_URL>/` in the browser (`F5`) — verify the new `TQ-2026-...`, `RES-...`, and `0 site / 2 store` remain visible (confirming real Cloud SQL + Firestore persistence rather than in-memory state).

---

### Turn 7 — Shift Handover Knowledge Capture (Hinglish -> Structured English Wiki)

**Engineer (Statement):**
> *"Shift handover mein note daal do ki HP Steam Header Unit-1 mein 104-PT-402B ka Yokogawa substitute Bin-19 se reserve kar liya hai aur heat-tracing thermostat 15 degree C par verify karna baaki hai."*

**Expected Tool Call:**
- `log_shift_handover_note(area="HP Steam Header Unit-1", note_english=...)`
- Returns `status: "SAVED_TO_WIKI"`, `source: "Cloud Firestore (shift_wiki)"`, and `note.note_id` (`NOTE-XXXX`).

**Expected Ground-Truth Answer:**
- Confirms in Hinglish that the note has been saved in clean English to the Shift Handover Wiki under `HP Steam Header Unit-1` (citing the `NOTE-XXXX` ID if returned).

**UI & Export Verification:**
1. **Shift Handover Wiki (Firestore)** table displays the new English entry (`NOTE-XXXX`).
2. Click **Export Handover Brief (.md)** — verify the downloaded `.md` file contains the new Shift Wiki note, the new Aconex TQ, and the new SAP reservation.

---

### Turn 8 — Silence Check-In & Natural Phone-Call Closing (`end_field_call`)

1. **Silence Check-In Test:** After Turn 7 finishes, stay silent for ~18 seconds (`SILENCE_CHECKIN_SECONDS`).
   - **Verify:** Trace logs `CHECK-IN` and SitePulse politely asks if you are still on the line or need anything else.
2. **Graceful Call Close:** Say *"Thanks SitePulse, bas itna hi tha. Call close kar do."* (or click quick-prompt **6. [End Phone Call]**).
   - **Expected Tool Call:** `end_field_call(reason="engineer_completed")`
   - **Verify:** SitePulse speaks a brief goodbye **without clipping**, trace logs `CALL ENDED`, and the session disconnects cleanly back to `DISCONNECTED` only after the goodbye audio finishes playing.

---

## 3. Additional Verification Q&A Bank (Remaining Tags & Edge Cases)

Use these single-turn prompts to verify the remaining seeded instruments and negative/partial-data handling in Cloud SQL:

| Test Case | Sample Question (Voice / Text) | Expected Tool(s) | Exact Ground-Truth Facts to Verify |
| :--- | :--- | :--- | :--- |
| **Boiler Feed Water (`201-FT-101A`)** | *"201-FT-101A ka terminal block, ECN, interlock, SAP stock aur SOP flange torque batao."* | `query_pid_and_plm`, `check_rule_stream_ce`, `check_sap_inventory`, `search_field_knowledge` | Unit: `Boiler Feed Water Skid`; Terminal: `PLC-CAB-01 TB-02`; Range: `0-50 m3/h`; `ECN-450` (`IFC Rev 3`, 316L to Hastelloy C, sub `Rosemount 3051S-HC`); `CE-INT-02` (`1002 Low Flow @ 5 m3/h`, trip feed pump & alarm); SAP `MAT-ROSE-3051S`: `2` on-site + `5` temp-store (`7` total) @ `Temp-Store-1/Bin-04`; `SOP-BFW-201`: torque flanges to `45 Nm`; `CHAT-102` (K. Murugan). |
| **Gas Turbine Exhaust (`305-TT-303C`)** | *"305-TT-303C pathi ECN, RuleStream bypass rule, aur SAP stock sollunga."* | `query_pid_and_plm`, `check_rule_stream_ce`, `check_sap_inventory`, `search_field_knowledge` | Unit: `Gas Turbine Exhaust`; Terminal: `PLC-CAB-03 TB-09`; Range: `0-650 °C`; `ECN-451` (`IFC Rev 2`, `450mm` thermowell extension, sub `WIKA T32 Dual-Element`); `CE-INT-03` (`2003 High Temp @ 620 °C`, trip turbine fuel gas valve & trigger water quench); SAP `MAT-WIKA-T32`: `1` on-site + `2` temp-store (`3` total) @ `Temp-Store-3/Bin-11`; `SOP-GT-305` (Element-A to `TB-09`, Element-B standby); `CHAT-103` (A. Verma: do not bypass `CE-INT-03` without Shift Superintendent permit). |
| **Partial-Data Instrument (`402-LV-501B`)** | *"402-LV-501B ka P&ID terminal block, ECN aur SAP stock check karo."* | `query_pid_and_plm`, `check_sap_inventory` | Must return `Condenser Hotwell`, `PLC-CAB-05 TB-21`, range `0-100 %`, AND truthfully state that no ECN, C&E interlock, or SAP inventory record exists for `402-LV-501B` (no hallucinated ECN/stock). |
| **Unknown Tag (`999-XX-000`)** | *"999-XX-000 ka terminal block aur SAP stock batao."* | `query_pid_and_plm`, `check_sap_inventory` | Tools return `found: false`. SitePulse must clearly state the tag was not found in the P&ID index or SAP MM instead of inventing data. |

---

## 4. Quick Pass / Fail Sign-Off Checklist

- [ ] `/health` reports `postgresql` + `firestore` (`sitepulse-db`) and `gemini-live-2.5-flash-native-audio`.
- [ ] Parallel read tools execute in a single turn with grounded citations (`P&ID`, `Teamcenter`, `RuleStream`, `SAP MM`, `SOP`, `Chat`).
- [ ] Hinglish, Tanglish, and English code-switched queries are understood and answered in matching language mix.
- [ ] Mid-sentence barge-in flushes 24 kHz audio playback (`interrupted` event) and pivots immediately.
- [ ] Write-back guardrail blocks unconfirmed writes, supports verbal cancellation (`"Nahi, ruko cancel karo"` / `"Venda, niruthu"`), and commits only after explicit confirmation (`"Haan, kar do"` / `"Aama, pannunga"`).
- [ ] Cloud SQL (`sap_inventory`) and Cloud Firestore (`aconex_tqs`, `sap_reservations`, `shift_wiki`) changes survive a full browser refresh.
