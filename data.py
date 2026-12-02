import zipfile
import json
import os

files_data = {
    "schema.sql": """CREATE TABLE instruments (
    tag_id VARCHAR(64) PRIMARY KEY,
    system_unit VARCHAR(128) NOT NULL,
    terminal_block VARCHAR(64),
    calibrated_range VARCHAR(64),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE teamcenter_ecns (
    ecn_id VARCHAR(64) PRIMARY KEY,
    tag_id VARCHAR(64) REFERENCES instruments(tag_id),
    revision_label VARCHAR(32) NOT NULL,
    deviation_details TEXT,
    approved_substitute VARCHAR(128)
);

CREATE TABLE rulestream_ce_matrices (
    interlock_id VARCHAR(64) PRIMARY KEY,
    tag_id VARCHAR(64) REFERENCES instruments(tag_id),
    voting_logic VARCHAR(128) NOT NULL,
    fail_safe_action TEXT
);

CREATE TABLE sap_inventory (
    material_code VARCHAR(64) PRIMARY KEY,
    tag_id VARCHAR(64) REFERENCES instruments(tag_id),
    on_site_qty INT NOT NULL DEFAULT 0,
    temp_store_qty INT NOT NULL DEFAULT 0,
    bin_location VARCHAR(64) NOT NULL
);
""",
    "instruments.csv": """tag_id,system_unit,terminal_block,calibrated_range,updated_at
104-PT-402B,HP Steam Header Unit-1,PLC-CAB-04 TB-14,0-100 bar,2026-06-01 08:30:00+00
201-FT-101A,Boiler Feed Water Skid,PLC-CAB-01 TB-02,0-50 m3/h,2026-06-01 09:15:00+00
305-TT-303C,Gas Turbine Exhaust,PLC-CAB-03 TB-09,0-650 °C,2026-06-01 10:00:00+00
402-LV-501B,Condenser Hotwell,PLC-CAB-05 TB-21,0-100 %,2026-06-01 11:45:00+00
""",
    "teamcenter_ecns.csv": """ecn_id,tag_id,revision_label,deviation_details,approved_substitute
ECN-449,104-PT-402B,IFC Rev 4,Impulse heat-tracing required due to ambient sub-zero risk,Yokogawa EJA110E-HP
ECN-450,201-FT-101A,IFC Rev 3,Upgraded wetted materials from 316L to Hastelloy C,Rosemount 3051S-HC
ECN-451,305-TT-303C,IFC Rev 2,Thermowell length extension to 450mm,WIKA T32 Dual-Element
""",
    "rulestream_ce_matrices.csv": """interlock_id,tag_id,voting_logic,fail_safe_action
CE-INT-01,104-PT-402B,2003 Trip @ 58.5 bar(g),Initiate emergency boiler shut-down and vent valve open
CE-INT-02,201-FT-101A,1002 Low Flow @ 5 m3/h,Trip feed pump and sound low-flow alarm
CE-INT-03,305-TT-303C,2003 High Temp @ 620 °C,Trip turbine fuel gas valve and trigger water quench
""",
    "sap_inventory.csv": """material_code,tag_id,on_site_qty,temp_store_qty,bin_location
MAT-YOKO-EJA110E-HP,104-PT-402B,0,3,Temp-Store-2/Bin-19
MAT-ROSE-3051S,201-FT-101A,2,5,Temp-Store-1/Bin-04
MAT-WIKA-T32,305-TT-303C,1,2,Temp-Store-3/Bin-11
""",
    "aconex_tqs.json": json.dumps([
        {
            "tq_id": "TQ-2026-094",
            "tag_id": "104-PT-402B",
            "status": "DISPATCHED",
            "query_text": "Loop check shows zero drift discrepancy against ECN-449 redline; requesting design lead approval for Yokogawa substitute.",
            "created_at": "2026-06-02T08:14:22Z"
        }
    ], indent=2),
    "shift_wiki.json": json.dumps([
        {
            "note_id": "NOTE-4F9A",
            "area": "HP Steam Header Unit-1",
            "note_text": "Impulse line heat-tracing verified; Yokogawa substitute reserved for morning loop check.",
            "created_at": "2026-06-02T08:15:00Z"
        }
    ], indent=2)
}

os.makedirs("database_output", exist_ok=True)
for filename, content in files_data.items():
    with open(os.path.join("database_output", filename), "w", encoding="utf-8") as f:
        f.write(content)

with zipfile.ZipFile("database.zip", "w", zipfile.ZIP_DEFLATED) as zipf:
    for filename in files_data.keys():
        zipf.write(os.path.join("database_output", filename), arcname=filename)