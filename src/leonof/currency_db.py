from psycopg import sql
from psycopg.rows import dict_row


POINT_COLUMNS = {"reputation": "points_received", "activity": "activity_points"}


class DbCurrency:
    def __init__(self, db, guild_id):
        self.db = db
        self.guild_id = guild_id

    async def create_wallet(self, member_id):
        await self.db.execute(
            """INSERT INTO currency_balances (guild_id, member_id)
               VALUES (%s, %s) ON CONFLICT DO NOTHING""",
            (self.guild_id, member_id),
        )

    async def wallet(self, member_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT balance, last_payday FROM currency_balances WHERE guild_id = %s AND member_id = %s",
                (self.guild_id, member_id),
            )
            return await cur.fetchone() or {"balance": 0, "last_payday": None}

    async def history(self, member_id, before=None):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT entry.*, item.title FROM currency_transactions AS entry
                   LEFT JOIN shop_items AS item ON (entry.guild_id, entry.item_id) = (item.guild_id, item.item_id)
                   WHERE entry.guild_id = %s AND entry.member_id = %s AND (%s::bigint IS NULL OR entry.transaction_id < %s)
                   ORDER BY entry.transaction_id DESC LIMIT 16""",
                (self.guild_id, member_id, before, before),
            )
            return await cur.fetchall()

    async def payday(self, member_id, reset_hour, time_zone, starts_at, ends_at):
        cur = await self.db.execute(
            """WITH paid AS (
                   UPDATE currency_balances AS wallet
                   SET balance = wallet.balance + settings.payday_amount, last_payday = now()
                   FROM currency_settings AS settings
                   WHERE wallet.guild_id = %s AND wallet.member_id = %s AND settings.guild_id = wallet.guild_id
                     AND settings.enabled AND settings.payday_amount > 0
                     AND settings.payday_reset_hour = %s AND settings.payday_time_zone = %s
                     AND now() >= %s AND now() < %s
                     AND (wallet.last_payday IS NULL OR wallet.last_payday < %s)
                   RETURNING wallet.guild_id, wallet.member_id, settings.payday_amount
               )
               INSERT INTO currency_transactions (guild_id, member_id, amount, kind)
               SELECT guild_id, member_id, payday_amount, 'payday' FROM paid RETURNING amount""",
            (self.guild_id, member_id, reset_hour, time_zone, starts_at, ends_at, starts_at),
        )
        row = await cur.fetchone()
        return row[0] if row else None

    async def pending_reputation(self, member_id):
        cur = await self.db.execute(
            """SELECT COALESCE(SUM(points), 0) FROM reputation_reaction_history
               WHERE guild_id = %s AND author_id = %s AND points > 0 AND reversible_until > now()""",
            (self.guild_id, member_id),
        )
        return (await cur.fetchone())[0]

    async def exchange(self, member_id, source, points, units, rate, exchange_id):
        column = sql.Identifier(POINT_COLUMNS[source])
        cur = await self.db.execute(
            sql.SQL("""WITH debited AS (
                           UPDATE reputation_points
                           SET {column} = {column} - %s
                           WHERE guild_id = %s AND member_id = %s
                             AND {column} >= %s + CASE WHEN %s = 'reputation' THEN (
                                 SELECT COALESCE(SUM(points), 0) FROM reputation_reaction_history
                                 WHERE guild_id = %s AND author_id = %s AND points > 0 AND reversible_until > now()
                             ) ELSE 0 END
                             AND EXISTS (
                                 SELECT 1 FROM currency_settings AS settings
                                 JOIN currency_balances AS wallet ON wallet.guild_id = settings.guild_id
                                 WHERE settings.guild_id = %s AND enabled AND points_per_currency = %s
                                   AND wallet.member_id = %s
                             )
                             AND NOT EXISTS (SELECT 1 FROM currency_transactions WHERE exchange_id = %s)
                           RETURNING guild_id, member_id
                       ), credited AS (
                           UPDATE currency_balances AS wallet SET balance = wallet.balance + %s
                           FROM debited WHERE (wallet.guild_id, wallet.member_id) = (debited.guild_id, debited.member_id)
                           RETURNING wallet.guild_id, wallet.member_id
                       )
                       INSERT INTO currency_transactions (guild_id, member_id, amount, kind, points_spent, exchange_id)
                       SELECT guild_id, member_id, %s, %s, %s, %s FROM credited""").format(column=column),
            (points, self.guild_id, member_id, points, source, self.guild_id, member_id, self.guild_id,
             rate, member_id, exchange_id, units, units, source, points, exchange_id),
        )
        return cur.rowcount == 1

    async def items(self, member_id=None, *, owned_only=False, admin=False, item_id=None):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT item.*, purchase.item_id IS NOT NULL AS owned, purchase.role_pending,
                          purchase.role_id AS purchased_role_id
                   FROM shop_items AS item LEFT JOIN shop_purchases AS purchase
                     ON (item.guild_id, item.item_id) = (purchase.guild_id, purchase.item_id)
                    AND purchase.member_id = %s
                   WHERE item.guild_id = %s
                     AND (%s OR item.listed OR purchase.item_id IS NOT NULL)
                     AND (NOT %s OR purchase.item_id IS NOT NULL)
                     AND (%s::bigint IS NULL OR item.item_id = %s)
                   ORDER BY item.item_id""",
                (member_id, self.guild_id, admin, owned_only, item_id, item_id),
            )
            return await cur.fetchall()

    async def save_item(self, item_id, title, description, image, price, role_id):
        if item_id is None:
            await self.db.execute(
                """INSERT INTO shop_items (title, description, image, price, role_id, guild_id)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (title, description, image, price, role_id, self.guild_id),
            )
        else:
            await self.db.execute(
                """UPDATE shop_items SET title = %s, description = %s, image = COALESCE(%s, image), price = %s, role_id = %s
                   WHERE guild_id = %s AND item_id = %s""",
                (title, description, image, price, role_id, self.guild_id, item_id),
            )

    async def save_item_series(self, item_id, old_name, name, series_number, collectible_number):
        cur = await self.db.execute(
            """WITH selected AS (
                   SELECT guild_id, item_id, collection_name, %s::text AS new_name
                   FROM shop_items WHERE guild_id = %s AND item_id = %s
                     AND collection_name IS NOT DISTINCT FROM %s::text
               )
               UPDATE shop_items AS item
               SET collection_name = selected.new_name,
                   series_number = CASE WHEN item.item_id = selected.item_id THEN %s ELSE item.series_number END,
                   collectible_number = CASE WHEN item.item_id = selected.item_id THEN %s ELSE item.collectible_number END
               FROM selected
               WHERE item.guild_id = selected.guild_id AND (
                   item.item_id = selected.item_id OR (
                       selected.new_name IS NOT NULL AND selected.new_name <> selected.collection_name
                       AND lower(replace(item.collection_name, ' ', '')) = lower(replace(selected.collection_name, ' ', ''))
                   )
               )""",
            (name, self.guild_id, item_id, old_name, series_number, collectible_number),
        )
        return cur.rowcount > 0

    async def set_listed(self, item_id, listed):
        await self.db.execute(
            "UPDATE shop_items SET listed = %s WHERE guild_id = %s AND item_id = %s",
            (listed, self.guild_id, item_id),
        )

    async def purchase(self, member_id, item_id, price, role_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """WITH available AS (
                       SELECT item.* FROM shop_items AS item
                       JOIN currency_settings AS settings ON settings.guild_id = item.guild_id
                       WHERE item.guild_id = %s AND item.item_id = %s AND item.listed AND settings.enabled
                         AND item.price = %s AND item.role_id IS NOT DISTINCT FROM %s::bigint
                   ), paid AS (
                       UPDATE currency_balances AS wallet SET balance = wallet.balance - available.price
                       FROM available
                       WHERE wallet.guild_id = available.guild_id AND wallet.member_id = %s
                         AND wallet.balance >= available.price AND NOT EXISTS (
                             SELECT 1 FROM shop_purchases WHERE guild_id = available.guild_id
                               AND member_id = wallet.member_id AND item_id = available.item_id
                         )
                       RETURNING wallet.guild_id, wallet.member_id, available.item_id, available.role_id, available.price
                   ), recorded AS (
                       INSERT INTO shop_purchases (guild_id, member_id, item_id, role_id, role_pending)
                       SELECT guild_id, member_id, item_id, role_id, role_id IS NOT NULL FROM paid
                       RETURNING guild_id, member_id, item_id
                   )
                   INSERT INTO currency_transactions (guild_id, member_id, amount, kind, item_id)
                   SELECT paid.guild_id, paid.member_id, -paid.price, 'purchase', paid.item_id
                   FROM paid JOIN recorded USING (guild_id, member_id, item_id) RETURNING item_id""",
                (self.guild_id, item_id, price, role_id, member_id),
            )
            return await cur.fetchone() is not None

    async def purchased_role(self, member_id, item_id):
        cur = await self.db.execute(
            """SELECT role_id FROM shop_purchases
               WHERE guild_id = %s AND member_id = %s AND item_id = %s AND role_pending""",
            (self.guild_id, member_id, item_id),
        )
        row = await cur.fetchone()
        return row[0] if row else None

    async def complete_role(self, member_id, item_id):
        await self.db.execute(
            """UPDATE shop_purchases SET role_pending = false
               WHERE guild_id = %s AND member_id = %s AND item_id = %s""",
            (self.guild_id, member_id, item_id),
        )
