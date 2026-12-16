CREATE OR REPLACE FUNCTION record_battle_vote(
    target_guild bigint, target_battle bigint, target_message bigint, voter bigint, vote_choice smallint
) RETURNS text LANGUAGE plpgsql AS $$
DECLARE
    round battles%ROWTYPE;
    prior_choice smallint;
BEGIN
    SELECT * INTO round FROM battles
    WHERE (guild_id, battle_id) = (target_guild, target_battle) FOR UPDATE;
    IF NOT FOUND OR round.message_id IS DISTINCT FROM target_message OR vote_choice IS NULL
        OR vote_choice NOT IN (0, 1, 2) THEN
        RETURN 'unavailable';
    END IF;
    IF round.closed_at IS NOT NULL OR clock_timestamp() >= round.ends_at THEN
        RETURN 'closed';
    END IF;
    IF NOT round.is_test AND voter IN (round.first_member_id, round.second_member_id) THEN
        RETURN 'entrant';
    END IF;

    IF vote_choice = 0 THEN
        DELETE FROM battle_votes WHERE (guild_id, battle_id, voter_id) = (target_guild, target_battle, voter);
        RETURN CASE WHEN FOUND THEN 'removed' ELSE 'no_vote' END;
    END IF;

    SELECT choice INTO prior_choice FROM battle_votes
    WHERE (guild_id, battle_id, voter_id) = (target_guild, target_battle, voter);
    IF prior_choice = vote_choice THEN
        RETURN 'already_voted';
    END IF;

    INSERT INTO battle_votes (guild_id, battle_id, voter_id, choice)
    VALUES (target_guild, target_battle, voter, vote_choice)
    ON CONFLICT (guild_id, battle_id, voter_id) DO UPDATE SET choice = EXCLUDED.choice;
    RETURN CASE WHEN prior_choice IS NULL THEN 'recorded' ELSE 'changed' END;
END;
$$;
