ALTER TABLE currency_transactions
    ADD COLUMN timed_bonus_reverted_at timestamptz,
    ADD COLUMN timed_bonus_claim_id bigint REFERENCES currency_transactions (transaction_id),
    ADD CHECK (timed_bonus_reverted_at IS NULL OR timed_bonus_id IS NOT NULL),
    ADD CHECK (
        (kind = 'timed_bonus_reversal') = (timed_bonus_claim_id IS NOT NULL)
        AND (timed_bonus_claim_id IS NULL OR amount < 0)
    ),
    DROP CONSTRAINT currency_transactions_kind_check,
    ADD CONSTRAINT currency_transactions_kind_check CHECK (
        kind IN ('payday', 'reputation', 'activity', 'purchase', 'gift', 'adjustment', 'showcase',
                 'series_bonus', 'battle_prize', 'prompt_participation', 'prompt_prize', 'timed_bonus',
                 'timed_bonus_reversal')
    );

DROP INDEX currency_transactions_timed_bonus;
CREATE UNIQUE INDEX currency_transactions_timed_bonus
    ON currency_transactions (guild_id, timed_bonus_id, member_id)
    WHERE timed_bonus_id IS NOT NULL AND timed_bonus_reverted_at IS NULL;

CREATE UNIQUE INDEX currency_transactions_timed_bonus_reversal
    ON currency_transactions (timed_bonus_claim_id) WHERE timed_bonus_claim_id IS NOT NULL;
