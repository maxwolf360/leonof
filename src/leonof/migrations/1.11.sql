ALTER TABLE showcase_settings
    ADD COLUMN emoji_text text,
    ADD CHECK (emoji_id IS NULL OR emoji_text IS NULL);
