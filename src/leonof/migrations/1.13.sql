ALTER TABLE moderation_settings
    ADD COLUMN message_action text NOT NULL DEFAULT 'timeout' CHECK (message_action IN ('block', 'kick', 'timeout')),
    ADD COLUMN message_timeout_minutes int NOT NULL DEFAULT 1 CHECK (message_timeout_minutes BETWEEN 1 AND 40320),
    ADD COLUMN channel_action text NOT NULL DEFAULT 'timeout' CHECK (channel_action IN ('block', 'kick', 'timeout')),
    ADD COLUMN channel_timeout_minutes int NOT NULL DEFAULT 1 CHECK (channel_timeout_minutes BETWEEN 1 AND 40320),
    ADD COLUMN reaction_limit int NOT NULL DEFAULT 0 CHECK (reaction_limit BETWEEN 0 AND 100),
    ADD COLUMN reaction_window_minutes int NOT NULL DEFAULT 1 CHECK (reaction_window_minutes BETWEEN 1 AND 60),
    ADD COLUMN reaction_action text NOT NULL DEFAULT 'block' CHECK (reaction_action IN ('block', 'kick', 'timeout')),
    ADD COLUMN reaction_timeout_minutes int NOT NULL DEFAULT 1 CHECK (reaction_timeout_minutes BETWEEN 1 AND 40320),
    ADD COLUMN content_terms text[] NOT NULL DEFAULT '{}',
    ADD COLUMN content_action text NOT NULL DEFAULT 'block' CHECK (content_action IN ('block', 'kick', 'timeout')),
    ADD COLUMN content_timeout_minutes int NOT NULL DEFAULT 1 CHECK (content_timeout_minutes BETWEEN 1 AND 40320),
    ADD COLUMN log_channel_id bigint;

UPDATE moderation_settings
SET message_timeout_minutes = (timeout_seconds + 59) / 60,
    channel_timeout_minutes = (timeout_seconds + 59) / 60;

ALTER TABLE moderation_settings DROP COLUMN timeout_seconds;

ALTER TABLE reputation_settings
    ADD COLUMN reputation_per_message_cap int NOT NULL DEFAULT 0 CHECK (reputation_per_message_cap >= 0);
