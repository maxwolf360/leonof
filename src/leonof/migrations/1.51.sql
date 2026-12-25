ALTER TABLE currency_transactions
    ADD COLUMN payday_claim_id bigint REFERENCES currency_transactions (transaction_id),
    ADD CHECK ((kind = 'payday_reversal') = (payday_claim_id IS NOT NULL) AND (payday_claim_id IS NULL OR amount < 0)),
    DROP CONSTRAINT currency_transactions_kind_check,
    ADD CONSTRAINT currency_transactions_kind_check CHECK (
        kind IN ('payday', 'reputation', 'activity', 'purchase', 'gift', 'adjustment', 'showcase',
                 'series_bonus', 'battle_prize', 'prompt_participation', 'prompt_prize', 'timed_bonus',
                 'timed_bonus_reversal', 'payday_reversal')
    );

CREATE UNIQUE INDEX currency_transactions_payday_reversal
    ON currency_transactions (payday_claim_id) WHERE payday_claim_id IS NOT NULL;
