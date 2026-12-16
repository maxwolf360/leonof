ALTER TABLE showcase_settings
    ADD COLUMN announce_in_source boolean NOT NULL DEFAULT false CHECK (NOT announce_in_source OR winner_per_channel);

ALTER TABLE showcase_winners
    ADD COLUMN announce_in_source boolean NOT NULL DEFAULT false CHECK (NOT announce_in_source OR winner_per_channel);
