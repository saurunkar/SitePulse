# Product Requirements Document (PRD): SitePulse AI

## 1. Executive Summary
**SitePulse AI** is a real-time, voice-to-voice AI Knowledge & Decision Copilot built on Google Cloud (Vertex AI Gemini Live API) designed specifically for **Process & Instrumentation (P&I) Commissioning Engineers** working at remote power plants, oil fields, and EPC construction sites.

During the critical pre-commissioning and commissioning phases, field engineers wear heavy Personal Protective Equipment (PPE) in high-noise environments and operate hands-busy at marshalling cabinets, wellheads, and turbine halls. Currently, resolving a single loop mismatch or material shortage requires stopping work, walking back to a site trailer, searching across disconnected English-language systems (P&IDs, Teamcenter PLM, RuleStream C&E matrices, SAP MM), and manually raising Technical Queries (TQs) in Aconex.

SitePulse enables engineers to speak naturally in **vernacular and code-switched languages (Hinglish, Tanglish, Hindi, Indian English)**, get sub-second grounded answers synthesized across multiple enterprise sources, interrupt the AI mid-sentence, and execute confirmed backend actions hands-free.

---

## 2. Target Persona & Operational Environment
* **Primary User:** Process & Instrumentation (P&I) Commissioning Engineers, Loop Check Leads, and Field QA/QC Engineers (EPC Project Builders).
* **Physical Environment:** Remote thermal/solar power plants, offshore/onshore oil & gas wellheads, compressor stations, and substation control rooms.
* **Environmental Constraints:**
  * Ambient mechanical/turbine noise (75–95 dB).
  * Hands-busy / PPE constraints (insulated gloves, hard hats, ear protection—cannot type on laptops or phones).
  * Intermittent field connectivity requiring lightweight bidirectional WebSocket audio streaming.
  * Linguistic reality: Engineers think and communicate rapidly in Hinglish/Tanglish mixed with English instrumentation tags (`104-PT-402B`, `TB-14`, `2oo3`, `FAT`).

---

## 3. Core Problems Solved (Operational Friction)
1. **Outdated P&IDs & Redline Confusion:** Field teams hold older drawing revisions and need instant verification of Issued-For-Construction (IFC) loop diagrams, marshalling cabinet terminal blocks, and Engineering Change Notices (ECNs).
2. **Missing Calibration & FAT/SIL Certificates:** QA sign-offs stall when Factory Acceptance Test (FAT) reports or SIL verification certificates are buried in PLM/SharePoint repositories.
3. **Cause & Effect (C&E) Interlock Mismatches:** During live loop testing, engineers need immediate verification of trip setpoints, voting logic (`2oo3`), and RuleStream safety constraints.
4. **Site Material & Laydown Yard Shortages:** Damaged or missing transmitters/valves trigger frantic calls to procurement to check SAP warehouse stock, laydown yard bins, incoming shipments (GRNs), or approved engineering substitutes.
5. **Delayed Field Reporting (TQs & Punch-Lists):** Raising formal Technical Queries (TQs) or Punch-List items in Aconex/Procore is postponed until the end of 12-hour shifts, causing lost context and commissioning delays.

---

## 4. Functional Requirements

### FR-1: Native Real-Time Voice & Interruption (Barge-In)
* **FR-1.1:** System must use native audio-to-audio streaming (Gemini Live API) with Time-To-First-Audio (TTFA) latency **< 800 ms**.
* **FR-1.2:** System must support full-duplex conversation, allowing the engineer to interrupt the agent mid-sentence ("barge-in") and immediately pivot to a new question.

### FR-2: Vernacular & Cross-Lingual Engineering Synthesis
* **FR-2.1:** System must accurately comprehend Hinglish, Tanglish, Hindi, and regional Indian accents mixed with ISA instrumentation tags and acronyms.
* **FR-2.2:** System must retrieve data from English-only technical schemas and respond naturally in the engineer's preferred spoken language mix.

### FR-3: Multi-Source Enterprise Orchestration (6 Sub-Agents)
1. **Digitized P&ID & Instrument Index Agent:** Retrieves loop diagrams, marshalling cabinet terminal blocks, DCS I/O addresses, and calibrated ranges.
2. **Siemens Teamcenter PLM Agent:** Checks latest datasheet revisions, ECN field redlines, FAT/SIL certificates, and client-approved substitutes.
3. **RuleStream Engineering Rules & C&E Agent:** Validates trip setpoints, safety interlock voting logic (`2oo3`), and bypass constraints.
4. **SAP MM Site Material Tracker Agent:** Checks site warehouse stock, laydown yard bin locations, in-transit GRNs, and substitute stock.
5. **Aconex Field Action Agent:** Creates Technical Queries (TQs), logs Punch-List items, and reserves warehouse materials.
6. **Shift Handover Knowledge Capture Agent (Bonus):** Translates spoken Hinglish field observations into structured English handover notes in the site wiki.

### FR-4: Trust, Verification & Human-in-the-Loop Confirmation
* **FR-4.1:** Every technical answer must verbally cite its source (e.g., *"Digitized P&ID Rev 4"* or *"Teamcenter ECN-449"*).
* **FR-4.2:** Before executing any state-changing write action (`RAISE_TQ`, `LOG_PUNCH_ITEM`, `RESERVE_MATERIAL`), the agent must perform a **spoken read-back** and wait for explicit verbal confirmation (*"Haan, kar do"* / *"Yes, confirm"*).

---

## 5. Commercial Viability & Success Metrics (Hackathon Rubric)

| Metric | Baseline (Manual Process) | Target with SitePulse AI | Business Impact |
| :--- | :--- | :--- | :--- |
| **Time to Resolve Field Query** | 25–45 mins (walk to trailer + calls) | **< 60 seconds** (hands-free at panel) | ~2.5 hours saved per engineer/shift |
| **Voice Response Latency (TTFA)** | N/A | **< 800 ms** (live telemetry badge) | Natural, frustration-free turn-taking |
| **TQ / Punch-List Logging Accuracy** | Delayed end-of-shift manual entry | **Real-time structured English** | Zero lost field context; faster sign-offs |
| **Unit Economics (Cost/Query)** | ~$18–$35 (back-office + downtime) | **~$0.03 – $0.06 per resolved session** | **> 300x ROI**; prevents $100k+/day LDs |

---

## 6. Hackathon Demo Flow (2.5 Minutes)
1. **Setup:** Ambient plant/compressor audio playing; browser displays live TTFA latency gauge, active sub-agent trace, and live Aconex/SAP action table.
2. **Turn 1 (Hinglish Multi-Source Lookup):** Engineer asks about zero drift on `104-PT-402B`, requesting terminal block details from Digitized P&ID and any redlines in Teamcenter.
3. **Turn 2 (Mid-Sentence Interruption):** While the agent explains FAT certificates and RuleStream interlocks, engineer interrupts mid-sentence: *"Ruko, interlock chhodo—store mein spare transmitter hai kya check karo!"* Agent halts audio immediately and queries SAP MM.
4. **Turn 3 (Confirmed Action Execution):** Engineer asks to reserve the Teamcenter-approved Yokogawa substitute from Bin 19 and raise a High-Priority TQ in Aconex. Agent reads back the exact parameters, receives *"Haan, kar do"*, and writes the records live to the dashboard.
5. **Turn 4 (Bonus Knowledge Capture):** Engineer dictates a quick shift handover tip in Hinglish; agent logs a clean English engineering note into the handover wiki.
