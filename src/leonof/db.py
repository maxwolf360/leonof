import psycopg

from datetime import datetime
from leonof.emojis import matching_emoji
from leonof.util import logger
from psycopg import sql
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb


class DbDashboardHelp:
    def __init__(self, db, guild_id):
        self.db = db
        self.guild_id = guild_id

    async def read(self):
        cur = await self.db.execute("SELECT body FROM dashboard_help_settings WHERE guild_id = %s", (self.guild_id,))
        row = await cur.fetchone()
        return row[0] if row else None

    async def save(self, body, *, previous):
        cur = await self.db.execute(
            """INSERT INTO dashboard_help_settings (guild_id, body) VALUES (%s, %s)
               ON CONFLICT (guild_id) DO UPDATE SET body = excluded.body
               WHERE dashboard_help_settings.body IS NOT DISTINCT FROM %s""",
            (self.guild_id, body, previous),
        )
        return cur.rowcount == 1


class DbParticipation:
    def __init__(self, db, guild_id):
        self.db = db
        self.guild_id = guild_id

    async def get(self, member_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT currency_paused, showcase_paused, currency_resumed_at, showcase_resumed_at
                   FROM guild_members WHERE (guild_id, member_id) = (%s, %s)""",
                (self.guild_id, member_id),
            )
            return await cur.fetchone() or {
                "currency_paused": False, "showcase_paused": False,
                "currency_resumed_at": None, "showcase_resumed_at": None,
            }

    async def save(self, member_id, *, currency_paused, showcase_paused):
        await self.db.execute(
            """INSERT INTO guild_members (guild_id, member_id, currency_paused, showcase_paused)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (member_id, guild_id) DO UPDATE
               SET currency_paused = excluded.currency_paused, showcase_paused = excluded.showcase_paused,
                   currency_resumed_at = CASE WHEN guild_members.currency_paused AND NOT excluded.currency_paused
                                             THEN clock_timestamp() ELSE guild_members.currency_resumed_at END,
                   showcase_resumed_at = CASE WHEN guild_members.showcase_paused AND NOT excluded.showcase_paused
                                             THEN clock_timestamp() ELSE guild_members.showcase_resumed_at END""",
            (self.guild_id, member_id, currency_paused, showcase_paused),
        )

    async def showcase_restrictions(self, since):
        cur = await self.db.execute(
            """SELECT member_id, showcase_paused, showcase_resumed_at FROM guild_members
               WHERE guild_id = %s AND (showcase_paused OR showcase_resumed_at > %s)""",
            (self.guild_id, since),
        )
        return {member: (paused, resumed) for member, paused, resumed in await cur.fetchall()}


class DbReputationPoints():
    def __init__(self, db: psycopg.AsyncConnection, guild_id: int):
        self.db = db
        self.table = "reputation_points"
        self.guild_id = guild_id

    # Create

    async def create(self, member_id):
        logger.debug(f"Creating reputation points record for member {member_id} if it doesn't already exist")
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("INSERT INTO {} (member_id, guild_id) VALUES (%s, %s) ON CONFLICT (member_id, guild_id) DO NOTHING").format(
                    sql.Identifier(self.table)
                ),
                (member_id, self.guild_id)
            )

    # Read

    async def read(self, member_id) -> DictRow | None:
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (member_id, self.guild_id)
            )
            return await cur.fetchone()

    async def read_top(self, limit):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT member_id, points_received, activity_points FROM reputation_points
                   WHERE guild_id = %s AND points_received > 0
                   ORDER BY points_received DESC, member_id LIMIT %s""",
                (self.guild_id, limit),
            )
            return await cur.fetchall()

    async def member_ids(self):
        async with self.db.cursor() as cur:
            await cur.execute("SELECT member_id FROM reputation_points WHERE guild_id = %s", (self.guild_id,))
            return [row[0] for row in await cur.fetchall()]

    # Update

    async def set(self, member_id: int, points_type: str, points_value: int):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("UPDATE {} SET {} = %s WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table),
                    sql.Identifier(points_type)
                ),
                (points_value, member_id, self.guild_id)
            )

    async def record_post_removal(self, member_id, channel_id, message_id):
        await self.db.execute(
            """INSERT INTO moderation_warned_posts (guild_id, message_id, channel_id, member_id)
               VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING""",
            (self.guild_id, message_id, channel_id, member_id),
        )

    async def post_removal(self, member_id, channel_id, message_id):
        cur = await self.db.execute(
            """SELECT reputation_removed FROM moderation_warned_posts
               WHERE (guild_id, message_id, channel_id, member_id) = (%s, %s, %s, %s)""",
            (self.guild_id, message_id, channel_id, member_id),
        )
        return await cur.fetchone()

    async def revoke_post_awards(self, member_id, message_id):
        cur = await self.db.execute(
            """WITH warning AS MATERIALIZED (
                   SELECT guild_id, message_id, member_id FROM moderation_warned_posts
                   WHERE (guild_id, message_id, member_id) = (%s, %s, %s) AND reputation_removed IS NULL
                   FOR UPDATE
               ), balance AS MATERIALIZED (
                   SELECT points.guild_id, points.member_id, COALESCE(points.points_received, 0) AS reputation,
                          points.activity_points AS activity, warning.message_id
                   FROM reputation_points AS points JOIN warning USING (guild_id, member_id)
                   FOR NO KEY UPDATE OF points
               ), reputation_awards AS (
                   DELETE FROM reputation_reaction_history AS history USING balance
                   WHERE (history.guild_id, history.author_id, history.message_id) =
                         (balance.guild_id, balance.member_id, balance.message_id) AND history.points > 0
                   RETURNING history.points
               ), activity_awards AS (
                   DELETE FROM activity_history AS history USING balance
                   WHERE (history.guild_id, history.member_id, history.message_id) =
                         (balance.guild_id, balance.member_id, balance.message_id) AND history.reaction = ''
                   RETURNING history.points
               ), removed AS (
                   SELECT guild_id, member_id,
                          LEAST(reputation, COALESCE((SELECT sum(points) FROM reputation_awards), 0)) AS reputation,
                          LEAST(activity, COALESCE((SELECT sum(points) FROM activity_awards), 0)) AS activity
                   FROM balance
               ), adjusted AS (
                   UPDATE reputation_points AS points
                   SET points_received = COALESCE(points.points_received, 0) - removed.reputation,
                       activity_points = points.activity_points - removed.activity
                   FROM removed WHERE (points.guild_id, points.member_id) = (removed.guild_id, removed.member_id)
                   RETURNING removed.reputation, removed.activity
               )
               UPDATE moderation_warned_posts AS post
               SET reputation_removed = COALESCE((SELECT reputation FROM adjusted), 0),
                   activity_removed = COALESCE((SELECT activity FROM adjusted), 0)
               FROM warning WHERE (post.guild_id, post.message_id) = (warning.guild_id, warning.message_id)
               RETURNING post.reputation_removed, post.activity_removed""",
            (self.guild_id, message_id, member_id),
        )
        return await cur.fetchone()


class DbActivityHistory:
    def __init__(self, db: psycopg.AsyncConnection, guild_id: int, member_id: int):
        self.db = db
        self.guild_id = guild_id
        self.member_id = member_id

    async def reaction_points(self, message_id: int) -> int:
        async with self.db.cursor() as cur:
            await cur.execute(
                """SELECT COALESCE(SUM(points), 0) FROM activity_history
                   WHERE guild_id = %s AND member_id = %s AND message_id = %s AND reaction <> ''""",
                (self.guild_id, self.member_id, message_id)
            )
            return (await cur.fetchone())[0]

    async def last_message_award(self) -> datetime | None:
        async with self.db.cursor() as cur:
            await cur.execute(
                """SELECT date FROM activity_history
                   WHERE guild_id = %s AND member_id = %s AND reaction = ''
                   ORDER BY date DESC LIMIT 1""",
                (self.guild_id, self.member_id)
            )
            row = await cur.fetchone()
            return row[0] if row else None

    async def award(self, message_id: int, reaction: str, points: int, date: datetime, *, media_awarded=True) -> bool:
        async with self.db.cursor() as cur:
            await cur.execute(
                """WITH award AS (
                       INSERT INTO activity_history (guild_id, member_id, message_id, reaction, points, date, media_awarded)
                       VALUES (%s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT DO NOTHING
                       RETURNING guild_id, member_id, points
                   )
                   UPDATE reputation_points AS balance
                   SET activity_points = balance.activity_points + award.points
                   FROM award
                   WHERE balance.guild_id = award.guild_id AND balance.member_id = award.member_id""",
                (self.guild_id, self.member_id, message_id, reaction, points, date, media_awarded)
            )
            return cur.rowcount == 1

    async def award_late_media(self, message_id: int, points: int) -> bool:
        async with self.db.cursor() as cur:
            await cur.execute(
                """WITH award AS (
                       UPDATE activity_history SET points = points + %s, media_awarded = true
                       WHERE guild_id = %s AND member_id = %s AND message_id = %s AND reaction = '' AND NOT media_awarded
                       RETURNING guild_id, member_id
                   )
                   UPDATE reputation_points AS balance
                   SET activity_points = balance.activity_points + %s
                   FROM award
                   WHERE balance.guild_id = award.guild_id AND balance.member_id = award.member_id""",
                (points, self.guild_id, self.member_id, message_id, points),
            )
            return cur.rowcount == 1


class DbReputationReactionHistory:
    def __init__(self, db: psycopg.AsyncConnection):
        self.db = db

    async def has_reversible_award(self, guild_id: int, reacter_id: int, message_id: int, emoji: str) -> bool:
        cur = await self.db.execute(
            """SELECT EXISTS (SELECT 1 FROM reputation_reaction_history
               WHERE guild_id = %s AND reacter_id = %s AND message_id = %s AND emoji = %s
                 AND reversible_until > now())""",
            (guild_id, reacter_id, message_id, emoji),
        )
        return (await cur.fetchone())[0]

    async def award(self, author_id: int, reacter_id: int, message_id: int, guild_id: int,
                    emoji: str, points: int, reversible_until: datetime, cap: int = 0) -> int | None:
        async with self.db.cursor() as cur:
            await cur.execute(
                """WITH amount AS (
                       SELECT GREATEST(-COALESCE(balance.points_received, 0), LEAST(
                           2147483647 - COALESCE(balance.points_received, 0),
                           CASE WHEN %(cap)s > 0 AND %(points)s > 0 THEN LEAST(%(points)s, GREATEST(0, %(cap)s - (
                               SELECT COALESCE(SUM(points), 0) FROM reputation_reaction_history
                               WHERE guild_id = %(guild)s AND author_id = %(author)s AND reacter_id = %(reacter)s
                                 AND message_id = %(message)s AND points > 0
                           ))) ELSE %(points)s END
                       )) AS points
                       FROM reputation_points AS balance
                       WHERE balance.guild_id = %(guild)s AND balance.member_id = %(author)s
                       FOR NO KEY UPDATE
                   ), award AS (
                       INSERT INTO reputation_reaction_history
                           (author_id, reacter_id, message_id, guild_id, emoji, points, date, reversible_until)
                       SELECT %(author)s, %(reacter)s, %(message)s, %(guild)s, %(emoji)s, points, now(), %(deadline)s
                       FROM amount WHERE %(deadline)s > now() AND (%(points)s <= 0 OR amount.points > 0) AND NOT EXISTS (
                           SELECT 1 FROM reputation_reaction_history
                           WHERE guild_id = %(guild)s AND author_id = %(author)s AND reacter_id = %(reacter)s
                             AND message_id = %(message)s AND emoji = %(emoji)s
                       )
                       RETURNING guild_id, author_id, points
                   )
                   UPDATE reputation_points AS balance
                   SET points_received = COALESCE(balance.points_received, 0) + award.points
                   FROM award
                   WHERE balance.guild_id = award.guild_id AND balance.member_id = award.author_id
                   RETURNING award.points""",
                {"author": author_id, "reacter": reacter_id, "message": message_id, "guild": guild_id,
                 "emoji": emoji, "points": points, "deadline": reversible_until, "cap": cap},
            )
            row = await cur.fetchone()
            return row[0] if row else None

    async def revoke(self, author_id: int, reacter_id: int, message_id: int, guild_id: int, emoji: str) -> int | None:
        async with self.db.cursor() as cur:
            await cur.execute(
                """WITH balance_before AS (
                       SELECT COALESCE(points_received, 0) AS points FROM reputation_points
                       WHERE guild_id = %(guild)s AND member_id = %(author)s FOR NO KEY UPDATE
                   ), removed AS (
                       DELETE FROM reputation_reaction_history AS history
                       USING balance_before
                       WHERE author_id = %(author)s AND reacter_id = %(reacter)s AND message_id = %(message)s
                         AND guild_id = %(guild)s AND emoji = %(emoji)s
                         AND reversible_until > now()
                       RETURNING guild_id, author_id, history.points, date, reaction_id
                   ), award AS (
                       SELECT guild_id, author_id, points FROM removed ORDER BY date DESC, reaction_id DESC LIMIT 1
                   )
                   UPDATE reputation_points AS balance
                   SET points_received = LEAST(2147483647, GREATEST(0, balance_before.points::bigint - award.points))
                   FROM award CROSS JOIN balance_before
                   WHERE balance.guild_id = award.guild_id AND balance.member_id = award.author_id
                   RETURNING balance.points_received - balance_before.points""",
                {"author": author_id, "reacter": reacter_id, "message": message_id, "guild": guild_id, "emoji": emoji},
            )
            row = await cur.fetchone()
            return row[0] if row else None


class DbReactionRolesGroups():
    def __init__(self, db: psycopg.AsyncConnection, guild_id: int):
        self.db = db
        self.table = "reaction_roles_groups"
        self.guild_id = guild_id

    # Create

    async def create(self, name, group_type, remove_on_unreact, message_id, channel_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("INSERT INTO {} (group_name, group_type, remove_on_unreact, message_id, channel_id, guild_id) VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (group_name, guild_id) DO NOTHING").format(
                    sql.Identifier(self.table)
                ),
                (name, group_type, remove_on_unreact, message_id, channel_id, self.guild_id)
            )
            return cur.rowcount == 1

    # Read

    async def read(self, name) -> DictRow | None:
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE group_name = %s and guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (name, self.guild_id)
            )
            return await cur.fetchone()

    async def read_all(self):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT * FROM reaction_roles_groups WHERE guild_id = %s ORDER BY group_name",
                (self.guild_id,)
            )
            return await cur.fetchall()

    async def read_by_message_id(self, message_id, emoji):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT * FROM reaction_roles_groups WHERE message_id = %s AND guild_id = %s ORDER BY group_id",
                (message_id, self.guild_id),
            )
            groups = await cur.fetchall()
        for group in groups:
            if emoji in group["reactions"]:
                return group, emoji
        for group in groups:
            if match := matching_emoji(emoji, group["reactions"]):
                return group, match
        return None

    # Update

    async def set_options(self, name, group_type, remove_on_unreact):
        async with self.db.cursor() as cur:
            await cur.execute(
                """UPDATE reaction_roles_groups SET group_type = %s, remove_on_unreact = %s
                   WHERE group_name = %s AND guild_id = %s""",
                (group_type, remove_on_unreact, name, self.guild_id)
            )

    async def set_reactions(self, name, reactions: dict[str, int]):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL( "UPDATE {} SET reactions = %s WHERE group_name = %s and guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (Jsonb(reactions), name, self.guild_id)
            )

    # Delete

    async def remove(self, name):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("DELETE FROM {} WHERE group_name = %s and guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (name, self.guild_id)
            )
