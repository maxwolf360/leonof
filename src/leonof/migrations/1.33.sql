ALTER TABLE battles_settings
    ADD COLUMN scheduled boolean NOT NULL DEFAULT false,
    ADD COLUMN round_days int NOT NULL DEFAULT 1 CHECK (round_days BETWEEN 1 AND 3650),
    ADD COLUMN collection_keys text[] NOT NULL DEFAULT '{}',
    ADD COLUMN next_battle_at timestamptz;

ALTER TABLE battles ADD COLUMN is_test boolean NOT NULL DEFAULT true;

CREATE TABLE battle_opt_ins (
    guild_id bigint REFERENCES guilds (guild_id),
    member_id bigint,
    PRIMARY KEY (guild_id, member_id)
);
