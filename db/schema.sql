CREATE TABLE IF NOT EXISTS guilds
(
    guild_id bigint PRIMARY KEY,
    name text NOT NULL,
    install_date timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS guild_members
(
    member_id bigint,
    guild_id bigint,
    global_name text,
    FOREIGN KEY (guild_id) REFERENCES guilds (guild_id),
    PRIMARY KEY (member_id, guild_id)
);

CREATE TABLE IF NOT EXISTS welcome_settings
(
    guild_id bigint PRIMARY KEY,
    enabled boolean DEFAULT false,
    channel_id bigint DEFAULT NULL,
    prune boolean DEFAULT true,
    FOREIGN KEY (guild_id) REFERENCES guilds (guild_id)
);

CREATE TABLE IF NOT EXISTS welcome_messages
(
    welcome_message_id bigint PRIMARY KEY,
    member_id bigint,
    guild_id bigint,
    channel_id bigint NOT NULL,
    date timestamptz NOT NULL,
    FOREIGN KEY (member_id, guild_id) REFERENCES guild_members (member_id, guild_id)
);

CREATE TABLE IF NOT EXISTS reputation_settings
(
    guild_id bigint PRIMARY KEY,
    enabled boolean DEFAULT false,
    announcements boolean DEFAULT false,
    announcements_channel_id bigint DEFAULT NULL,
    verbose_messages boolean DEFAULT false,
    verbose_messages_channel_id bigint DEFAULT NULL,
    max_message_age_minutes int DEFAULT 2880,
    max_message_reputation_per_reacter int DEFAULT 100,
    first_time_reacter_message boolean DEFAULT true,
    curve_type text DEFAULT 'manual' NOT NULL,
    levels jsonb DEFAULT '[]'::jsonb NOT NULL,
    roles jsonb DEFAULT '{}'::jsonb NOT NULL,
    stack boolean DEFAULT false,
    reactions jsonb DEFAULT '{}'::jsonb NOT NULL,
    reaction_channels jsonb DEFAULT '[]'::jsonb NOT NULL,
    FOREIGN KEY (guild_id) REFERENCES guilds (guild_id)
);

CREATE TABLE IF NOT EXISTS reputation_points
(
    member_id bigint,
    guild_id bigint,
    points_received int DEFAULT 0 CHECK (points_received >= 0),
    -- points_given int DEFAULT 0 CHECK (points_given >= 0),
    FOREIGN KEY (member_id, guild_id) REFERENCES guild_members (member_id, guild_id),
    PRIMARY KEY (member_id, guild_id)
);

CREATE TABLE IF NOT EXISTS reputation_reaction_history
(
    reaction_id bigserial PRIMARY KEY,
    author_id bigint NOT NULL,
    reacter_id bigint NOT NULL,
    message_id bigint NOT NULL,
    guild_id bigint NOT NULL,
    emoji text NOT NULL,
    points int NOT NULL,
    date timestamptz NOT NULL,
    FOREIGN KEY (guild_id) REFERENCES guilds (guild_id)
);

CREATE TABLE IF NOT EXISTS games_settings
(
    guild_id bigint PRIMARY KEY,
    enabled boolean DEFAULT false,
    lor_channels jsonb DEFAULT '[]'::jsonb NOT NULL,
    lor_default_duration INTERVAL DEFAULT '1 day' NOT NULL,
    FOREIGN KEY (guild_id) REFERENCES guilds (guild_id)
);

CREATE TABLE IF NOT EXISTS games_competitors
(
    competitor_id bigserial PRIMARY KEY,
    competitor_name text NOT NULL,
    competitor_avatar_filename text NOT NULL,
    guild_id bigint NOT NULL,
    FOREIGN KEY (guild_id) REFERENCES guilds (guild_id)
);

CREATE TABLE IF NOT EXISTS games_lor_matchups
(
    matchup_id bigserial PRIMARY KEY,
    member_id bigint NOT NULL,
    first_competitor_id bigint NOT NULL,
    second_competitor_id bigint NOT NULL,
    result boolean,  -- 0 for first competitor, 1 for second competitor, null for no winner
    date timestamptz NOT NULL,
    
);
