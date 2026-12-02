CREATE TABLE moderation_settings (
    guild_id bigint PRIMARY KEY REFERENCES guilds (guild_id),
    enabled boolean NOT NULL DEFAULT false,
    message_limit int NOT NULL DEFAULT 0 CHECK (message_limit BETWEEN 0 AND 100),
    message_window_seconds int NOT NULL DEFAULT 10 CHECK (message_window_seconds BETWEEN 1 AND 300),
    channel_limit int NOT NULL DEFAULT 0 CHECK (channel_limit BETWEEN 0 AND 100),
    channel_window_seconds int NOT NULL DEFAULT 5 CHECK (channel_window_seconds BETWEEN 1 AND 300),
    link_mode text NOT NULL DEFAULT 'off' CHECK (link_mode IN ('off', 'allowlist', 'blocklist')),
    link_domains text[] NOT NULL DEFAULT '{}',
    link_patterns text[] NOT NULL DEFAULT '{}',
    timeout_seconds int NOT NULL DEFAULT 60 CHECK (timeout_seconds BETWEEN 1 AND 2419200)
);
