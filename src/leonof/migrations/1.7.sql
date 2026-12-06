CREATE FUNCTION shop_import_draft(
    target_guild bigint, name text, series int, number int, unique_series boolean,
    item_title text, item_description text, artwork_url text, item_price int
) RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    key text := lower(replace(name, ' ', ''));
    already_unique boolean;
BEGIN
    PERFORM pg_advisory_xact_lock(target_guild);
    SELECT EXISTS (
        SELECT 1 FROM shop_unique_series
        WHERE (guild_id, collection_key, series_number) = (target_guild, key, series)
    ) INTO already_unique;
    IF already_unique <> unique_series AND (already_unique OR EXISTS (
        SELECT 1 FROM shop_items WHERE guild_id = target_guild AND series_number = series
          AND lower(replace(collection_name, ' ', '')) = key
    )) THEN
        RETURN false;
    END IF;

    INSERT INTO shop_items (guild_id, collection_name, series_number, collectible_number, title, description, image, price)
    VALUES (target_guild, name, series, number, item_title, item_description, artwork_url, item_price);
    IF unique_series AND NOT already_unique THEN
        INSERT INTO shop_unique_series VALUES (target_guild, key, series);
    END IF;
    RETURN true;
END;
$$;
