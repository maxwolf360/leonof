ALTER TABLE showcase_settings
    ADD COLUMN round_weekday smallint CHECK (round_weekday BETWEEN 0 AND 6),
    ALTER COLUMN round_days SET DEFAULT 7;

ALTER TABLE showcase_settings ALTER COLUMN round_weekday SET DEFAULT 0;
