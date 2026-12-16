CREATE TABLE moderation_warned_posts (
    guild_id bigint NOT NULL REFERENCES guilds (guild_id),
    message_id bigint NOT NULL,
    channel_id bigint NOT NULL,
    member_id bigint NOT NULL,
    reputation_removed int CHECK (reputation_removed >= 0),
    activity_removed int CHECK (activity_removed >= 0),
    PRIMARY KEY (guild_id, message_id),
    CHECK ((reputation_removed IS NULL) = (activity_removed IS NULL))
);
