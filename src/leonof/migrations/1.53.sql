CREATE TABLE dashboard_help_settings (
    guild_id bigint PRIMARY KEY REFERENCES guilds (guild_id),
    body text CHECK (char_length(body) BETWEEN 1 AND 3900)
);
