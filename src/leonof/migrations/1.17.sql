ALTER TABLE currency_settings
    ADD COLUMN payday_activity_threshold int NOT NULL DEFAULT 0 CHECK (payday_activity_threshold >= 0);
