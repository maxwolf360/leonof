ALTER TABLE shop_items
    ADD COLUMN horizontal_alignment text NOT NULL DEFAULT 'center'
        CHECK (horizontal_alignment IN ('left', 'center', 'right')),
    ADD COLUMN vertical_alignment text NOT NULL DEFAULT 'center'
        CHECK (vertical_alignment IN ('top', 'center', 'bottom'));

CREATE TABLE shop_cropped_series (
    guild_id bigint REFERENCES guilds (guild_id),
    collection_key text,
    series_number int,
    PRIMARY KEY (guild_id, collection_key, series_number)
);

CREATE FUNCTION shop_save_series(
    target_guild bigint, target_item bigint, old_name text, new_name text,
    new_series int, new_number int, make_unique boolean, crop_artwork boolean
) RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    old_key text := lower(replace(old_name, ' ', ''));
    new_key text := lower(replace(new_name, ' ', ''));
BEGIN
    IF NOT shop_save_series(target_guild, target_item, old_name, new_name, new_series, new_number, make_unique) THEN
        RETURN false;
    END IF;

    IF old_key <> new_key THEN
        INSERT INTO shop_cropped_series (guild_id, collection_key, series_number)
        SELECT guild_id, new_key, series_number FROM shop_cropped_series
        WHERE guild_id = target_guild AND collection_key = old_key ON CONFLICT DO NOTHING;
        DELETE FROM shop_cropped_series WHERE guild_id = target_guild AND collection_key = old_key;
    END IF;
    IF crop_artwork THEN
        INSERT INTO shop_cropped_series VALUES (target_guild, new_key, new_series) ON CONFLICT DO NOTHING;
    ELSIF crop_artwork IS FALSE THEN
        DELETE FROM shop_cropped_series WHERE (guild_id, collection_key, series_number) = (target_guild, new_key, new_series);
    END IF;
    RETURN true;
END;
$$;

CREATE FUNCTION shop_import_draft(
    target_guild bigint, name text, series int, number int, unique_series boolean,
    item_title text, item_description text, artwork_url text, item_price int, horizontal text, vertical text
) RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
    IF NOT shop_import_draft(
        target_guild, name, series, number, unique_series, item_title, item_description, artwork_url, item_price
    ) THEN
        RETURN false;
    END IF;
    UPDATE shop_items SET horizontal_alignment = horizontal, vertical_alignment = vertical
    WHERE guild_id = target_guild AND lower(replace(collection_name, ' ', '')) = lower(replace(name, ' ', ''))
      AND series_number = series AND collectible_number = number;
    RETURN true;
END;
$$;
