ALTER TABLE activity_log_settings
    ADD COLUMN ping_role_id bigint,
    ADD COLUMN ping_features text[] NOT NULL DEFAULT '{}';
