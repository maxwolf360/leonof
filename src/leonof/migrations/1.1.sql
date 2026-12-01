CREATE TABLE shop_unique_series (
    guild_id bigint REFERENCES guilds (guild_id),
    collection_key text,
    series_number int,
    PRIMARY KEY (guild_id, collection_key, series_number)
);

ALTER TABLE shop_purchases
    ADD COLUMN unique_copy boolean NOT NULL DEFAULT false,
    ADD COLUMN purchase_transaction_id bigint REFERENCES currency_transactions (transaction_id);

CREATE UNIQUE INDEX shop_purchases_unique_copy ON shop_purchases (guild_id, item_id) WHERE unique_copy;

CREATE TABLE shop_role_updates (
    guild_id bigint REFERENCES guilds (guild_id),
    member_id bigint,
    role_id bigint,
    PRIMARY KEY (guild_id, member_id, role_id)
);

CREATE VIEW shop_purchase_receipts AS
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
) AS charge ON true;

CREATE FUNCTION shop_apply_unique_copy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- Serialize with changes to the series setting, including purchases by an older process.
    PERFORM pg_advisory_xact_lock(NEW.guild_id);
    SELECT EXISTS (
        SELECT 1 FROM shop_items AS item JOIN shop_unique_series AS series
          ON (series.guild_id, series.collection_key, series.series_number) =
             (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number)
        WHERE (item.guild_id, item.item_id) = (NEW.guild_id, NEW.item_id)
    ) INTO NEW.unique_copy;
    RETURN NEW;
END;
$$;

CREATE TRIGGER shop_purchase_unique_copy BEFORE INSERT ON shop_purchases
    FOR EACH ROW EXECUTE FUNCTION shop_apply_unique_copy();

CREATE FUNCTION shop_save_series(
    target_guild bigint, target_item bigint, old_name text, new_name text, new_series int, new_number int, make_unique boolean
) RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    old_key text := lower(replace(old_name, ' ', ''));
    new_key text := lower(replace(new_name, ' ', ''));
BEGIN
    PERFORM pg_advisory_xact_lock(target_guild);
    IF NOT EXISTS (SELECT 1 FROM shop_items WHERE guild_id = target_guild AND item_id = target_item
                   AND collection_name IS NOT DISTINCT FROM old_name) THEN
        RETURN false;
    END IF;

    IF old_key <> new_key THEN
        INSERT INTO shop_unique_series (guild_id, collection_key, series_number)
        SELECT guild_id, new_key, series_number FROM shop_unique_series
        WHERE guild_id = target_guild AND collection_key = old_key ON CONFLICT DO NOTHING;
        DELETE FROM shop_unique_series WHERE guild_id = target_guild AND collection_key = old_key;
    END IF;

    UPDATE shop_items SET collection_name = new_name,
        series_number = CASE WHEN item_id = target_item THEN new_series ELSE series_number END,
        collectible_number = CASE WHEN item_id = target_item THEN new_number ELSE collectible_number END
    WHERE guild_id = target_guild AND (item_id = target_item OR
        (new_name IS NOT NULL AND new_name <> old_name AND lower(replace(collection_name, ' ', '')) = old_key));

    IF make_unique THEN
        INSERT INTO shop_unique_series VALUES (target_guild, new_key, new_series) ON CONFLICT DO NOTHING;
    ELSIF make_unique IS FALSE THEN
        DELETE FROM shop_unique_series WHERE (guild_id, collection_key, series_number) = (target_guild, new_key, new_series);
    END IF;

    UPDATE shop_purchases AS purchase SET unique_copy = (series.guild_id IS NOT NULL)
    FROM shop_items AS item LEFT JOIN shop_unique_series AS series
      ON (series.guild_id, series.collection_key, series.series_number) =
         (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number)
    WHERE item.guild_id = target_guild AND (purchase.guild_id, purchase.item_id) = (item.guild_id, item.item_id)
      AND purchase.unique_copy <> (series.guild_id IS NOT NULL);
    RETURN true;
END;
$$;
