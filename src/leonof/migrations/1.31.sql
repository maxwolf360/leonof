CREATE TABLE battles_settings (
    guild_id bigint PRIMARY KEY REFERENCES guilds (guild_id),
    enabled boolean NOT NULL DEFAULT false,
    channel_id bigint,
    minimum_votes int NOT NULL DEFAULT 1 CHECK (minimum_votes > 0),
    reveal_voters boolean NOT NULL DEFAULT false
);

CREATE TABLE battles (
    guild_id bigint NOT NULL REFERENCES guilds (guild_id),
    battle_id bigint GENERATED ALWAYS AS IDENTITY,
    channel_id bigint NOT NULL,
    message_id bigint,
    thread_id bigint,
    entries_posted boolean NOT NULL DEFAULT false,
    first_member_id bigint NOT NULL,
    second_member_id bigint NOT NULL CHECK (first_member_id <> second_member_id),
    first_item jsonb NOT NULL,
    second_item jsonb NOT NULL,
    minimum_votes int NOT NULL CHECK (minimum_votes > 0),
    reveal_voters boolean NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    ends_at timestamptz NOT NULL,
    closed_at timestamptz,
    first_votes int,
    second_votes int,
    results_posted boolean NOT NULL DEFAULT false,
    PRIMARY KEY (guild_id, battle_id)
);

CREATE UNIQUE INDEX battles_one_open ON battles (guild_id) WHERE closed_at IS NULL;

CREATE TABLE battle_votes (
    guild_id bigint NOT NULL,
    battle_id bigint NOT NULL,
    voter_id bigint NOT NULL,
    choice smallint NOT NULL CHECK (choice IN (1, 2)),
    PRIMARY KEY (guild_id, battle_id, voter_id),
    FOREIGN KEY (guild_id, battle_id) REFERENCES battles (guild_id, battle_id) ON DELETE CASCADE
);

CREATE FUNCTION record_battle_vote(
    target_guild bigint, target_battle bigint, target_message bigint, voter bigint, vote_choice smallint
) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    round battles%ROWTYPE;
BEGIN
    SELECT * INTO round FROM battles
    WHERE (guild_id, battle_id) = (target_guild, target_battle) FOR UPDATE;
    IF NOT FOUND OR round.message_id IS DISTINCT FROM target_message THEN
        RETURN 'unavailable';
    END IF;
    IF round.closed_at IS NOT NULL OR clock_timestamp() >= round.ends_at THEN
        RETURN 'closed';
    END IF;
    IF voter IN (round.first_member_id, round.second_member_id) THEN
        RETURN 'entrant';
    END IF;
    INSERT INTO battle_votes (guild_id, battle_id, voter_id, choice)
    VALUES (target_guild, target_battle, voter, vote_choice)
    ON CONFLICT (guild_id, battle_id, voter_id) DO UPDATE SET choice = EXCLUDED.choice;
    RETURN 'accepted';
END;
$$;

CREATE FUNCTION close_battle(target_guild bigint, target_battle bigint) RETURNS battles LANGUAGE plpgsql AS $$
DECLARE
    round battles%ROWTYPE;
BEGIN
    SELECT * INTO round FROM battles
    WHERE (guild_id, battle_id) = (target_guild, target_battle) FOR UPDATE;
    IF NOT FOUND OR round.closed_at IS NOT NULL OR clock_timestamp() < round.ends_at THEN
        RETURN round;
    END IF;
    UPDATE battles SET closed_at = clock_timestamp(),
        (first_votes, second_votes) = (
            SELECT count(*) FILTER (WHERE choice = 1), count(*) FILTER (WHERE choice = 2)
            FROM battle_votes WHERE (guild_id, battle_id) = (target_guild, target_battle)
        )
    WHERE (guild_id, battle_id) = (target_guild, target_battle)
    RETURNING * INTO round;
    RETURN round;
END;
$$;
