CREATE INDEX reputation_reactions_reversal
    ON reputation_reaction_history (guild_id, reacter_id, message_id, emoji, reversible_until);
