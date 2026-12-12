ALTER TABLE showcase_settings
    ADD COLUMN reminders jsonb NOT NULL DEFAULT '{}',
    ADD COLUMN reminder_rounds jsonb NOT NULL DEFAULT '{}';

CREATE VIEW showcase_reminders_due AS
SELECT showcase.guild_id, reminder.scope, showcase.ends_at,
       CASE WHEN reminder.scope = 'overall' THEN showcase.destination_id ELSE reminder.scope::bigint END AS channel_id,
       (reminder.settings ->> 'role_id')::bigint AS role_id, showcase.emoji_id, showcase.emoji_text, showcase.source_channels
FROM showcase_settings AS showcase
JOIN scheduled_messages_settings AS scheduler USING (guild_id)
CROSS JOIN LATERAL jsonb_each(showcase.reminders) AS reminder(scope, settings)
CROSS JOIN LATERAL (VALUES (showcase.ends_at - make_interval(hours => (reminder.settings ->> 'hours')::int))) AS send(at)
WHERE showcase.enabled AND scheduler.enabled AND showcase.ends_at > now() AND send.at <= now()
  AND send.at >= showcase.starts_at AND (scheduler.enabled_since IS NULL OR send.at >= scheduler.enabled_since)
  AND CASE WHEN reminder.scope = 'overall' THEN NOT showcase.winner_per_channel
           ELSE showcase.winner_per_channel AND reminder.scope::bigint = ANY(showcase.source_channels) END
  AND showcase.ends_at IS DISTINCT FROM (showcase.reminder_rounds ->> reminder.scope)::timestamptz;
