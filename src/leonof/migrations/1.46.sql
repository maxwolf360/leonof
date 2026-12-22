CREATE TABLE paid_prompts_settings (
    guild_id bigint PRIMARY KEY REFERENCES guilds (guild_id),
    enabled boolean NOT NULL DEFAULT false,
    channel_id bigint,
    cadence_weeks int NOT NULL DEFAULT 1 CHECK (cadence_weeks BETWEEN 1 AND 52),
    posting_days int[] NOT NULL DEFAULT '{1,2,3}'
        CHECK (cardinality(posting_days) > 0 AND posting_days <@ ARRAY[0,1,2,3,4,5,6]),
    window_start time NOT NULL DEFAULT '12:00',
    window_end time NOT NULL DEFAULT '20:00' CHECK (window_end > window_start),
    time_zone text NOT NULL DEFAULT 'UTC',
    reply_hours int NOT NULL DEFAULT 24 CHECK (reply_hours BETWEEN 1 AND 168),
    next_at timestamptz
);

CREATE TABLE paid_prompts (
    guild_id bigint REFERENCES guilds (guild_id),
    prompt_id bigint GENERATED ALWAYS AS IDENTITY,
    body text NOT NULL CHECK (char_length(body) BETWEEN 1 AND 2000),
    requirement text NOT NULL CHECK (requirement IN ('any', 'text', 'media', 'text_and_media')),
    participation_currency int NOT NULL CHECK (participation_currency >= 0),
    winner_currency int NOT NULL CHECK (winner_currency >= 0),
    collectible_draw boolean NOT NULL,
    queue_priority bigint NOT NULL DEFAULT 0,
    state text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'posting', 'open', 'closed', 'cancelled')),
    channel_id bigint,
    message_id bigint,
    starts_at timestamptz,
    ends_at timestamptz,
    participants int,
    paid_members int,
    winner_id bigint,
    winner_currency_paid int,
    prize_item_id bigint,
    prize_title text,
    drop_week date,
    result_published boolean NOT NULL DEFAULT false,
    last_error text,
    PRIMARY KEY (guild_id, prompt_id),
    CHECK (participation_currency > 0 OR winner_currency > 0 OR collectible_draw)
);

CREATE UNIQUE INDEX paid_prompts_one_open
    ON paid_prompts (guild_id) WHERE state IN ('posting', 'open');
CREATE INDEX paid_prompts_queue
    ON paid_prompts (guild_id, queue_priority DESC, prompt_id) WHERE state = 'queued';
CREATE UNIQUE INDEX paid_prompts_weekly_drop
    ON paid_prompts (guild_id, winner_id, drop_week) WHERE drop_week IS NOT NULL;

ALTER TABLE shop_series_bonuses ADD COLUMN drop_eligible boolean NOT NULL DEFAULT false;

CREATE OR REPLACE FUNCTION shop_clear_unique_series_award() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(NEW.guild_id);
    DELETE FROM shop_series_roles AS award
    WHERE (award.guild_id, award.collection_key, award.series_number) =
          (NEW.guild_id, NEW.collection_key, NEW.series_number);
    UPDATE shop_series_bonuses SET amount = 0, drop_eligible = false
    WHERE (guild_id, collection_key, series_number) = (NEW.guild_id, NEW.collection_key, NEW.series_number);
    RETURN NULL;
END;
$$;

ALTER TABLE shop_purchases
    ADD COLUMN paid_prompt_id bigint,
    ADD FOREIGN KEY (guild_id, paid_prompt_id) REFERENCES paid_prompts (guild_id, prompt_id),
    ADD CHECK (paid_prompt_id IS NULL OR purchase_transaction_id IS NULL);

CREATE OR REPLACE VIEW shop_purchase_receipts AS
SELECT purchase.guild_id, purchase.member_id, purchase.item_id, purchase.role_id, purchase.unique_copy,
       charge.transaction_id, charge.member_id AS buyer_id, -charge.amount AS amount
FROM shop_purchases AS purchase
JOIN LATERAL (
    SELECT entry.transaction_id, entry.member_id, entry.amount FROM currency_transactions AS entry
    WHERE (entry.guild_id, entry.item_id) = (purchase.guild_id, purchase.item_id)
      AND entry.kind = 'purchase' AND entry.amount < 0
      AND (entry.transaction_id = purchase.purchase_transaction_id OR
           (purchase.purchase_transaction_id IS NULL AND entry.member_id = purchase.member_id))
    ORDER BY entry.transaction_id DESC LIMIT 1
) AS charge ON true
WHERE purchase.paid_prompt_id IS NULL;

ALTER TABLE currency_transactions
    ADD COLUMN paid_prompt_id bigint,
    ADD FOREIGN KEY (guild_id, paid_prompt_id) REFERENCES paid_prompts (guild_id, prompt_id),
    ADD CHECK ((kind IN ('prompt_participation', 'prompt_prize')) = (paid_prompt_id IS NOT NULL)),
    DROP CONSTRAINT currency_transactions_kind_check,
    ADD CONSTRAINT currency_transactions_kind_check CHECK (
        kind IN ('payday', 'reputation', 'activity', 'purchase', 'gift', 'adjustment', 'showcase',
                 'series_bonus', 'battle_prize', 'prompt_participation', 'prompt_prize')
    );

CREATE UNIQUE INDEX currency_transactions_paid_prompt
    ON currency_transactions (guild_id, paid_prompt_id, member_id, kind) WHERE paid_prompt_id IS NOT NULL;

CREATE FUNCTION settle_paid_prompt(target_guild bigint, target_prompt bigint, entrants bigint[])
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

    SELECT ARRAY(SELECT DISTINCT member_id FROM unnest(entrants) AS member_id ORDER BY member_id) INTO entrants;
    INSERT INTO guild_members (guild_id, member_id)
    SELECT target_guild, member_id FROM unnest(entrants) AS member_id ON CONFLICT DO NOTHING;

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
