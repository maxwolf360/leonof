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

ALTER TABLE reputation_settings
    ADD COLUMN IF NOT EXISTS level_points text NOT NULL DEFAULT 'both'
        CHECK (level_points IN ('both', 'reputation', 'activity')),
    ADD COLUMN IF NOT EXISTS activity_channels jsonb NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(activity_channels) = 'array'),
    ADD COLUMN IF NOT EXISTS activity_reaction_points int NOT NULL DEFAULT 0 CHECK (activity_reaction_points >= 0),
    ADD COLUMN IF NOT EXISTS activity_reaction_cap int NOT NULL DEFAULT 5 CHECK (activity_reaction_cap >= 0),
    ADD COLUMN IF NOT EXISTS activity_message_points int NOT NULL DEFAULT 0 CHECK (activity_message_points >= 0),
    ADD COLUMN IF NOT EXISTS activity_media_points int NOT NULL DEFAULT 0 CHECK (activity_media_points >= 0),
    ADD COLUMN IF NOT EXISTS activity_message_cooldown_seconds int NOT NULL DEFAULT 60
        CHECK (activity_message_cooldown_seconds > 0);

ALTER TABLE reputation_points
    ADD COLUMN IF NOT EXISTS activity_points int NOT NULL DEFAULT 0 CHECK (activity_points >= 0);

CREATE TABLE IF NOT EXISTS activity_history
(
    guild_id bigint,
    member_id bigint,
    message_id bigint,
    reaction text, -- Empty for message and media awards
    points int NOT NULL CHECK (points > 0),
    date timestamptz NOT NULL,
    PRIMARY KEY (guild_id, member_id, message_id, reaction),
    FOREIGN KEY (member_id, guild_id) REFERENCES reputation_points (member_id, guild_id)
);

CREATE INDEX IF NOT EXISTS activity_history_message_cooldown
    ON activity_history (guild_id, member_id, date DESC) WHERE reaction = '';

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

ALTER TABLE reputation_reaction_history ADD COLUMN IF NOT EXISTS reversible_until timestamptz;

UPDATE reputation_reaction_history AS reaction
SET reversible_until = to_timestamp(((reaction.message_id >> 22) + 1420070400000) / 1000.0)
    + COALESCE((SELECT max_message_age_minutes FROM reputation_settings WHERE guild_id = reaction.guild_id), 2880)
        * interval '1 minute'
WHERE reversible_until IS NULL;

ALTER TABLE reputation_reaction_history ALTER COLUMN reversible_until SET NOT NULL;

CREATE INDEX IF NOT EXISTS reputation_reactions_pending
    ON reputation_reaction_history (guild_id, author_id, reversible_until) WHERE points > 0;

CREATE TABLE IF NOT EXISTS reaction_roles_settings
(
    guild_id bigint PRIMARY KEY,
    enabled boolean DEFAULT false,
    FOREIGN KEY (guild_id) REFERENCES guilds (guild_id)
);

CREATE TABLE IF NOT EXISTS reaction_roles_groups
(
    group_id bigserial PRIMARY KEY,
    group_name text NOT NULL,
    group_type text NOT NULL,
    remove_on_unreact boolean DEFAULT true,
    reactions jsonb DEFAULT '{}'::jsonb NOT NULL,
    message_id bigint NOT NULL,
    channel_id bigint NOT NULL,
    guild_id bigint NOT NULL,
    UNIQUE (guild_id, group_name),
    FOREIGN KEY (guild_id) REFERENCES guilds (guild_id)
);

CREATE TABLE IF NOT EXISTS currency_settings
(
    guild_id bigint PRIMARY KEY REFERENCES guilds (guild_id),
    enabled boolean NOT NULL DEFAULT false,
    name text NOT NULL DEFAULT 'Double Dollars',
    symbol text NOT NULL DEFAULT '$$',
    payday_amount int NOT NULL DEFAULT 0 CHECK (payday_amount >= 0),
    points_per_currency int NOT NULL DEFAULT 1 CHECK (points_per_currency > 0)
);

ALTER TABLE currency_settings
    ADD COLUMN IF NOT EXISTS media_channel_id bigint,
    ADD COLUMN IF NOT EXISTS payday_reset_hour smallint NOT NULL DEFAULT 0 CHECK (payday_reset_hour BETWEEN 0 AND 23),
    ADD COLUMN IF NOT EXISTS payday_time_zone text NOT NULL DEFAULT 'UTC';

CREATE TABLE IF NOT EXISTS currency_balances
(
    guild_id bigint,
    member_id bigint,
    balance bigint NOT NULL DEFAULT 0 CHECK (balance >= 0),
    last_payday timestamptz,
    PRIMARY KEY (guild_id, member_id),
    FOREIGN KEY (member_id, guild_id) REFERENCES guild_members (member_id, guild_id)
);

CREATE TABLE IF NOT EXISTS shop_items
(
    guild_id bigint REFERENCES guilds (guild_id),
    item_id bigint GENERATED ALWAYS AS IDENTITY,
    title text NOT NULL,
    description text NOT NULL,
    image text NOT NULL,
    price int NOT NULL CHECK (price > 0),
    role_id bigint,
    listed boolean NOT NULL DEFAULT true,
    PRIMARY KEY (guild_id, item_id)
);

ALTER TABLE shop_items
    ADD COLUMN IF NOT EXISTS collection_name text,
    ADD COLUMN IF NOT EXISTS series_number int,
    ADD COLUMN IF NOT EXISTS collectible_number int CHECK (
        (collection_name IS NULL AND series_number IS NULL AND collectible_number IS NULL)
        OR (collection_name IS NOT NULL AND series_number IS NOT NULL AND series_number > 0
            AND collectible_number IS NOT NULL AND collectible_number > 0)
    );

CREATE UNIQUE INDEX IF NOT EXISTS shop_items_collectible_id
    ON shop_items (guild_id, lower(replace(collection_name, ' ', '')), series_number, collectible_number)
    WHERE collection_name IS NOT NULL;

CREATE TABLE IF NOT EXISTS shop_purchases
(
    guild_id bigint,
    member_id bigint,
    item_id bigint,
    role_id bigint,
    role_pending boolean NOT NULL,
    PRIMARY KEY (guild_id, member_id, item_id),
    FOREIGN KEY (guild_id, member_id) REFERENCES currency_balances (guild_id, member_id),
    FOREIGN KEY (guild_id, item_id) REFERENCES shop_items (guild_id, item_id)
);

CREATE TABLE IF NOT EXISTS currency_transactions
(
    transaction_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    guild_id bigint NOT NULL,
    member_id bigint NOT NULL,
    amount bigint NOT NULL CHECK (amount <> 0),
    kind text NOT NULL CHECK (kind IN ('payday', 'reputation', 'activity', 'purchase')),
    points_spent int,
    exchange_id uuid UNIQUE,
    item_id bigint,
    date timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (guild_id, member_id) REFERENCES currency_balances (guild_id, member_id),
    FOREIGN KEY (guild_id, item_id) REFERENCES shop_items (guild_id, item_id)
);

CREATE INDEX IF NOT EXISTS currency_transactions_member
    ON currency_transactions (guild_id, member_id, transaction_id DESC);

CREATE TABLE IF NOT EXISTS scheduled_messages
(
    guild_id bigint REFERENCES guilds (guild_id),
    schedule_id bigint GENERATED ALWAYS AS IDENTITY,
    channel_id bigint NOT NULL,
    body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 4000),
    role_ids bigint[] NOT NULL DEFAULT '{}',
    starts_at timestamp NOT NULL,
    time_zone text NOT NULL,
    frequency text NOT NULL CHECK (frequency IN ('once', 'daily', 'weekly')),
    next_at timestamptz,
    paused boolean NOT NULL DEFAULT false,
    last_error text,
    PRIMARY KEY (guild_id, schedule_id)
);

CREATE INDEX IF NOT EXISTS scheduled_messages_due
    ON scheduled_messages (next_at) WHERE NOT paused AND next_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS showcase_settings
(
    guild_id bigint PRIMARY KEY REFERENCES guilds (guild_id),
    enabled boolean NOT NULL DEFAULT false,
    source_channels bigint[] NOT NULL DEFAULT '{}',
    destination_id bigint,
    emoji_id bigint,
    minimum_votes int NOT NULL DEFAULT 3 CHECK (minimum_votes > 0),
    award int NOT NULL DEFAULT 0 CHECK (award >= 0),
    round_days int NOT NULL DEFAULT 1 CHECK (round_days > 0),
    close_time time NOT NULL DEFAULT '00:00',
    time_zone text NOT NULL DEFAULT 'UTC',
    starts_at timestamptz,
    ends_at timestamptz
);

CREATE TABLE IF NOT EXISTS showcase_winners
(
    guild_id bigint REFERENCES showcase_settings (guild_id),
    round_end timestamptz,
    destination_id bigint NOT NULL,
    source_id bigint NOT NULL,
    message_id bigint NOT NULL,
    author_id bigint NOT NULL,
    votes int NOT NULL,
    award int NOT NULL,
    attempted_at timestamptz,
    finished boolean NOT NULL DEFAULT false,
    PRIMARY KEY (guild_id, round_end)
);
