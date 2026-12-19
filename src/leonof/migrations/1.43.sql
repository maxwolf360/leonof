ALTER TABLE battles_settings
    ADD COLUMN start_days integer[] NOT NULL DEFAULT '{1,2,3,4,5,6,7}'
    CHECK (cardinality(start_days) BETWEEN 1 AND 7 AND start_days <@ ARRAY[1,2,3,4,5,6,7]);

CREATE FUNCTION battle_start_at(earliest timestamptz, start_time time, allowed_days integer[], reference_at timestamptz)
RETURNS timestamptz LANGUAGE sql IMMUTABLE STRICT AS $$
    SELECT CASE WHEN ARRAY[1,2,3,4,5,6,7] <@ allowed_days THEN battle_start_at(earliest, start_time)
    ELSE (
        -- A missed slot cannot trigger a draw on an excluded day or before today's start time.
        SELECT min(candidate.at_utc) AT TIME ZONE 'UTC'
        FROM generate_series(0, 6) AS days(offset_days)
        CROSS JOIN LATERAL (
            SELECT (battle_start_at(greatest(earliest, date_trunc('day', reference_at, 'UTC')), start_time)
                    AT TIME ZONE 'UTC') + days.offset_days * interval '1 day' AS at_utc
        ) AS candidate
        WHERE extract(isodow FROM candidate.at_utc) = ANY(allowed_days)
    ) END;
$$;
