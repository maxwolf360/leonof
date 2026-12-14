ALTER TABLE currency_settings ALTER COLUMN collectible_gloss DROP DEFAULT;

ALTER TABLE currency_settings
    ALTER COLUMN collectible_gloss TYPE smallint USING (CASE WHEN collectible_gloss THEN 100 ELSE 0 END),
    ALTER COLUMN collectible_gloss SET DEFAULT 0,
    ADD CHECK (collectible_gloss BETWEEN 0 AND 100),
    DROP COLUMN collectible_diffuse_shadow,
    ADD COLUMN collectible_drop_shadow boolean NOT NULL DEFAULT true;

ALTER TABLE shop_collection_effects
    ALTER COLUMN gloss TYPE smallint USING (CASE WHEN gloss THEN 100 WHEN NOT gloss THEN 0 END),
    ADD CHECK (gloss BETWEEN 0 AND 100),
    DROP COLUMN diffuse_shadow,
    ADD COLUMN drop_shadow boolean;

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

        INSERT INTO shop_collection_effects (guild_id, collection_key, gloss, tilt_x, tilt_y, drop_shadow, rotation)
        SELECT guild_id, new_key, gloss, tilt_x, tilt_y, drop_shadow, rotation FROM shop_collection_effects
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
