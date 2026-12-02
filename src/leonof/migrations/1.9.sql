ALTER TABLE showcase_settings ADD COLUMN winner_per_channel boolean NOT NULL DEFAULT false;

ALTER TABLE showcase_winners
    ADD COLUMN winner_per_channel boolean NOT NULL DEFAULT false,
    DROP CONSTRAINT showcase_winners_pkey,
    ADD PRIMARY KEY (guild_id, round_end, source_id);
