CREATE INDEX battles_first_member_history ON battles (guild_id, first_member_id, battle_id DESC)
    WHERE NOT is_test AND message_id IS NOT NULL;

CREATE INDEX battles_second_member_history ON battles (guild_id, second_member_id, battle_id DESC)
    WHERE NOT is_test AND message_id IS NOT NULL;

CREATE INDEX battles_member_pair_history
    ON battles (guild_id, least(first_member_id, second_member_id), greatest(first_member_id, second_member_id),
                battle_id DESC)
    WHERE NOT is_test AND message_id IS NOT NULL;

CREATE INDEX battles_first_item_history
    ON battles (guild_id, ((first_item->>'item_id')::bigint), ((second_item->>'item_id')::bigint))
    WHERE NOT is_test AND message_id IS NOT NULL;

CREATE INDEX battles_second_item_history ON battles (guild_id, ((second_item->>'item_id')::bigint))
    WHERE NOT is_test AND message_id IS NOT NULL;
