-- SitePulse Voice Copilot - Idempotent Seed Data
-- Seeded from data.py synthetic commissioning dataset + multi-source SOP docs and field chat logs

INSERT INTO instruments (tag_id, system_unit, terminal_block, calibrated_range, updated_at)
VALUES
    ('104-PT-402B', 'HP Steam Header Unit-1', 'PLC-CAB-04 TB-14', '0-100 bar', '2026-06-01 08:30:00+00'),
    ('201-FT-101A', 'Boiler Feed Water Skid', 'PLC-CAB-01 TB-02', '0-50 m3/h', '2026-06-01 09:15:00+00'),
    ('305-TT-303C', 'Gas Turbine Exhaust', 'PLC-CAB-03 TB-09', '0-650 °C', '2026-06-01 10:00:00+00'),
    ('402-LV-501B', 'Condenser Hotwell', 'PLC-CAB-05 TB-21', '0-100 %', '2026-06-01 11:45:00+00')
ON CONFLICT (tag_id) DO NOTHING;

INSERT INTO teamcenter_ecns (ecn_id, tag_id, revision_label, deviation_details, approved_substitute)
VALUES
    ('ECN-449', '104-PT-402B', 'IFC Rev 4', 'Impulse heat-tracing required due to ambient sub-zero risk', 'Yokogawa EJA110E-HP'),
    ('ECN-450', '201-FT-101A', 'IFC Rev 3', 'Upgraded wetted materials from 316L to Hastelloy C', 'Rosemount 3051S-HC'),
    ('ECN-451', '305-TT-303C', 'IFC Rev 2', 'Thermowell length extension to 450mm', 'WIKA T32 Dual-Element')
ON CONFLICT (ecn_id) DO NOTHING;

INSERT INTO rulestream_ce_matrices (interlock_id, tag_id, voting_logic, fail_safe_action)
VALUES
    ('CE-INT-01', '104-PT-402B', '2003 Trip @ 58.5 bar(g)', 'Initiate emergency boiler shut-down and vent valve open'),
    ('CE-INT-02', '201-FT-101A', '1002 Low Flow @ 5 m3/h', 'Trip feed pump and sound low-flow alarm'),
    ('CE-INT-03', '305-TT-303C', '2003 High Temp @ 620 °C', 'Trip turbine fuel gas valve and trigger water quench')
ON CONFLICT (interlock_id) DO NOTHING;

INSERT INTO sap_inventory (material_code, tag_id, on_site_qty, temp_store_qty, bin_location)
VALUES
    ('MAT-YOKO-EJA110E-HP', '104-PT-402B', 0, 3, 'Temp-Store-2/Bin-19'),
    ('MAT-ROSE-3051S', '201-FT-101A', 2, 5, 'Temp-Store-1/Bin-04'),
    ('MAT-WIKA-T32', '305-TT-303C', 1, 2, 'Temp-Store-3/Bin-11')
ON CONFLICT (material_code) DO NOTHING;

INSERT INTO sop_documents (doc_id, tag_id, title, doc_type, revision, content)
VALUES
    ('SOP-LOOP-104', '104-PT-402B', 'HP Steam Loop Check & Zero-Drift Calibration SOP', 'Commissioning SOP', 'Rev 4.1', 'Before zeroing 104-PT-402B, isolate manifold valve V-02, verify 24VDC loop power at PLC-CAB-04 TB-14, and confirm impulse line heat-tracing thermostat is set to 15°C per ECN-449. FAT Certificate CERT-FAT-9921 covers Yokogawa EJA110E-HP substitute.'),
    ('SOP-BFW-201', '201-FT-101A', 'Boiler Feed Water Flow Transmitter Flushing Procedure', 'Vendor Manual', 'Rev 3.0', 'Ensure Hastelloy C wetted impulse flanges are torqued to 45 Nm. Verify 1002 low-flow trip latch @ 5 m3/h in DCS logic before pump bump test.'),
    ('SOP-GT-305', '305-TT-303C', 'Gas Turbine Exhaust Thermocouple Insertion & Quench Test', 'QA/QC Procedure', 'Rev 2.2', 'Verify 450mm thermowell clearance per ECN-451. Dual-element WIKA T32 Element-A feeds PLC-CAB-03 TB-09; Element-B acts as hot standby.')
ON CONFLICT (doc_id) DO NOTHING;

INSERT INTO site_chat_logs (chat_id, tag_id, channel, author, message_text, logged_at)
VALUES
    ('CHAT-101', '104-PT-402B', '#unit1-commissioning', 'R. Sharma (Night Shift)', '104-PT-402B impulse manifold V-02 slightly weeping during hydrotest; tightened gland nut and flagged Yokogawa spare in Temp-Store-2/Bin-19.', '2026-06-02 06:40:00+00'),
    ('CHAT-102', '201-FT-101A', '#bfw-skid-loopcheck', 'K. Murugan (I&C Lead)', '201-FT-101A zeroed and verified at PLC-CAB-01 TB-02; 2 units available at Temp-Store-1/Bin-04 if gasket kit needed.', '2026-06-02 07:10:00+00'),
    ('CHAT-103', '305-TT-303C', '#gt-exhaust-qa', 'A. Verma (Safety Eng)', 'Do not bypass CE-INT-03 during turbine roll; requires Shift Superintendent permit per RuleStream matrix.', '2026-06-02 07:55:00+00')
ON CONFLICT (chat_id) DO NOTHING;
