ALTER TABLE currency_transactions
    ADD COLUMN adjustment_id bigint,
    DROP CONSTRAINT currency_transactions_kind_check,
    ADD CONSTRAINT currency_transactions_kind_check
        CHECK (kind IN ('payday', 'reputation', 'activity', 'purchase', 'gift', 'adjustment')),
    ADD CONSTRAINT currency_transactions_adjustment_id_check
        CHECK ((kind = 'adjustment') = (adjustment_id IS NOT NULL));

CREATE UNIQUE INDEX currency_transactions_adjustment_id
    ON currency_transactions (adjustment_id) WHERE adjustment_id IS NOT NULL;
