ALTER TABLE activity_log_settings ADD COLUMN enabled boolean NOT NULL DEFAULT false;

UPDATE activity_log_settings SET enabled = true
WHERE channel_id IS NOT NULL AND cardinality(features) > 0;

CREATE TABLE scheduled_messages_settings (
    guild_id bigint PRIMARY KEY REFERENCES guilds (guild_id),
    enabled boolean NOT NULL DEFAULT false,
    enabled_since timestamptz
);

INSERT INTO scheduled_messages_settings (guild_id, enabled)
SELECT DISTINCT guild_id, true FROM scheduled_messages;
