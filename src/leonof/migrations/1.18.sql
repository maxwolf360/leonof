ALTER TABLE showcase_settings
    ADD COLUMN currency_award int NOT NULL DEFAULT 0 CHECK (currency_award >= 0);

ALTER TABLE showcase_winners
    ADD COLUMN currency_award int NOT NULL DEFAULT 0 CHECK (currency_award >= 0);

ALTER TABLE currency_transactions
    DROP CONSTRAINT currency_transactions_kind_check,
    ADD CONSTRAINT currency_transactions_kind_check
        CHECK (kind IN ('payday', 'reputation', 'activity', 'purchase', 'gift', 'adjustment', 'showcase'));
