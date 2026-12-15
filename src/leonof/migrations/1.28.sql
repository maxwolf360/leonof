ALTER TABLE currency_transactions ADD COLUMN deleted_item_title text;

CREATE INDEX shop_purchases_item ON shop_purchases (guild_id, item_id);
CREATE INDEX currency_transactions_item ON currency_transactions (guild_id, item_id) WHERE item_id IS NOT NULL;

CREATE FUNCTION shop_delete_unowned_item(target_guild bigint, target_item bigint) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    collectible shop_items%ROWTYPE;
    collection text;
BEGIN
    SELECT * INTO collectible FROM shop_items
    WHERE (guild_id, item_id) = (target_guild, target_item) FOR UPDATE;
    IF NOT FOUND OR EXISTS (
        SELECT 1 FROM shop_purchases WHERE (guild_id, item_id) = (target_guild, target_item)
    ) THEN
        RETURN NULL;
    END IF;

    UPDATE currency_transactions SET item_id = NULL, deleted_item_title = collectible.title
    WHERE (guild_id, item_id) = (target_guild, target_item);
    DELETE FROM shop_items WHERE (guild_id, item_id) = (target_guild, target_item);

    IF collectible.collection_name IS NOT NULL THEN
        collection := lower(replace(collectible.collection_name, ' ', ''));
        IF NOT EXISTS (
            SELECT 1 FROM shop_items WHERE guild_id = target_guild
              AND lower(replace(collection_name, ' ', '')) = collection AND series_number = collectible.series_number
        ) THEN
            DELETE FROM shop_series_roles WHERE (guild_id, collection_key, series_number) =
                (target_guild, collection, collectible.series_number);
            DELETE FROM shop_unique_series WHERE (guild_id, collection_key, series_number) =
                (target_guild, collection, collectible.series_number);
            DELETE FROM shop_cropped_series WHERE (guild_id, collection_key, series_number) =
                (target_guild, collection, collectible.series_number);
        ELSIF NOT collectible.draft THEN
            INSERT INTO shop_role_updates (guild_id, member_id, role_id)
            SELECT award.guild_id, purchase.member_id, award.role_id
            FROM shop_series_roles AS award
            JOIN shop_items AS item ON (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number)
                                     = (award.guild_id, award.collection_key, award.series_number)
            JOIN shop_purchases AS purchase ON (purchase.guild_id, purchase.item_id) = (item.guild_id, item.item_id)
            WHERE (award.guild_id, award.collection_key, award.series_number) =
                  (target_guild, collection, collectible.series_number) AND NOT item.draft
            ON CONFLICT DO NOTHING;
        END IF;
        DELETE FROM shop_collection_effects
        WHERE (guild_id, collection_key) = (target_guild, collection) AND NOT EXISTS (
            SELECT 1 FROM shop_items WHERE guild_id = target_guild
              AND lower(replace(collection_name, ' ', '')) = collection
        );
    END IF;
    RETURN collectible.title;
END;
$$;
