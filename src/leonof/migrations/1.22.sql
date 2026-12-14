ALTER TABLE currency_settings
    ADD COLUMN collectible_gloss boolean NOT NULL DEFAULT false,
    ADD COLUMN collectible_tilt_x smallint NOT NULL DEFAULT 0 CHECK (collectible_tilt_x BETWEEN -25 AND 25),
    ADD COLUMN collectible_tilt_y smallint NOT NULL DEFAULT 0 CHECK (collectible_tilt_y BETWEEN -25 AND 25);

CREATE TABLE shop_collection_effects (
    guild_id bigint REFERENCES guilds (guild_id),
    collection_key text,
    gloss boolean,
    tilt_x smallint CHECK (tilt_x BETWEEN -25 AND 25),
    tilt_y smallint CHECK (tilt_y BETWEEN -25 AND 25),
    PRIMARY KEY (guild_id, collection_key)
);

CREATE OR REPLACE FUNCTION shop_save_series(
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

        INSERT INTO shop_collection_effects (guild_id, collection_key, gloss, tilt_x, tilt_y)
        SELECT guild_id, new_key, gloss, tilt_x, tilt_y FROM shop_collection_effects
        WHERE guild_id = target_guild AND collection_key = old_key ON CONFLICT DO NOTHING;
        DELETE FROM shop_collection_effects WHERE guild_id = target_guild AND collection_key = old_key;
    ELSIF new_key IS NULL THEN
        DELETE FROM shop_collection_effects
        WHERE guild_id = target_guild AND collection_key = old_key AND NOT EXISTS (
            SELECT 1 FROM shop_items
            WHERE guild_id = target_guild AND lower(replace(collection_name, ' ', '')) = old_key
        );
    END IF;
    IF crop_artwork THEN
        INSERT INTO shop_cropped_series VALUES (target_guild, new_key, new_series) ON CONFLICT DO NOTHING;
    ELSIF crop_artwork IS FALSE THEN
        DELETE FROM shop_cropped_series WHERE (guild_id, collection_key, series_number) = (target_guild, new_key, new_series);
    END IF;
    RETURN true;
END;
$$;
