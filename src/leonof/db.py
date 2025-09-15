import psycopg

from datetime import datetime, timezone
from leonof.util import logger
from psycopg import sql
from psycopg.rows import DictRow, dict_row
from psycopg.types.json import Jsonb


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

    async def read_top_25(self):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE guild_id = %s AND points_received > 0 ORDER BY points_received DESC LIMIT 25").format(
                    sql.Identifier(self.table)
                ),
                (self.guild_id,)
            )
            return await cur.fetchall()

    # Update

    async def add(self, member_id: int, points_type: str, points_to_add: int):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("UPDATE {} SET {} = {} + %s WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table),
                    sql.Identifier(points_type),
                    sql.Identifier(points_type)
                ),
                (points_to_add, member_id, self.guild_id)
            )

    async def subtract(self, member_id: int, points_type: str, points_to_add: int):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("UPDATE {} SET {} = {} - %s WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table),
                    sql.Identifier(points_type),
                    sql.Identifier(points_type)
                ),
                (points_to_add, member_id, self.guild_id)
            )

    async def set(self, member_id: int, points_type: str, points_value: int):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("UPDATE {} SET {} = %s WHERE member_id = %s and guild_id = %s").format(
                    sql.Identifier(self.table),
                    sql.Identifier(points_type)
                ),
                (points_value, member_id, self.guild_id)
            )


class DbReputationReactionHistory():
    def __init__(self, db: psycopg.AsyncConnection):
        self.db = db
        self.table = "reputation_reaction_history"

    async def create(self, author_id: int, reacter_id: int, message_id: int, guild_id: int, emoji: str, points: int):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("INSERT INTO {} (author_id, reacter_id, message_id, guild_id, emoji, points, date) VALUES (%s, %s, %s, %s, %s, %s, %s)").format(
                    sql.Identifier(self.table)
                ),
                (author_id, reacter_id, message_id, guild_id, emoji, points, datetime.now(tz=timezone.utc))
            )

    async def read(self, author_id: int, reacter_id: int, message_id: int, guild_id: int, emoji: str) -> DictRow | None:
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE author_id = %s AND reacter_id = %s AND message_id = %s AND guild_id = %s AND emoji = %s ORDER BY date DESC LIMIT 1").format(
                    sql.Identifier(self.table)
                ),
                (author_id, reacter_id, message_id, guild_id, emoji)
            )
            return await cur.fetchone()

    async def delete(self, author_id: int, reacter_id: int, message_id: int, guild_id: int, emoji: str):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("DELETE FROM {} WHERE author_id = %s AND reacter_id = %s AND message_id = %s AND guild_id = %s AND emoji = %s").format(
                    sql.Identifier(self.table)
                ),
                (author_id, reacter_id, message_id, guild_id, emoji)
            )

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

    async def read_by_message_id(self, message_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql.SQL("SELECT * FROM {} WHERE message_id = %s AND guild_id = %s").format(
                    sql.Identifier(self.table)
                ),
                (message_id, self.guild_id)
            )
            return await cur.fetchone()

    # Update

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
