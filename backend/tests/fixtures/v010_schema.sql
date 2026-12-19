-- Sanitized schema-accurate v0.1.0 SQLite baseline fixture (no user data)
CREATE TABLE datasets (
    id VARCHAR(36) NOT NULL,
    filename VARCHAR(255) NOT NULL,
    row_count INTEGER NOT NULL,
    column_count INTEGER NOT NULL,
    uploaded_at VARCHAR(40) NOT NULL,
    PRIMARY KEY (id)
);

CREATE TABLE conversations (
    id VARCHAR(36) NOT NULL,
    dataset_id VARCHAR(36) NOT NULL,
    title VARCHAR(120) NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    PRIMARY KEY (id)
);

CREATE TABLE conversation_messages (
    id INTEGER NOT NULL,
    conversation_id VARCHAR(36) NOT NULL,
    role VARCHAR(20) NOT NULL,
    content TEXT NOT NULL,
    model VARCHAR(120),
    plan_json TEXT,
    analysis_json TEXT,
    created_at VARCHAR(40) NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(conversation_id) REFERENCES conversations (id)
);

CREATE TABLE saved_analyses (
    id VARCHAR(36) NOT NULL,
    dataset_id VARCHAR(36) NOT NULL,
    name VARCHAR(120) NOT NULL,
    plan_json TEXT NOT NULL,
    created_at VARCHAR(40) NOT NULL,
    updated_at VARCHAR(40) NOT NULL,
    PRIMARY KEY (id)
);

CREATE INDEX ix_conversation_messages_conversation_id ON conversation_messages (conversation_id);
CREATE INDEX ix_conversations_dataset_id ON conversations (dataset_id);
CREATE INDEX ix_saved_analyses_dataset_id ON saved_analyses (dataset_id);
