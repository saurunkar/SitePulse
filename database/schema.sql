-- SitePulse Voice Copilot - PostgreSQL Schema DDL
-- Matches synthetic enterprise commissioning schema (instruments, Teamcenter ECNs, RuleStream C&E, SAP MM, SOP docs, site chats)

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

CREATE TABLE IF NOT EXISTS sop_documents (
    doc_id VARCHAR(64) PRIMARY KEY,
    tag_id VARCHAR(64) REFERENCES instruments(tag_id) ON DELETE SET NULL,
    title VARCHAR(200) NOT NULL,
    doc_type VARCHAR(64) NOT NULL,
    revision VARCHAR(32) NOT NULL,
    content TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS site_chat_logs (
    chat_id VARCHAR(64) PRIMARY KEY,
    tag_id VARCHAR(64) REFERENCES instruments(tag_id) ON DELETE SET NULL,
    channel VARCHAR(64) NOT NULL,
    author VARCHAR(64) NOT NULL,
    message_text TEXT NOT NULL,
    logged_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_teamcenter_ecns_tag_id ON teamcenter_ecns(tag_id);
CREATE INDEX IF NOT EXISTS idx_rulestream_ce_tag_id ON rulestream_ce_matrices(tag_id);
CREATE INDEX IF NOT EXISTS idx_sap_inventory_tag_id ON sap_inventory(tag_id);
CREATE INDEX IF NOT EXISTS idx_sop_documents_tag_id ON sop_documents(tag_id);
CREATE INDEX IF NOT EXISTS idx_site_chat_logs_tag_id ON site_chat_logs(tag_id);
