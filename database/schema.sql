-- SitePulse Voice Copilot - PostgreSQL Schema DDL
-- Matches synthetic enterprise commissioning schema (instruments, Teamcenter ECNs, RuleStream C&E, SAP MM)

CREATE TABLE IF NOT EXISTS instruments (
    tag_id VARCHAR(64) PRIMARY KEY,
    system_unit VARCHAR(128) NOT NULL,
    terminal_block VARCHAR(64),
    calibrated_range VARCHAR(64),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS teamcenter_ecns (
    ecn_id VARCHAR(64) PRIMARY KEY,
    tag_id VARCHAR(64) REFERENCES instruments(tag_id) ON DELETE CASCADE,
    revision_label VARCHAR(32) NOT NULL,
    deviation_details TEXT,
    approved_substitute VARCHAR(128)
);

CREATE TABLE IF NOT EXISTS rulestream_ce_matrices (
    interlock_id VARCHAR(64) PRIMARY KEY,
    tag_id VARCHAR(64) REFERENCES instruments(tag_id) ON DELETE CASCADE,
    voting_logic VARCHAR(128) NOT NULL,
    fail_safe_action TEXT
);

CREATE TABLE IF NOT EXISTS sap_inventory (
    material_code VARCHAR(64) PRIMARY KEY,
    tag_id VARCHAR(64) REFERENCES instruments(tag_id) ON DELETE CASCADE,
    on_site_qty INT NOT NULL DEFAULT 0,
    temp_store_qty INT NOT NULL DEFAULT 0,
    bin_location VARCHAR(64) NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_teamcenter_ecns_tag_id ON teamcenter_ecns(tag_id);
CREATE INDEX IF NOT EXISTS idx_rulestream_ce_tag_id ON rulestream_ce_matrices(tag_id);
CREATE INDEX IF NOT EXISTS idx_sap_inventory_tag_id ON sap_inventory(tag_id);
