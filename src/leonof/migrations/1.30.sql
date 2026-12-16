CREATE TABLE shop_series_bonuses (
    bonus_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    guild_id bigint NOT NULL REFERENCES guilds (guild_id),
    collection_key text NOT NULL,
    series_number int NOT NULL CHECK (series_number > 0),
    amount int NOT NULL CHECK (amount >= 0),
    UNIQUE (guild_id, collection_key, series_number)
);

ALTER TABLE currency_transactions
    ADD COLUMN series_bonus_id bigint REFERENCES shop_series_bonuses (bonus_id),
    ADD COLUMN series_bonus_purchase_id bigint UNIQUE REFERENCES currency_transactions (transaction_id),
    DROP CONSTRAINT currency_transactions_kind_check,
    ADD CONSTRAINT currency_transactions_kind_check
        CHECK (kind IN ('payday', 'reputation', 'activity', 'purchase', 'gift', 'adjustment', 'showcase', 'series_bonus'));

CREATE UNIQUE INDEX currency_transactions_series_bonus
    ON currency_transactions (guild_id, member_id, series_bonus_id) WHERE series_bonus_id IS NOT NULL;

CREATE FUNCTION shop_save_series_bonus(target_guild bigint, target_collection text, target_series int, bonus int)
RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(target_guild);
    IF EXISTS (
        SELECT 1 FROM shop_unique_series WHERE (guild_id, collection_key, series_number) =
            (target_guild, target_collection, target_series)
    ) OR NOT EXISTS (
        SELECT 1 FROM shop_items WHERE (guild_id, lower(replace(collection_name, ' ', '')), series_number) =
            (target_guild, target_collection, target_series)
    ) THEN
        RETURN false;
    END IF;
    INSERT INTO shop_series_bonuses (guild_id, collection_key, series_number, amount)
    VALUES (target_guild, target_collection, target_series, bonus)
    ON CONFLICT (guild_id, collection_key, series_number) DO UPDATE SET amount = EXCLUDED.amount;
    RETURN true;
END;
$$;

CREATE OR REPLACE FUNCTION shop_clear_unique_series_award() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(NEW.guild_id);
    DELETE FROM shop_series_roles AS award
    WHERE (award.guild_id, award.collection_key, award.series_number) =
          (NEW.guild_id, NEW.collection_key, NEW.series_number);
    UPDATE shop_series_bonuses SET amount = 0
    WHERE (guild_id, collection_key, series_number) = (NEW.guild_id, NEW.collection_key, NEW.series_number);
    RETURN NULL;
END;
$$;

CREATE FUNCTION shop_rename_series_bonuses() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    old_key text := lower(replace(OLD.collection_name, ' ', ''));
    new_key text := lower(replace(NEW.collection_name, ' ', ''));
BEGIN
    UPDATE shop_series_bonuses AS bonus SET collection_key = new_key
    WHERE bonus.guild_id = NEW.guild_id AND bonus.collection_key = old_key
      AND NOT EXISTS (
          SELECT 1 FROM shop_series_bonuses AS target
          WHERE (target.guild_id, target.collection_key, target.series_number) =
                (bonus.guild_id, new_key, bonus.series_number)
      );
    RETURN NULL;
END;
$$;

CREATE TRIGGER shop_rename_series_bonuses
    AFTER UPDATE OF collection_name ON shop_items FOR EACH ROW
    WHEN (OLD.collection_name IS NOT NULL AND NEW.collection_name IS NOT NULL
          AND lower(replace(OLD.collection_name, ' ', '')) <> lower(replace(NEW.collection_name, ' ', '')))
    EXECUTE FUNCTION shop_rename_series_bonuses();

CREATE FUNCTION shop_pay_series_bonus() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- The purchase already holds the wallet lock and the guild's shop advisory lock.
    WITH awarded AS (
        INSERT INTO currency_transactions (guild_id, member_id, amount, kind, series_bonus_id, series_bonus_purchase_id)
        SELECT NEW.guild_id, NEW.member_id, bonus.amount, 'series_bonus', bonus.bonus_id, NEW.purchase_transaction_id
        FROM shop_items AS bought
        JOIN shop_series_bonuses AS bonus
          ON (bonus.guild_id, bonus.collection_key, bonus.series_number) =
             (bought.guild_id, lower(replace(bought.collection_name, ' ', '')), bought.series_number)
        JOIN currency_balances AS wallet
          ON (wallet.guild_id, wallet.member_id) = (NEW.guild_id, NEW.member_id)
        WHERE (bought.guild_id, bought.item_id) = (NEW.guild_id, NEW.item_id)
          AND NOT bought.draft AND bonus.amount > 0 AND wallet.balance <= 9223372036854775807 - bonus.amount
          AND NOT EXISTS (
              SELECT 1 FROM shop_items AS item
              WHERE (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number) =
                    (bonus.guild_id, bonus.collection_key, bonus.series_number)
                AND NOT item.draft AND NOT EXISTS (
                    SELECT 1 FROM shop_purchases AS purchase
                    WHERE (purchase.guild_id, purchase.member_id, purchase.item_id) =
                          (item.guild_id, NEW.member_id, item.item_id)
                )
          )
        ON CONFLICT (guild_id, member_id, series_bonus_id) WHERE series_bonus_id IS NOT NULL DO NOTHING
        RETURNING amount
    )
    UPDATE currency_balances AS wallet SET balance = wallet.balance + awarded.amount
    FROM awarded WHERE (wallet.guild_id, wallet.member_id) = (NEW.guild_id, NEW.member_id);
    RETURN NULL;
END;
$$;

CREATE TRIGGER shop_pay_series_bonus
    AFTER INSERT ON shop_purchases FOR EACH ROW
    WHEN (NOT NEW.unique_copy AND NEW.purchase_transaction_id IS NOT NULL)
    EXECUTE FUNCTION shop_pay_series_bonus();
