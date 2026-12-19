-- Generated from alembic/versions/0003_citybrain_agents.py (offline SQL). Review before execution.
-- Verified on disposable PostgreSQL 16 by tests/test_migrations.py::test_delivery_revision_upgrades_to_citybrain_head.
BEGIN;

-- Running upgrade 0002_delivery_foundation -> 0003_citybrain_agents

CREATE TABLE agent_runs (
    id VARCHAR(40) NOT NULL,
    actor_id VARCHAR(50) NOT NULL,
    kind VARCHAR(20) NOT NULL,
    intent VARCHAR(40) NOT NULL,
    status VARCHAR(20) NOT NULL,
    source VARCHAR(10) NOT NULL,
    reason_code VARCHAR(60),
    district VARCHAR(100),
    parent_run_id VARCHAR(40),
    idempotency_key VARCHAR(100),
    request_hash VARCHAR(64) NOT NULL,
    request JSON NOT NULL,
    result JSON,
    trace JSON NOT NULL,
    usage JSON,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    completed_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_run_actor_key UNIQUE (actor_id, idempotency_key)
);

CREATE INDEX idx_agent_run_created ON agent_runs (created_at);

CREATE TABLE agent_tasks (
    id VARCHAR(40) NOT NULL,
    run_id VARCHAR(40) NOT NULL,
    parent_task_id VARCHAR(40),
    role VARCHAR(20) NOT NULL,
    status VARCHAR(20) NOT NULL,
    context_version INTEGER NOT NULL,
    provenance VARCHAR(10) NOT NULL,
    failure_code VARCHAR(60),
    result JSON,
    budget_used JSON,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    completed_at TIMESTAMP WITHOUT TIME ZONE,
    PRIMARY KEY (id),
    FOREIGN KEY(run_id) REFERENCES agent_runs (id)
);

CREATE INDEX idx_agent_task_run ON agent_tasks (run_id);

CREATE TABLE agent_messages (
    id VARCHAR(40) NOT NULL,
    run_id VARCHAR(40) NOT NULL,
    task_id VARCHAR(40) NOT NULL,
    sender VARCHAR(20) NOT NULL,
    recipient VARCHAR(20) NOT NULL,
    message_type VARCHAR(20) NOT NULL,
    context_version INTEGER NOT NULL,
    snapshot_fingerprint VARCHAR(64),
    evidence_refs JSON NOT NULL,
    body JSON NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(run_id) REFERENCES agent_runs (id)
);

CREATE INDEX idx_agent_message_run ON agent_messages (run_id);

CREATE TABLE agent_plans (
    id VARCHAR(40) NOT NULL,
    run_id VARCHAR(40) NOT NULL,
    lineage_id VARCHAR(40) NOT NULL,
    revision INTEGER NOT NULL,
    parent_plan_id VARCHAR(40),
    district VARCHAR(100) NOT NULL,
    service_date VARCHAR(10) NOT NULL,
    is_simulation BOOLEAN NOT NULL,
    status VARCHAR(20) NOT NULL,
    snapshot_fingerprint VARCHAR(64) NOT NULL,
    snapshot JSON NOT NULL,
    body JSON NOT NULL,
    artifact_hashes JSON NOT NULL,
    selected_policy VARCHAR(30),
    expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    decided_by VARCHAR(50),
    decided_at TIMESTAMP WITHOUT TIME ZONE,
    decision_key VARCHAR(100),
    decision_comment VARCHAR(500),
    version INTEGER NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_agent_plan_revision UNIQUE (lineage_id, revision),
    FOREIGN KEY(run_id) REFERENCES agent_runs (id)
);

CREATE INDEX idx_agent_plan_district ON agent_plans (district, status);

CREATE TABLE agent_events (
    id VARCHAR(40) NOT NULL,
    event_key VARCHAR(200) NOT NULL,
    source VARCHAR(40) NOT NULL,
    event_type VARCHAR(40) NOT NULL,
    entity_id VARCHAR(50) NOT NULL,
    department_id VARCHAR(100),
    district VARCHAR(100),
    status VARCHAR(20) NOT NULL,
    synthetic BOOLEAN NOT NULL,
    evidence JSON NOT NULL,
    advisory JSON,
    run_id VARCHAR(40),
    attempts INTEGER NOT NULL,
    detected_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (event_key)
);

CREATE TABLE assistant_conversations (
    id VARCHAR(40) NOT NULL,
    owner_id VARCHAR(50) NOT NULL,
    draft_version INTEGER NOT NULL,
    state JSON NOT NULL,
    submitted_report_id VARCHAR(50),
    expires_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(owner_id) REFERENCES profiles (id)
);

CREATE INDEX idx_assistant_conversation_owner ON assistant_conversations (owner_id);

ALTER TABLE agent_runs ENABLE ROW LEVEL SECURITY;

ALTER TABLE agent_tasks ENABLE ROW LEVEL SECURITY;

ALTER TABLE agent_messages ENABLE ROW LEVEL SECURITY;

ALTER TABLE agent_plans ENABLE ROW LEVEL SECURITY;

ALTER TABLE agent_events ENABLE ROW LEVEL SECURITY;

ALTER TABLE assistant_conversations ENABLE ROW LEVEL SECURITY;

UPDATE alembic_version SET version_num='0003_citybrain_agents' WHERE alembic_version.version_num = '0002_delivery_foundation';

COMMIT;

