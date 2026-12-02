-- Older message awards may already include the media bonus.
ALTER TABLE activity_history ADD COLUMN media_awarded boolean NOT NULL DEFAULT true;
