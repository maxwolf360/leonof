ALTER TABLE moderation_settings
    ADD COLUMN allow_discord_media_links boolean NOT NULL DEFAULT true;
