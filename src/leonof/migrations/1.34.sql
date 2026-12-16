ALTER TABLE battles_settings
    ADD COLUMN winner_prize bigint NOT NULL DEFAULT 0 CHECK (winner_prize >= 0),
    ADD COLUMN member_prize_limit int NOT NULL DEFAULT 0 CHECK (member_prize_limit >= 0),
    ADD COLUMN member_prize_days int NOT NULL DEFAULT 7 CHECK (member_prize_days BETWEEN 1 AND 3650);

ALTER TABLE battles
    ADD COLUMN winner_prize bigint NOT NULL DEFAULT 0 CHECK (winner_prize >= 0),
    ADD COLUMN member_prize_limit int NOT NULL DEFAULT 0 CHECK (member_prize_limit >= 0),
    ADD COLUMN member_prize_days int NOT NULL DEFAULT 7 CHECK (member_prize_days BETWEEN 1 AND 3650),
    ADD COLUMN prize_status text CHECK (prize_status IN ('paid', 'daily_limit', 'member_limit',
                                                        'currency_disabled', 'balance_limit'));

ALTER TABLE currency_transactions
    ADD COLUMN battle_id bigint,
    ADD FOREIGN KEY (guild_id, battle_id) REFERENCES battles (guild_id, battle_id),
    ADD CHECK ((kind = 'battle_prize') = (battle_id IS NOT NULL)),
    DROP CONSTRAINT currency_transactions_kind_check,
    ADD CONSTRAINT currency_transactions_kind_check CHECK (
        kind IN ('payday', 'reputation', 'activity', 'purchase', 'gift', 'adjustment', 'showcase',
                 'series_bonus', 'battle_prize')
    );

CREATE UNIQUE INDEX currency_transactions_battle_prize
    ON currency_transactions (guild_id, battle_id) WHERE battle_id IS NOT NULL;

CREATE UNIQUE INDEX currency_transactions_battle_utc_day
    ON currency_transactions (guild_id, ((date AT TIME ZONE 'UTC')::date)) WHERE battle_id IS NOT NULL;

CREATE INDEX currency_transactions_battle_member
    ON currency_transactions (guild_id, member_id, date) WHERE battle_id IS NOT NULL;

CREATE FUNCTION settle_battle_prize(target_guild bigint, target_battle bigint) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    round battles%ROWTYPE;
    winner bigint;
    paid_at timestamptz;
    outcome text;
BEGIN
    -- Serialize all prize decisions in this guild before checking either cap.
    PERFORM 1 FROM battles_settings WHERE guild_id = target_guild FOR UPDATE;
    SELECT * INTO round FROM battles
    WHERE (guild_id, battle_id) = (target_guild, target_battle) FOR UPDATE;
    IF NOT FOUND OR round.closed_at IS NULL OR round.is_test OR round.winner_prize = 0
        OR round.message_id IS NULL OR round.first_votes IS NULL OR round.second_votes IS NULL
        OR round.first_votes = round.second_votes
        OR round.first_votes + round.second_votes < round.minimum_votes THEN
        RETURN NULL;
    END IF;
    IF round.prize_status IS NOT NULL THEN
        RETURN round.prize_status;
    END IF;

    winner := CASE WHEN round.first_votes > round.second_votes THEN round.first_member_id ELSE round.second_member_id END;
    paid_at := clock_timestamp();
    IF NOT EXISTS (SELECT 1 FROM currency_settings WHERE guild_id = target_guild AND enabled) THEN
        outcome := 'currency_disabled';
    ELSIF EXISTS (
        SELECT 1 FROM currency_transactions WHERE guild_id = target_guild AND battle_id IS NOT NULL
          AND (date AT TIME ZONE 'UTC')::date = (paid_at AT TIME ZONE 'UTC')::date
    ) THEN
        outcome := 'daily_limit';
    ELSIF round.member_prize_limit > 0 AND (
        SELECT count(*) FROM currency_transactions
        WHERE (guild_id, member_id) = (target_guild, winner) AND battle_id IS NOT NULL
          AND date > paid_at - round.member_prize_days * interval '24 hours'
    ) >= round.member_prize_limit THEN
        outcome := 'member_limit';
    ELSE
        INSERT INTO guild_members (guild_id, member_id) VALUES (target_guild, winner) ON CONFLICT DO NOTHING;
        INSERT INTO currency_balances AS wallet (guild_id, member_id, balance)
        VALUES (target_guild, winner, round.winner_prize)
        ON CONFLICT (guild_id, member_id) DO UPDATE SET balance = wallet.balance + EXCLUDED.balance
        WHERE wallet.balance <= 9223372036854775807 - EXCLUDED.balance;
        IF FOUND THEN
            INSERT INTO currency_transactions (guild_id, member_id, amount, kind, battle_id, date)
            VALUES (target_guild, winner, round.winner_prize, 'battle_prize', target_battle, paid_at);
            outcome := 'paid';
        ELSE
            outcome := 'balance_limit';
        END IF;
    END IF;

    UPDATE battles SET prize_status = outcome WHERE (guild_id, battle_id) = (target_guild, target_battle);
    RETURN outcome;
END;
$$;
