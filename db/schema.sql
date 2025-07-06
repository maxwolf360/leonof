CREATE TABLE IF NOT EXISTS guilds (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    install_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id INTEGER PRIMARY KEY,
    welcome_enabled INTEGER,
    welcome_channel_id INTEGER,
    welcome_prune INTEGER,
    FOREIGN KEY(guild_id) REFERENCES guilds(id)
);

CREATE TABLE IF NOT EXISTS guild_members (
    global_name TEXT NOT NULL,
    id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL,
    FOREIGN KEY(guild_id) REFERENCES guilds(id),
    PRIMARY KEY(id, guild_id)
);

CREATE TABLE IF NOT EXISTS welcome_messages (
    id INTEGER PRIMARY KEY,
    member_id INTEGER,
    guild_id INTEGER,
    channel_id INTEGER,
    FOREIGN KEY(member_id) REFERENCES guild_members(id),
    FOREIGN KEY(guild_id) REFERENCES guilds(id)
);
