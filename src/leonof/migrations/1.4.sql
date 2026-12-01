ALTER TABLE currency_transactions
    ADD COLUMN gift_id uuid,
    DROP CONSTRAINT currency_transactions_kind_check,
    ADD CONSTRAINT currency_transactions_kind_check CHECK (kind IN ('payday', 'reputation', 'activity', 'purchase', 'gift')),
    ADD CONSTRAINT currency_transactions_gift_id_check CHECK ((kind = 'gift') = (gift_id IS NOT NULL));

CREATE UNIQUE INDEX currency_transactions_gift_direction
    ON currency_transactions (guild_id, gift_id, (amount > 0)) WHERE gift_id IS NOT NULL;
