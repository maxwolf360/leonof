CREATE TABLE timed_bonuses (
    guild_id bigint NOT NULL REFERENCES guilds (guild_id),
    bonus_id bigint GENERATED ALWAYS AS IDENTITY,
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 100),
    description text NOT NULL CHECK (char_length(description) BETWEEN 1 AND 2000),
    amount bigint NOT NULL CHECK (amount > 0),
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK (ends_at > starts_at),
    cancelled boolean NOT NULL DEFAULT false,
    PRIMARY KEY (guild_id, bonus_id)
);

ALTER TABLE currency_transactions
    ADD COLUMN timed_bonus_id bigint,
    ADD FOREIGN KEY (guild_id, timed_bonus_id) REFERENCES timed_bonuses (guild_id, bonus_id),
    ADD CHECK ((kind = 'timed_bonus') = (timed_bonus_id IS NOT NULL) AND (timed_bonus_id IS NULL OR amount > 0)),
    DROP CONSTRAINT currency_transactions_kind_check,
    ADD CONSTRAINT currency_transactions_kind_check CHECK (
        kind IN ('payday', 'reputation', 'activity', 'purchase', 'gift', 'adjustment', 'showcase',
                 'series_bonus', 'battle_prize', 'prompt_participation', 'prompt_prize', 'timed_bonus')
    );

CREATE UNIQUE INDEX currency_transactions_timed_bonus
    ON currency_transactions (guild_id, timed_bonus_id, member_id) WHERE timed_bonus_id IS NOT NULL;
