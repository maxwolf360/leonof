CREATE TABLE IF NOT EXISTS guilds (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    install_date TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS guild_members (
    global_name TEXT NOT NULL,
    id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL,
    FOREIGN KEY(guild_id) REFERENCES guilds(id),
    PRIMARY KEY(id, guild_id)
);

-- Welcome

CREATE TABLE IF NOT EXISTS welcome_settings (
    guild_id INTEGER PRIMARY KEY,
    enabled INTEGER,
    channel_id INTEGER,
    prune INTEGER,
    FOREIGN KEY(guild_id) REFERENCES guilds(id)
);

CREATE TABLE IF NOT EXISTS welcome_messages (
    id INTEGER PRIMARY KEY,
    member_id INTEGER,
    guild_id INTEGER,
    channel_id INTEGER,
    FOREIGN KEY(member_id) REFERENCES guild_members(id),
    FOREIGN KEY(guild_id) REFERENCES guilds(id)
);

-- Reputation

CREATE TABLE IF NOT EXISTS reputation_settings (
    guild_id INTEGER PRIMARY KEY,
    enabled INTEGER,
    announcements INTEGER,
    announcements_channel_id INTEGER,
    verbose_messages INTEGER,
    verbose_messages_channel_id INTEGER,
    max_message_age_minutes INTEGER,
    max_message_reputation_per_reacter INTEGER,
    first_time_reacter_message INTEGER,
    curve_type TEXT,
    levels BLOB,
    roles BLOB,
    stack INTEGER,
    reactions BLOB,
    FOREIGN KEY(guild_id) REFERENCES guilds(id)
);

CREATE TABLE IF NOT EXISTS reputation_points (
    member_id INTEGER,
    guild_id INTEGER,
    points INTEGER,
    FOREIGN KEY(member_id, guild_id) REFERENCES guild_members(id, guild_id),
    PRIMARY KEY(member_id, guild_id)
);

CREATE TABLE IF NOT EXISTS reputation_reaction_history (
    reaction_id INTEGER PRIMARY KEY,
    author_id INTEGER,
    reacter_id INTEGER,
    message_id INTEGER,
    guild_id INTEGER,
    emoji TEXT NOT NULL,
    points_given INTEGER,
    date TEXT NOT NULL,
    FOREIGN KEY(guild_id) REFERENCES guilds(id)
);

CREATE TRIGGER reputation_reaction_history_cleanup AFTER INSERT ON reputation_reaction_history
BEGIN
    DELETE FROM reputation_reaction_history WHERE DATE(date) < DATE('now', '-7 days');
END;
