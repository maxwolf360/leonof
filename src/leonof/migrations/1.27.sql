CREATE FUNCTION shop_skip_unique_series_award() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(NEW.guild_id);
    IF EXISTS (
        SELECT 1 FROM shop_unique_series AS series
        WHERE (series.guild_id, series.collection_key, series.series_number) =
              (NEW.guild_id, NEW.collection_key, NEW.series_number)
    ) THEN
        RETURN NULL;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER shop_skip_unique_series_award
    BEFORE INSERT OR UPDATE ON shop_series_roles
    FOR EACH ROW EXECUTE FUNCTION shop_skip_unique_series_award();

CREATE FUNCTION shop_clear_unique_series_award() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(NEW.guild_id);
    DELETE FROM shop_series_roles AS award
    WHERE (award.guild_id, award.collection_key, award.series_number) =
          (NEW.guild_id, NEW.collection_key, NEW.series_number);
    RETURN NULL;
END;
$$;

CREATE TRIGGER shop_clear_unique_series_award
    AFTER INSERT OR UPDATE ON shop_unique_series
    FOR EACH ROW EXECUTE FUNCTION shop_clear_unique_series_award();

DELETE FROM shop_series_roles AS award USING shop_unique_series AS series
WHERE (award.guild_id, award.collection_key, award.series_number) =
      (series.guild_id, series.collection_key, series.series_number);
