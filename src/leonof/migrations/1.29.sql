CREATE FUNCTION shop_shift_collectible_numbers() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    collection text := lower(replace(OLD.collection_name, ' ', ''));
    next_item bigint;
BEGIN
    -- Move one item at a time into the gap to satisfy the unique collectible ID index.
    FOR next_item IN
        SELECT item_id FROM shop_items
        WHERE guild_id = OLD.guild_id AND lower(replace(collection_name, ' ', '')) = collection
          AND series_number = OLD.series_number AND collectible_number > OLD.collectible_number
        ORDER BY collectible_number
        FOR NO KEY UPDATE
    LOOP
        UPDATE shop_items SET collectible_number = collectible_number - 1
        WHERE (guild_id, item_id) = (OLD.guild_id, next_item);
    END LOOP;
    RETURN NULL;
END;
$$;

CREATE TRIGGER shop_shift_collectible_numbers
    AFTER DELETE ON shop_items
    FOR EACH ROW WHEN (OLD.collection_name IS NOT NULL)
    EXECUTE FUNCTION shop_shift_collectible_numbers();
