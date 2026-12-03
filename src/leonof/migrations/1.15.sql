CREATE TABLE activity_log_settings (
    guild_id bigint PRIMARY KEY REFERENCES guilds (guild_id),
    channel_id bigint,
    features text[] NOT NULL DEFAULT '{}'
);

INSERT INTO activity_log_settings (guild_id, channel_id, features)
SELECT guild_id, log_channel_id, ARRAY['moderation']
FROM moderation_settings WHERE log_channel_id IS NOT NULL;
