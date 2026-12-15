CREATE TABLE shop_series_roles (
    guild_id bigint REFERENCES guilds (guild_id),
    collection_key text,
    series_number int CHECK (series_number > 0),
    role_id bigint NOT NULL,
    PRIMARY KEY (guild_id, collection_key, series_number)
);

CREATE FUNCTION shop_queue_series_roles_on_purchase() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO shop_role_updates (guild_id, member_id, role_id)
    SELECT purchase.guild_id, purchase.member_id, award.role_id
    FROM (VALUES (OLD.guild_id, OLD.member_id, OLD.item_id), (NEW.guild_id, NEW.member_id, NEW.item_id))
        AS purchase(guild_id, member_id, item_id)
    JOIN shop_items AS item USING (guild_id, item_id)
    JOIN shop_series_roles AS award
      ON (award.guild_id, award.collection_key, award.series_number) =
         (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number)
    WHERE NOT item.draft
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$$;

CREATE TRIGGER shop_queue_series_roles_on_purchase
    AFTER INSERT OR UPDATE OF member_id OR DELETE ON shop_purchases
    FOR EACH ROW EXECUTE FUNCTION shop_queue_series_roles_on_purchase();

CREATE FUNCTION shop_queue_series_roles_on_item_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO shop_role_updates (guild_id, member_id, role_id)
    SELECT award.guild_id, purchase.member_id, award.role_id
    FROM (VALUES (lower(replace(OLD.collection_name, ' ', '')), OLD.series_number, OLD.draft),
                 (lower(replace(NEW.collection_name, ' ', '')), NEW.series_number, NEW.draft))
        AS changed(collection_key, series_number, draft)
    JOIN shop_series_roles AS award USING (collection_key, series_number)
    JOIN shop_items AS item ON item.guild_id = award.guild_id AND (
        item.item_id = NEW.item_id OR (NOT item.draft AND
            (lower(replace(item.collection_name, ' ', '')), item.series_number) =
            (award.collection_key, award.series_number))
    )
    JOIN shop_purchases AS purchase ON (purchase.guild_id, purchase.item_id) = (item.guild_id, item.item_id)
    WHERE award.guild_id = NEW.guild_id AND NOT changed.draft
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$$;

CREATE TRIGGER shop_queue_series_roles_on_item_change
    AFTER UPDATE OF collection_name, series_number, draft ON shop_items
    FOR EACH ROW
    WHEN ((OLD.collection_name, OLD.series_number, OLD.draft) IS DISTINCT FROM
          (NEW.collection_name, NEW.series_number, NEW.draft))
    EXECUTE FUNCTION shop_queue_series_roles_on_item_change();

CREATE FUNCTION shop_queue_series_roles_on_award_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO shop_role_updates (guild_id, member_id, role_id)
    SELECT award.guild_id, purchase.member_id, award.role_id
    FROM (VALUES (OLD.guild_id, OLD.collection_key, OLD.series_number, OLD.role_id),
                 (NEW.guild_id, NEW.collection_key, NEW.series_number, NEW.role_id))
        AS award(guild_id, collection_key, series_number, role_id)
    JOIN shop_items AS item
      ON (award.guild_id, award.collection_key, award.series_number) =
         (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number)
    JOIN shop_purchases AS purchase ON (purchase.guild_id, purchase.item_id) = (item.guild_id, item.item_id)
    WHERE NOT item.draft
    ON CONFLICT DO NOTHING;
    RETURN NULL;
END;
$$;

CREATE TRIGGER shop_queue_series_roles_on_award_change
    AFTER INSERT OR UPDATE OR DELETE ON shop_series_roles
    FOR EACH ROW EXECUTE FUNCTION shop_queue_series_roles_on_award_change();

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

        INSERT INTO shop_series_roles (guild_id, collection_key, series_number, role_id)
        SELECT guild_id, new_key, series_number, role_id FROM shop_series_roles
        WHERE guild_id = target_guild AND collection_key = old_key ON CONFLICT DO NOTHING;
    ELSIF new_key IS NULL THEN
        DELETE FROM shop_collection_effects
        WHERE guild_id = target_guild AND collection_key = old_key AND NOT EXISTS (
            SELECT 1 FROM shop_items
            WHERE guild_id = target_guild AND lower(replace(collection_name, ' ', '')) = old_key
        );
    END IF;
    DELETE FROM shop_series_roles AS award
    WHERE award.guild_id = target_guild AND award.collection_key IN (old_key, new_key)
      AND NOT EXISTS (
        SELECT 1 FROM shop_items AS item WHERE item.guild_id = target_guild
          AND (lower(replace(item.collection_name, ' ', '')), item.series_number) =
              (award.collection_key, award.series_number)
      );
    IF crop_artwork THEN
        INSERT INTO shop_cropped_series VALUES (target_guild, new_key, new_series) ON CONFLICT DO NOTHING;
    ELSIF crop_artwork IS FALSE THEN
        DELETE FROM shop_cropped_series WHERE (guild_id, collection_key, series_number) = (target_guild, new_key, new_series);
    END IF;
    RETURN true;
END;
$$;
