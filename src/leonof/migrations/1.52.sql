ALTER TABLE guild_members
    ADD COLUMN currency_paused boolean NOT NULL DEFAULT false,
    ADD COLUMN showcase_paused boolean NOT NULL DEFAULT false,
    ADD COLUMN currency_resumed_at timestamptz,
    ADD COLUMN showcase_resumed_at timestamptz;

CREATE INDEX guild_members_showcase_restrictions ON guild_members (guild_id)
    WHERE showcase_paused OR showcase_resumed_at IS NOT NULL;

-- Hold the preference through the transaction so a concurrent opt-out and payment have a definite order.
CREATE FUNCTION member_accepts_currency(target_guild bigint, target_member bigint, entered_at timestamptz DEFAULT NULL)
RETURNS boolean LANGUAGE sql VOLATILE AS $$
    SELECT COALESCE((
        SELECT NOT currency_paused
            AND (entered_at IS NULL OR currency_resumed_at IS NULL OR currency_resumed_at <= entered_at)
        FROM guild_members WHERE (guild_id, member_id) = (target_guild, target_member)
        FOR SHARE
    ), true);
$$;

ALTER TABLE battles
    DROP CONSTRAINT battles_prize_status_check,
    ADD CONSTRAINT battles_prize_status_check CHECK (prize_status IN (
        'paid', 'daily_limit', 'member_limit', 'currency_disabled', 'balance_limit', 'member_paused'
    ));

CREATE OR REPLACE FUNCTION settle_battle_prize(target_guild bigint, target_battle bigint) RETURNS text LANGUAGE plpgsql AS $$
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
    ELSIF NOT member_accepts_currency(target_guild, winner, round.created_at) THEN
        outcome := 'member_paused';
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

CREATE FUNCTION settle_paid_prompt(
    target_guild bigint, target_prompt bigint, entrants bigint[], reply_times timestamptz[]
)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    prompt paid_prompts%ROWTYPE;
    recipient bigint;
    prize_id bigint;
    prize shop_items%ROWTYPE;
    drop_period date;
    payout_count int := 0;
    bonus_paid int := 0;
BEGIN
    SELECT * INTO prompt FROM paid_prompts
    WHERE (guild_id, prompt_id) = (target_guild, target_prompt) AND state = 'open' AND ends_at <= now()
    FOR UPDATE;
    IF NOT FOUND THEN
        RETURN false;
    END IF;

    PERFORM 1 FROM currency_settings WHERE guild_id = target_guild AND enabled FOR SHARE;
    IF NOT FOUND THEN
        RETURN false;
    END IF;

    -- Use the same guild lock as shop ownership and series changes.
    PERFORM pg_advisory_xact_lock(target_guild);

    INSERT INTO guild_members (guild_id, member_id)
    SELECT DISTINCT target_guild, member_id FROM unnest(entrants) AS member_id
    WHERE member_id IS NOT NULL ORDER BY member_id ON CONFLICT DO NOTHING;

    SELECT ARRAY(
        SELECT DISTINCT member_id FROM unnest(entrants, reply_times) AS entry(member_id, replied_at)
        WHERE member_id IS NOT NULL
          AND member_accepts_currency(target_guild, member_id, COALESCE(replied_at, prompt.starts_at))
        ORDER BY member_id
    ) INTO entrants;

    IF prompt.collectible_draw THEN
        drop_period := date_trunc('week', prompt.ends_at AT TIME ZONE 'UTC')::date;
        WITH available AS MATERIALIZED (
            SELECT item.item_id FROM shop_items AS item
            JOIN shop_series_bonuses AS series ON (series.guild_id, series.collection_key, series.series_number) =
                (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number)
            WHERE item.guild_id = target_guild AND NOT item.draft AND series.drop_eligible
              AND NOT EXISTS (
                  SELECT 1 FROM shop_unique_series AS unique_series
                  WHERE (unique_series.guild_id, unique_series.collection_key, unique_series.series_number) =
                        (series.guild_id, series.collection_key, series.series_number)
              )
        )
        SELECT entry.member_id, item.item_id INTO recipient, prize_id
        FROM (
            SELECT entries.member_id FROM unnest(entrants) AS entries(member_id)
            WHERE NOT EXISTS (
                SELECT 1 FROM paid_prompts
                WHERE guild_id = target_guild AND winner_id = entries.member_id AND drop_week = drop_period
            ) AND EXISTS (
                SELECT 1 FROM available WHERE NOT EXISTS (
                    SELECT 1 FROM shop_purchases AS owned
                    WHERE (owned.guild_id, owned.member_id, owned.item_id) =
                          (target_guild, entries.member_id, available.item_id)
                )
            )
            ORDER BY random() LIMIT 1
        ) AS entry
        CROSS JOIN LATERAL (
            SELECT shop_items.item_id FROM shop_items JOIN available USING (item_id)
            WHERE shop_items.guild_id = target_guild AND NOT EXISTS (
                SELECT 1 FROM shop_purchases AS owned
                WHERE (owned.guild_id, owned.member_id, owned.item_id) =
                      (target_guild, entry.member_id, shop_items.item_id)
            )
            ORDER BY random() LIMIT 1 FOR KEY SHARE OF shop_items
        ) AS item;
        IF prize_id IS NOT NULL THEN
            SELECT * INTO prize FROM shop_items WHERE (guild_id, item_id) = (target_guild, prize_id);
        END IF;
    END IF;

    IF prompt.participation_currency > 0 THEN
        WITH paid AS (
            INSERT INTO currency_balances AS wallet (guild_id, member_id, balance)
            SELECT target_guild, member_id, prompt.participation_currency FROM unnest(entrants) AS member_id
            ON CONFLICT (guild_id, member_id) DO UPDATE SET balance = wallet.balance + EXCLUDED.balance
            WHERE wallet.balance <= 9223372036854775807 - EXCLUDED.balance
            RETURNING member_id
        )
        INSERT INTO currency_transactions (guild_id, member_id, amount, kind, paid_prompt_id)
        SELECT target_guild, member_id, prompt.participation_currency, 'prompt_participation', target_prompt FROM paid;
        GET DIAGNOSTICS payout_count = ROW_COUNT;
    END IF;

    IF recipient IS NULL AND prompt.winner_currency > 0 THEN
        SELECT entry.member_id INTO recipient FROM unnest(entrants) AS entry(member_id)
        LEFT JOIN currency_balances AS wallet ON (wallet.guild_id, wallet.member_id) = (target_guild, entry.member_id)
        WHERE COALESCE(wallet.balance, 0) <= 9223372036854775807 - prompt.winner_currency
        ORDER BY random() LIMIT 1;
    END IF;

    IF recipient IS NOT NULL AND prompt.winner_currency > 0 THEN
        INSERT INTO currency_balances AS wallet (guild_id, member_id, balance)
        VALUES (target_guild, recipient, prompt.winner_currency)
        ON CONFLICT (guild_id, member_id) DO UPDATE SET balance = wallet.balance + EXCLUDED.balance
        WHERE wallet.balance <= 9223372036854775807 - EXCLUDED.balance;
        IF FOUND THEN
            INSERT INTO currency_transactions (guild_id, member_id, amount, kind, paid_prompt_id)
            VALUES (target_guild, recipient, prompt.winner_currency, 'prompt_prize', target_prompt);
            bonus_paid := prompt.winner_currency;
        END IF;
    END IF;

    IF prize.item_id IS NOT NULL THEN
        INSERT INTO currency_balances (guild_id, member_id) VALUES (target_guild, recipient) ON CONFLICT DO NOTHING;
        INSERT INTO shop_purchases (guild_id, member_id, item_id, role_id, role_pending, paid_prompt_id)
        VALUES (target_guild, recipient, prize.item_id, prize.role_id, prize.role_id IS NOT NULL, target_prompt);
        IF prize.role_id IS NOT NULL THEN
            INSERT INTO shop_role_updates (guild_id, member_id, role_id)
            VALUES (target_guild, recipient, prize.role_id) ON CONFLICT DO NOTHING;
        END IF;
    END IF;

    UPDATE paid_prompts SET state = 'closed', participants = cardinality(entrants), paid_members = payout_count,
        winner_id = recipient, winner_currency_paid = bonus_paid, prize_item_id = prize.item_id, prize_title = prize.title,
        drop_week = CASE WHEN prize.item_id IS NOT NULL THEN drop_period END, last_error = NULL
    WHERE (guild_id, prompt_id) = (target_guild, target_prompt);
    RETURN true;
END;
$$;

CREATE OR REPLACE FUNCTION settle_paid_prompt(target_guild bigint, target_prompt bigint, entrants bigint[])
RETURNS boolean LANGUAGE sql AS $$
    SELECT settle_paid_prompt(target_guild, target_prompt, entrants, NULL::timestamptz[]);
$$;
