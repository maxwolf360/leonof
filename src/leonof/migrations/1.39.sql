ALTER TABLE battles_settings ADD COLUMN start_time time NOT NULL DEFAULT '00:00';

CREATE FUNCTION battle_start_at(earliest timestamptz, start_time time) RETURNS timestamptz
LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT (
        (earliest AT TIME ZONE 'UTC')::date + start_time
        + CASE WHEN (earliest AT TIME ZONE 'UTC')::time > start_time THEN interval '1 day' ELSE interval '0' END
    ) AT TIME ZONE 'UTC';
$$;
