from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row


MAX_CURRENCY_BALANCE = 2**63 - 1
PAYDAY_ACTIVITY_BONUS = 5


class DbCurrency:
    def __init__(self, db, guild_id):
        self.db = db
        self.guild_id = guild_id

    async def create_wallet(self, member_id):
        await self.db.execute(
            """INSERT INTO currency_balances (guild_id, member_id)
               SELECT %(guild)s, %(member)s WHERE member_accepts_currency(%(guild)s, %(member)s)
               ON CONFLICT DO NOTHING""",
            {"guild": self.guild_id, "member": member_id},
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
                """SELECT entry.*, COALESCE(item.title, entry.deleted_item_title) AS title, bonus.title AS bonus_title,
                          other.member_id AS gift_member_id FROM currency_transactions AS entry
                   LEFT JOIN shop_items AS item ON (entry.guild_id, entry.item_id) = (item.guild_id, item.item_id)
                   LEFT JOIN currency_transactions AS claim
                     ON (entry.guild_id, entry.member_id, entry.timed_bonus_claim_id)
                      = (claim.guild_id, claim.member_id, claim.transaction_id)
                   LEFT JOIN timed_bonuses AS bonus
                     ON (entry.guild_id, COALESCE(entry.timed_bonus_id, claim.timed_bonus_id))
                      = (bonus.guild_id, bonus.bonus_id)
                   LEFT JOIN currency_transactions AS other ON other.guild_id = entry.guild_id
                     AND other.gift_id = entry.gift_id AND other.member_id <> entry.member_id
                   WHERE entry.guild_id = %s AND entry.member_id = %s AND (%s::bigint IS NULL OR entry.transaction_id < %s)
                   ORDER BY entry.transaction_id DESC LIMIT 16""",
                (self.guild_id, member_id, before, before),
            )
            return await cur.fetchall()

    async def adjust_balance(self, member_id, amount, adjustment_id):
        cur = await self.db.execute(
            """WITH adjusted AS (
                   UPDATE currency_balances AS wallet SET balance = wallet.balance + %(amount)s
                   FROM currency_settings AS settings
                   WHERE wallet.guild_id = %(guild_id)s AND wallet.member_id = %(member_id)s
                     AND settings.guild_id = wallet.guild_id AND settings.enabled
                     AND member_accepts_currency(wallet.guild_id, wallet.member_id)
                     AND wallet.balance::numeric + %(amount)s BETWEEN 0 AND %(limit)s
                   RETURNING wallet.guild_id, wallet.member_id, wallet.balance
               ), logged AS (
                   INSERT INTO currency_transactions (guild_id, member_id, amount, kind, adjustment_id)
                   SELECT guild_id, member_id, %(amount)s, 'adjustment', %(adjustment_id)s FROM adjusted
               ) SELECT balance FROM adjusted""",
            {"guild_id": self.guild_id, "member_id": member_id, "amount": amount,
             "limit": MAX_CURRENCY_BALANCE, "adjustment_id": adjustment_id},
        )
        row = await cur.fetchone()
        return row[0] if row else None

    async def gift(self, sender_id, recipient_id, amount, balance, gift_id):
        if sender_id == recipient_id or not 0 < amount <= MAX_CURRENCY_BALANCE:
            return False
        # Lock both wallets in member order so concurrent gifts agree on the lock order.
        cur = await self.db.execute(
            """WITH gift (guild_id, sender_id, recipient_id, amount, balance, gift_id) AS (
                   VALUES (%s::bigint, %s::bigint, %s::bigint, %s::bigint, %s::bigint, %s::uuid)
               ), locked AS MATERIALIZED (
                   SELECT wallet.member_id, wallet.balance FROM currency_balances AS wallet JOIN gift USING (guild_id)
                   WHERE wallet.member_id IN (gift.sender_id, gift.recipient_id)
                     AND member_accepts_currency(wallet.guild_id, wallet.member_id)
                   ORDER BY wallet.member_id FOR NO KEY UPDATE OF wallet
               ), confirmed AS (
                   SELECT gift.* FROM gift JOIN currency_settings AS settings USING (guild_id)
                   JOIN locked AS sender ON sender.member_id = gift.sender_id
                   JOIN locked AS recipient ON recipient.member_id = gift.recipient_id
                   WHERE settings.enabled AND sender.balance = gift.balance AND sender.balance >= gift.amount
                     AND recipient.balance <= %s - gift.amount
               ), updated AS (
                   UPDATE currency_balances AS wallet SET balance = wallet.balance + entry.amount
                   FROM confirmed CROSS JOIN LATERAL (
                       VALUES (confirmed.sender_id, -confirmed.amount), (confirmed.recipient_id, confirmed.amount)
                   ) AS entry (member_id, amount)
                   WHERE (wallet.guild_id, wallet.member_id) = (confirmed.guild_id, entry.member_id)
                   RETURNING wallet.guild_id, wallet.member_id, entry.amount, confirmed.gift_id
               )
               INSERT INTO currency_transactions (guild_id, member_id, amount, kind, gift_id)
               SELECT guild_id, member_id, amount, 'gift', gift_id FROM updated""",
            (self.guild_id, sender_id, recipient_id, amount, balance, gift_id, MAX_CURRENCY_BALANCE),
        )
        return cur.rowcount == 2

    async def payday(self, member_id, reset_hour, time_zone, previous_start, starts_at, ends_at):
        cur = await self.db.execute(
            """WITH allowance AS (
                   SELECT guild_id, payday_amount,
                          CASE WHEN payday_activity_threshold > 0 THEN
                              %(bonus_limit)s * LEAST(payday_activity_threshold, (
                                  SELECT COALESCE(SUM(points), 0) FROM activity_history
                                  WHERE guild_id = settings.guild_id AND member_id = %(member_id)s
                                    AND date >= %(previous_start)s AND date < %(starts_at)s
                              )) / payday_activity_threshold
                          ELSE 0 END AS bonus
                   FROM currency_settings AS settings
                   WHERE guild_id = %(guild_id)s AND enabled AND payday_amount > 0
                     AND payday_reset_hour = %(reset_hour)s AND payday_time_zone = %(time_zone)s
               ), ready AS MATERIALIZED (
                   SELECT wallet.guild_id, wallet.member_id, wallet.balance,
                          allowance.payday_amount + allowance.bonus AS amount, allowance.bonus
                   FROM currency_balances AS wallet CROSS JOIN allowance
                   WHERE wallet.guild_id = allowance.guild_id AND wallet.member_id = %(member_id)s
                     AND member_accepts_currency(wallet.guild_id, wallet.member_id)
                     AND statement_timestamp() >= %(starts_at)s AND statement_timestamp() < %(ends_at)s
                     AND (wallet.last_payday IS NULL OR wallet.last_payday < %(starts_at)s)
                   FOR NO KEY UPDATE OF wallet
               ), eligible AS (
                   SELECT bonus.bonus_id, bonus.title, bonus.amount,
                          sum(bonus.amount) OVER (ORDER BY bonus.amount, bonus.bonus_id) AS running_total
                   FROM ready JOIN timed_bonuses AS bonus USING (guild_id)
                   WHERE NOT bonus.cancelled
                     AND statement_timestamp() >= bonus.starts_at AND statement_timestamp() < bonus.ends_at
                     AND NOT EXISTS (
                         SELECT 1 FROM currency_transactions AS entry
                         WHERE (entry.guild_id, entry.timed_bonus_id, entry.member_id)
                             = (bonus.guild_id, bonus.bonus_id, ready.member_id)
                           AND entry.timed_bonus_reverted_at IS NULL
                     )
               ), bonus_claims AS (
                   INSERT INTO currency_transactions (guild_id, member_id, amount, kind, timed_bonus_id)
                   SELECT ready.guild_id, ready.member_id, eligible.amount, 'timed_bonus', eligible.bonus_id
                   FROM ready CROSS JOIN eligible
                   WHERE ready.balance::numeric + ready.amount + eligible.running_total <= %(balance_limit)s
                   ON CONFLICT (guild_id, timed_bonus_id, member_id)
                       WHERE timed_bonus_id IS NOT NULL AND timed_bonus_reverted_at IS NULL DO NOTHING
                   RETURNING amount, timed_bonus_id
               ), paid AS (
                   UPDATE currency_balances AS wallet
                   SET balance = ready.balance + ready.amount + COALESCE((SELECT sum(amount) FROM bonus_claims), 0),
                       last_payday = statement_timestamp()
                   FROM ready WHERE (wallet.guild_id, wallet.member_id) = (ready.guild_id, ready.member_id)
                   RETURNING wallet.guild_id, wallet.member_id, ready.amount, ready.bonus, wallet.balance
               ), logged AS (
                   INSERT INTO currency_transactions (guild_id, member_id, amount, kind, date)
                   SELECT guild_id, member_id, amount, 'payday', statement_timestamp() FROM paid
               ) SELECT paid.amount, paid.bonus, paid.balance, COALESCE((
                   SELECT jsonb_agg(jsonb_build_object('title', eligible.title, 'amount', claim.amount)
                                    ORDER BY eligible.bonus_id)
                   FROM bonus_claims AS claim JOIN eligible ON claim.timed_bonus_id = eligible.bonus_id
               ), '[]'::jsonb) FROM paid""",
            {"guild_id": self.guild_id, "member_id": member_id, "reset_hour": reset_hour, "time_zone": time_zone,
             "previous_start": previous_start, "starts_at": starts_at, "ends_at": ends_at,
             "bonus_limit": PAYDAY_ACTIVITY_BONUS, "balance_limit": MAX_CURRENCY_BALANCE},
        )
        return await cur.fetchone()

    async def payday_claim(self, member_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT claim.transaction_id AS claim_id, claim.amount AS claimed_amount, claim.date,
                          'Payday' AS title
                   FROM currency_balances AS wallet JOIN currency_transactions AS claim
                     ON (wallet.guild_id, wallet.member_id, wallet.last_payday)
                      = (claim.guild_id, claim.member_id, claim.date)
                   WHERE wallet.guild_id = %s AND wallet.member_id = %s AND claim.kind = 'payday'
                   ORDER BY claim.transaction_id DESC LIMIT 1""",
                (self.guild_id, member_id),
            )
            return await cur.fetchone()

    async def revert_payday(self, member_id, claim_id):
        cur = await self.db.execute(
            """WITH eligible AS MATERIALIZED (
                   SELECT claim.guild_id, claim.member_id, claim.transaction_id, claim.amount
                   FROM currency_balances AS wallet JOIN currency_transactions AS claim
                     ON (wallet.guild_id, wallet.member_id, wallet.last_payday)
                      = (claim.guild_id, claim.member_id, claim.date)
                   WHERE wallet.guild_id = %s AND wallet.member_id = %s
                     AND claim.transaction_id = %s AND claim.kind = 'payday'
                   FOR NO KEY UPDATE OF wallet
               ), deducted AS (
                   UPDATE currency_balances AS wallet
                   SET balance = wallet.balance - eligible.amount, last_payday = NULL
                   FROM eligible WHERE (wallet.guild_id, wallet.member_id) = (eligible.guild_id, eligible.member_id)
                     AND wallet.balance >= eligible.amount
                   RETURNING wallet.guild_id, wallet.member_id, wallet.balance, eligible.transaction_id, eligible.amount
               ), logged AS (
                   INSERT INTO currency_transactions (guild_id, member_id, amount, kind, payday_claim_id)
                   SELECT guild_id, member_id, -amount, 'payday_reversal', transaction_id FROM deducted
               ) SELECT eligible.amount, deducted.balance, 'Payday' FROM eligible
                 LEFT JOIN deducted USING (transaction_id)""",
            (self.guild_id, member_id, claim_id),
        )
        return await cur.fetchone()

    async def timed_bonuses(self, *, active_only=False):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT bonus_id, title, starts_at, ends_at, cancelled FROM timed_bonuses
                   WHERE guild_id = %s AND (NOT %s OR (NOT cancelled AND now() >= starts_at AND now() < ends_at))
                   ORDER BY bonus_id DESC""",
                (self.guild_id, active_only),
            )
            return await cur.fetchall()

    async def timed_bonus(self, bonus_id, member_id=None):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT bonus.*, entry.transaction_id IS NOT NULL AS claimed,
                          entry.transaction_id AS claim_id, entry.amount AS claimed_amount
                   FROM timed_bonuses AS bonus
                   LEFT JOIN currency_transactions AS entry ON (entry.guild_id, entry.timed_bonus_id, entry.member_id)
                       = (bonus.guild_id, bonus.bonus_id, %s) AND entry.timed_bonus_reverted_at IS NULL
                   WHERE bonus.guild_id = %s AND bonus.bonus_id = %s""",
                (member_id, self.guild_id, bonus_id),
            )
            return await cur.fetchone()

    async def save_timed_bonus(self, bonus_id, title, description, amount, starts_at, ends_at):
        values = (title, description, amount, starts_at, ends_at)
        if bonus_id is None:
            cur = await self.db.execute(
                """INSERT INTO timed_bonuses (title, description, amount, starts_at, ends_at, guild_id)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                (*values, self.guild_id),
            )
        else:
            cur = await self.db.execute(
                """UPDATE timed_bonuses SET (title, description, amount, starts_at, ends_at) = (%s, %s, %s, %s, %s)
                   WHERE guild_id = %s AND bonus_id = %s AND NOT cancelled""",
                (*values, self.guild_id, bonus_id),
            )
        return bool(cur.rowcount)

    async def cancel_timed_bonus(self, bonus_id):
        cur = await self.db.execute(
            "UPDATE timed_bonuses SET cancelled = true WHERE guild_id = %s AND bonus_id = %s AND NOT cancelled",
            (self.guild_id, bonus_id),
        )
        return bool(cur.rowcount)

    async def claim_timed_bonus(self, bonus_id, member_id, *, grant_amount=None):
        try:
            cur = await self.db.execute(
                """WITH eligible AS MATERIALIZED (
                       SELECT bonus.* FROM timed_bonuses AS bonus JOIN currency_settings AS settings USING (guild_id)
                       WHERE bonus.guild_id = %(guild_id)s AND bonus.bonus_id = %(bonus_id)s
                         AND settings.enabled AND NOT bonus.cancelled
                         AND ((%(grant_amount)s::bigint IS NULL
                               AND statement_timestamp() >= bonus.starts_at AND statement_timestamp() < bonus.ends_at)
                              OR bonus.amount = %(grant_amount)s)
                         AND NOT EXISTS (
                             SELECT 1 FROM currency_transactions AS entry
                             WHERE (entry.guild_id, entry.timed_bonus_id, entry.member_id)
                                 = (bonus.guild_id, bonus.bonus_id, %(member_id)s)
                               AND entry.timed_bonus_reverted_at IS NULL
                         )
                       FOR SHARE OF bonus, settings
                   ), paid AS (
                       UPDATE currency_balances AS wallet SET balance = wallet.balance + eligible.amount
                       FROM eligible
                       WHERE wallet.guild_id = eligible.guild_id AND wallet.member_id = %(member_id)s
                         AND member_accepts_currency(wallet.guild_id, wallet.member_id)
                         AND wallet.balance <= %(limit)s - eligible.amount
                       RETURNING wallet.guild_id, wallet.member_id, wallet.balance, eligible.bonus_id, eligible.amount,
                                 eligible.title
                   ), logged AS (
                       INSERT INTO currency_transactions (guild_id, member_id, amount, kind, timed_bonus_id)
                       SELECT guild_id, member_id, amount, 'timed_bonus', bonus_id FROM paid
                   ) SELECT amount, balance, title FROM paid""",
                {"guild_id": self.guild_id, "bonus_id": bonus_id, "member_id": member_id,
                 "limit": MAX_CURRENCY_BALANCE, "grant_amount": grant_amount},
            )
        except UniqueViolation as error:
            if error.diag.constraint_name != "currency_transactions_timed_bonus":
                raise
            # A concurrent claim won. The unique violation rolls back this statement's wallet update.
            return None
        return await cur.fetchone()

    async def revert_timed_bonus(self, bonus_id, member_id, claim_id):
        cur = await self.db.execute(
            """WITH eligible AS MATERIALIZED (
                   SELECT claim.guild_id, claim.member_id, claim.transaction_id, claim.amount, bonus.title
                   FROM currency_transactions AS claim JOIN timed_bonuses AS bonus
                     ON (claim.guild_id, claim.timed_bonus_id) = (bonus.guild_id, bonus.bonus_id)
                   WHERE claim.guild_id = %(guild_id)s AND claim.member_id = %(member_id)s
                     AND claim.transaction_id = %(claim_id)s AND claim.timed_bonus_id = %(bonus_id)s
                     AND claim.timed_bonus_reverted_at IS NULL
                   FOR NO KEY UPDATE OF claim
               ), deducted AS (
                   UPDATE currency_balances AS wallet SET balance = wallet.balance - eligible.amount
                   FROM eligible
                   WHERE (wallet.guild_id, wallet.member_id) = (eligible.guild_id, eligible.member_id)
                     AND wallet.balance >= eligible.amount
                   RETURNING wallet.balance, eligible.transaction_id
               ), reverted AS (
                   UPDATE currency_transactions AS claim SET timed_bonus_reverted_at = now()
                   FROM deducted WHERE claim.transaction_id = deducted.transaction_id
                   RETURNING claim.guild_id, claim.member_id, claim.transaction_id, claim.amount
               ), logged AS (
                   INSERT INTO currency_transactions (guild_id, member_id, amount, kind, timed_bonus_claim_id)
                   SELECT guild_id, member_id, -amount, 'timed_bonus_reversal', transaction_id FROM reverted
               ) SELECT eligible.amount, deducted.balance, eligible.title FROM eligible
                 LEFT JOIN deducted USING (transaction_id)""",
            {"guild_id": self.guild_id, "member_id": member_id, "claim_id": claim_id, "bonus_id": bonus_id},
        )
        return await cur.fetchone()

    async def items(self, member_id=None, *, owned_only=False, admin=False, item_id=None, standalone_effects=False):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT item.*, purchase.item_id IS NOT NULL AS owned,
                          purchase.role_pending, purchase.battle_eligible,
                          lower(replace(item.collection_name, ' ', '')) AS collection_key,
                          purchase.role_id AS purchased_role_id, series.guild_id IS NOT NULL AS unique_series,
                          crop.guild_id IS NOT NULL AS crop_artwork,
                          effects.gloss AS gloss_override, effects.tilt_x AS tilt_x_override,
                          effects.tilt_y AS tilt_y_override,
                          effects.drop_shadow AS drop_shadow_override, effects.rotation AS rotation_override,
                          COALESCE(effects.gloss, settings.collectible_gloss, 0) AS gloss,
                          COALESCE(effects.tilt_x, settings.collectible_tilt_x, 0) AS tilt_x,
                          COALESCE(effects.tilt_y, settings.collectible_tilt_y, 0) AS tilt_y,
                          COALESCE(effects.drop_shadow, settings.collectible_drop_shadow, true) AS drop_shadow,
                          COALESCE(effects.rotation, settings.collectible_rotation, 0) AS rotation,
                          series.guild_id IS NOT NULL AND EXISTS (
                              SELECT 1 FROM shop_purchases AS owner WHERE (owner.guild_id, owner.item_id) = (item.guild_id, item.item_id)
                          ) AS sold,
                          %s AND EXISTS (
                              SELECT 1 FROM shop_purchases AS owner
                              WHERE (owner.guild_id, owner.item_id) = (item.guild_id, item.item_id)
                          ) AS has_owner
                   FROM shop_items AS item LEFT JOIN shop_purchases AS purchase
                     ON (item.guild_id, item.item_id) = (purchase.guild_id, purchase.item_id)
                    AND purchase.member_id = %s
                   LEFT JOIN shop_unique_series AS series ON (series.guild_id, series.collection_key, series.series_number)
                     = (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number)
                   LEFT JOIN shop_cropped_series AS crop ON (crop.guild_id, crop.collection_key, crop.series_number)
                     = (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number)
                   LEFT JOIN currency_settings AS settings
                     ON settings.guild_id = item.guild_id AND (item.collection_name IS NOT NULL OR %s)
                   LEFT JOIN shop_collection_effects AS effects ON (effects.guild_id, effects.collection_key)
                     = (item.guild_id, lower(replace(item.collection_name, ' ', '')))
                   WHERE item.guild_id = %s
                     AND (%s OR item.listed OR purchase.item_id IS NOT NULL)
                     AND (NOT %s OR purchase.item_id IS NOT NULL)
                     AND (%s::bigint IS NULL OR item.item_id = %s)
                   ORDER BY item.item_id""",
                (admin, member_id, standalone_effects, self.guild_id, admin, owned_only, item_id, item_id),
            )
            return await cur.fetchall()

    async def battle_items(self, member_id, *, limit, offset):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT item.item_id, item.title, item.collection_name, item.series_number, item.collectible_number,
                          owned.battle_eligible
                   FROM shop_purchases AS owned JOIN shop_items AS item USING (guild_id, item_id)
                   WHERE (owned.guild_id, owned.member_id) = (%s, %s) AND NOT item.draft
                   ORDER BY item.item_id LIMIT %s OFFSET %s""", (self.guild_id, member_id, limit, offset),
            )
            return await cur.fetchall()

    async def set_battle_eligibility(self, member_id, preferences):
        cur = await self.db.execute(
            """UPDATE shop_purchases AS owned SET battle_eligible = choice.eligible
               FROM unnest(%s::bigint[], %s::boolean[]) AS choice(item_id, eligible)
               WHERE (owned.guild_id, owned.member_id, owned.item_id) = (%s, %s, choice.item_id)""",
            (list(preferences), list(preferences.values()), self.guild_id, member_id),
        )
        return cur.rowcount

    async def shop_series_order(self):
        cur = await self.db.execute(
            """SELECT lower(replace(collection_name, ' ', '')) AS collection_key, series_number, min(item_id)
               FROM shop_items WHERE guild_id = %s AND collection_name IS NOT NULL AND NOT draft
               GROUP BY collection_key, series_number""",
            (self.guild_id,),
        )
        return {(collection, series): first_item for collection, series, first_item in await cur.fetchall()}

    async def series_progress(self, member_id, collection_key, series_number, *, shareable=False):
        key = (collection_key, series_number)
        series = await self.series_progress_by_key(member_id, [key], shareable=shareable)
        return series.get(key, (None, 0, 0, None, 0, 0))

    async def series_progress_by_key(self, member_id, keys, *, shareable=False):
        collection_keys, series_numbers = zip(*keys)
        cur = await self.db.execute(
            """SELECT series.collection_key, series.series_number,
                      min(item.collection_name), count(purchase.item_id), count(*), max(award.role_id),
                      COALESCE(max(bonus.amount), 0), COALESCE(max(paid.amount), 0)
               FROM unnest(%(collections)s::text[], %(numbers)s::int[]) AS series(collection_key, series_number)
               JOIN shop_items AS item ON (lower(replace(item.collection_name, ' ', '')), item.series_number) =
                                          (series.collection_key, series.series_number)
               LEFT JOIN shop_purchases AS purchase
                 ON (purchase.guild_id, purchase.item_id, purchase.member_id) =
                    (item.guild_id, item.item_id, %(member)s)
               LEFT JOIN shop_series_roles AS award
                 ON (award.guild_id, award.collection_key, award.series_number) =
                    (item.guild_id, series.collection_key, series.series_number)
               LEFT JOIN shop_series_bonuses AS bonus
                 ON (bonus.guild_id, bonus.collection_key, bonus.series_number) =
                    (item.guild_id, series.collection_key, series.series_number)
               LEFT JOIN currency_transactions AS paid
                 ON (paid.guild_id, paid.member_id, paid.series_bonus_id) =
                    (item.guild_id, %(member)s, bonus.bonus_id)
               WHERE item.guild_id = %(guild)s AND NOT item.draft
                 AND (NOT %(shareable)s OR NOT EXISTS (
                     SELECT 1 FROM shop_unique_series AS unique_series
                     WHERE (unique_series.guild_id, unique_series.collection_key, unique_series.series_number) =
                           (item.guild_id, series.collection_key, series.series_number)
                 ))
               GROUP BY series.collection_key, series.series_number
               HAVING NOT %(shareable)s OR bool_or(item.listed OR purchase.item_id IS NOT NULL)""",
            {"collections": list(collection_keys), "numbers": list(series_numbers), "member": member_id,
             "guild": self.guild_id, "shareable": shareable},
        )
        return {
            (key, number): (name, owned, total, role, bonus, paid)
            for key, number, name, owned, total, role, bonus, paid in await cur.fetchall()
        }

    async def series_rewards(self, collection_key, series_number):
        cur = await self.db.execute(
            """WITH series(guild_id, collection_key, series_number) AS (VALUES (%s::bigint, %s::text, %s::int))
               SELECT role_id, COALESCE(bonus.amount, 0) FROM series
               LEFT JOIN shop_series_roles USING (guild_id, collection_key, series_number)
               LEFT JOIN shop_series_bonuses AS bonus USING (guild_id, collection_key, series_number)""",
            (self.guild_id, collection_key, series_number),
        )
        return await cur.fetchone()

    async def save_series_bonus(self, collection_key, series_number, amount):
        cur = await self.db.execute(
            "SELECT shop_save_series_bonus(%s, %s, %s, %s)",
            (self.guild_id, collection_key, series_number, amount),
        )
        return (await cur.fetchone())[0]

    async def series_drop_enabled(self, collection_key, series_number):
        cur = await self.db.execute(
            """SELECT drop_eligible FROM shop_series_bonuses
               WHERE (guild_id, collection_key, series_number) = (%s, %s, %s)""",
            (self.guild_id, collection_key, series_number),
        )
        row = await cur.fetchone()
        return bool(row and row[0])

    async def set_series_drop(self, collection_key, series_number, enabled):
        cur = await self.db.execute(
            """INSERT INTO shop_series_bonuses (guild_id, collection_key, series_number, amount, drop_eligible)
               SELECT %s, %s, %s, 0, %s WHERE EXISTS (
                   SELECT 1 FROM shop_items WHERE (guild_id, lower(replace(collection_name, ' ', '')), series_number)
                       = (%s, %s, %s)
               ) AND NOT EXISTS (
                   SELECT 1 FROM shop_unique_series WHERE (guild_id, collection_key, series_number) = (%s, %s, %s)
               )
               ON CONFLICT (guild_id, collection_key, series_number)
               DO UPDATE SET drop_eligible = EXCLUDED.drop_eligible""",
            (self.guild_id, collection_key, series_number, enabled,
             self.guild_id, collection_key, series_number, self.guild_id, collection_key, series_number),
        )
        return bool(cur.rowcount)

    async def series_bonus_for_purchase(self, member_id, transaction_id):
        cur = await self.db.execute(
            """SELECT COALESCE(item.collection_name, bonus.collection_key), bonus.series_number, paid.amount
               FROM currency_transactions AS paid
               JOIN shop_series_bonuses AS bonus
                 ON (bonus.guild_id, bonus.bonus_id) = (paid.guild_id, paid.series_bonus_id)
               JOIN currency_transactions AS purchase
                 ON (purchase.guild_id, purchase.transaction_id) = (paid.guild_id, paid.series_bonus_purchase_id)
               LEFT JOIN shop_items AS item ON (item.guild_id, item.item_id) = (purchase.guild_id, purchase.item_id)
               WHERE (paid.guild_id, paid.member_id, paid.series_bonus_purchase_id) = (%s, %s, %s)""",
            (self.guild_id, member_id, transaction_id),
        )
        return await cur.fetchone()

    async def save_series_role(self, collection_key, series_number, role_id):
        if role_id is None:
            await self.db.execute(
                "DELETE FROM shop_series_roles WHERE (guild_id, collection_key, series_number) = (%s, %s, %s)",
                (self.guild_id, collection_key, series_number),
            )
            return True
        cur = await self.db.execute(
            """INSERT INTO shop_series_roles (guild_id, collection_key, series_number, role_id)
               SELECT %s::bigint, %s::text, %s::int, %s::bigint
               WHERE EXISTS (
                   SELECT 1 FROM shop_items WHERE guild_id = %s
                     AND lower(replace(collection_name, ' ', '')) = %s AND series_number = %s
               )
               ON CONFLICT (guild_id, collection_key, series_number) DO UPDATE SET role_id = EXCLUDED.role_id""",
            (self.guild_id, collection_key, series_number, role_id, self.guild_id, collection_key, series_number),
        )
        return cur.rowcount == 1

    async def save_item(self, item_id, title, description, image, price, role_id, *, alignment=("center", "center")):
        if item_id is None:
            await self.db.execute(
                """INSERT INTO shop_items (title, description, image, price, role_id, guild_id,
                                           horizontal_alignment, vertical_alignment)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (title, description, image, price, role_id, self.guild_id, *alignment),
            )
            return 0

        cur = await self.db.execute(
            """WITH saved AS (
                   UPDATE shop_items SET title = %s, description = %s, image = COALESCE(%s, image),
                       price = %s, role_id = %s
                   WHERE guild_id = %s AND item_id = %s
                   RETURNING guild_id, item_id, role_id
               ), attached AS (
                   UPDATE shop_purchases AS purchase SET role_id = saved.role_id, role_pending = true
                   FROM saved WHERE (purchase.guild_id, purchase.item_id) = (saved.guild_id, saved.item_id)
                     AND purchase.role_id IS NULL AND saved.role_id IS NOT NULL
                   RETURNING purchase.guild_id, purchase.member_id, purchase.role_id
               ), queued AS (
                   INSERT INTO shop_role_updates (guild_id, member_id, role_id)
                   SELECT guild_id, member_id, role_id FROM attached ON CONFLICT DO NOTHING
               ) SELECT count(*) FROM attached""",
            (title, description, image, price, role_id, self.guild_id, item_id),
        )
        return (await cur.fetchone())[0]

    async def save_item_artwork(self, item_id, image, horizontal, vertical):
        await self.db.execute(
            """UPDATE shop_items SET image = COALESCE(%s, image), horizontal_alignment = %s, vertical_alignment = %s
               WHERE guild_id = %s AND item_id = %s""",
            (image, horizontal, vertical, self.guild_id, item_id),
        )

    async def save_collection_effects(self, collection_key, *, gloss, tilt_x, tilt_y, drop_shadow, rotation):
        values = (gloss, tilt_x, tilt_y, drop_shadow, rotation)
        if all(value is None for value in values):
            await self.db.execute(
                "DELETE FROM shop_collection_effects WHERE guild_id = %s AND collection_key = %s",
                (self.guild_id, collection_key),
            )
            return True
        cur = await self.db.execute(
            """INSERT INTO shop_collection_effects
                   (guild_id, collection_key, gloss, tilt_x, tilt_y, drop_shadow, rotation)
               SELECT guild_id, %s, %s, %s, %s, %s, %s FROM shop_items
               WHERE guild_id = %s AND lower(replace(collection_name, ' ', '')) = %s LIMIT 1
               ON CONFLICT (guild_id, collection_key) DO UPDATE
               SET gloss = EXCLUDED.gloss, tilt_x = EXCLUDED.tilt_x, tilt_y = EXCLUDED.tilt_y,
                   drop_shadow = EXCLUDED.drop_shadow, rotation = EXCLUDED.rotation""",
            (collection_key, *values, self.guild_id, collection_key),
        )
        return cur.rowcount > 0

    async def save_item_series(
        self, item_id, old_name, name, series_number, collectible_number, unique=None, crop=None,
    ):
        cur = await self.db.execute(
            """WITH saved AS MATERIALIZED (
                   SELECT shop_save_series(%s, %s, %s, %s, %s, %s, %s, %s) AS ok
               ), rename AS (
                   SELECT lower(replace(%s, ' ', '')) AS old_key, lower(replace(%s, ' ', '')) AS new_key
                   FROM saved WHERE ok
               ), battle_filter AS (
                   UPDATE battles_settings AS settings
                   SET collection_keys = ARRAY(
                       SELECT DISTINCT key FROM unnest(array_replace(collection_keys, old_key, new_key)) AS key
                       ORDER BY key
                   )
                   FROM rename WHERE settings.guild_id = %s AND old_key <> new_key
                     AND old_key = ANY(settings.collection_keys)
               ) SELECT ok FROM saved""",
            (self.guild_id, item_id, old_name, name, series_number, collectible_number, unique, crop,
             old_name, name, self.guild_id),
        )
        return (await cur.fetchone())[0]

    async def import_series_state(self, name, series_number):
        cur = await self.db.execute(
            """WITH series AS (
                   SELECT %s::bigint AS guild_id, lower(replace(%s, ' ', '')) AS collection_key, %s::int AS series_number
               ) SELECT EXISTS (SELECT 1 FROM shop_unique_series JOIN series USING (guild_id, collection_key, series_number)),
                        ARRAY(SELECT collectible_number FROM shop_items JOIN series USING (guild_id, series_number)
                              WHERE lower(replace(collection_name, ' ', '')) = series.collection_key)""",
            (self.guild_id, name, series_number),
        )
        return await cur.fetchone()

    async def import_draft(self, name, series_number, unique, item, image):
        cur = await self.db.execute(
            "SELECT shop_import_draft(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (self.guild_id, name, series_number, item.number, unique, item.title, item.description, image, item.price,
             item.horizontal_alignment, item.vertical_alignment),
        )
        return (await cur.fetchone())[0]

    async def set_listed(self, item_id, listed):
        await self.db.execute(
            "UPDATE shop_items SET listed = %s WHERE guild_id = %s AND item_id = %s AND NOT draft",
            (listed, self.guild_id, item_id),
        )

    async def delete_unowned_item(self, item_id):
        cur = await self.db.execute(
            """WITH item AS MATERIALIZED (
                   SELECT guild_id, item_id, image FROM shop_items
                   WHERE (guild_id, item_id) = (%s, %s) FOR UPDATE
               )
               SELECT shop_delete_unowned_item(guild_id, item_id), image FROM item""",
            (self.guild_id, item_id),
        )
        row = await cur.fetchone()
        return row if row and row[0] is not None else None

    async def media_in_use(self, key):
        cur = await self.db.execute(
            "SELECT EXISTS (SELECT 1 FROM shop_items WHERE guild_id = %s AND image = %s)",
            (self.guild_id, key),
        )
        return (await cur.fetchone())[0]

    async def publish_drafts(self, item_id, collection_key, series_number):
        cur = await self.db.execute(
            """UPDATE shop_items AS item SET listed = true, draft = false
               FROM shop_items AS selected
               WHERE selected.guild_id = %s AND selected.item_id = %s AND selected.draft
                 AND lower(replace(selected.collection_name, ' ', '')) IS NOT DISTINCT FROM %s::text
                 AND selected.series_number IS NOT DISTINCT FROM %s::int
                 AND item.guild_id = selected.guild_id AND item.draft
                 AND (item.item_id = selected.item_id OR (
                     lower(replace(item.collection_name, ' ', '')) = lower(replace(selected.collection_name, ' ', ''))
                     AND item.series_number = selected.series_number
                 ))""",
            (self.guild_id, item_id, collection_key, series_number),
        )
        return cur.rowcount

    async def purchase(self, member_id, item_id, price, role_id, balance, title):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """WITH available AS (
                       SELECT item.*, series.guild_id IS NOT NULL AS unique_series FROM shop_items AS item
                       JOIN currency_settings AS settings ON settings.guild_id = item.guild_id
                       LEFT JOIN shop_unique_series AS series ON (series.guild_id, series.collection_key, series.series_number)
                         = (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number)
                       WHERE item.guild_id = %s AND item.item_id = %s AND item.listed AND settings.enabled
                         AND item.price = %s AND item.role_id IS NOT DISTINCT FROM %s::bigint AND item.title = %s
                   ), paid AS (
                       UPDATE currency_balances AS wallet SET balance = wallet.balance - available.price
                       FROM available
                       WHERE wallet.guild_id = available.guild_id AND wallet.member_id = %s
                         AND member_accepts_currency(wallet.guild_id, wallet.member_id)
                         AND wallet.balance = %s AND wallet.balance >= available.price AND NOT EXISTS (
                             SELECT 1 FROM shop_purchases WHERE guild_id = available.guild_id AND item_id = available.item_id
                               AND (member_id = wallet.member_id OR available.unique_series)
                         )
                       RETURNING wallet.guild_id, wallet.member_id, available.item_id, available.role_id, available.price
                   ), charged AS (
                       INSERT INTO currency_transactions (guild_id, member_id, amount, kind, item_id)
                       SELECT guild_id, member_id, -price, 'purchase', item_id FROM paid
                       RETURNING guild_id, member_id, item_id, transaction_id
                   ), recorded AS (
                       INSERT INTO shop_purchases (guild_id, member_id, item_id, role_id, role_pending, purchase_transaction_id)
                       SELECT paid.guild_id, paid.member_id, paid.item_id, paid.role_id,
                              paid.role_id IS NOT NULL, charged.transaction_id
                       FROM paid JOIN charged USING (guild_id, member_id, item_id)
                       RETURNING guild_id, member_id, item_id, role_id, purchase_transaction_id
                   ), pending AS (
                       INSERT INTO shop_role_updates SELECT guild_id, member_id, role_id FROM recorded
                       WHERE role_id IS NOT NULL ON CONFLICT DO NOTHING
                   ), joined_battles AS (
                       INSERT INTO battle_opt_ins (guild_id, member_id)
                       SELECT guild_id, member_id FROM recorded ON CONFLICT DO NOTHING RETURNING 1
                   )
                   SELECT purchase_transaction_id, EXISTS (SELECT 1 FROM joined_battles) AS joined_battles
                   FROM recorded""",
                (self.guild_id, item_id, price, role_id, title, member_id, balance),
            )
            row = await cur.fetchone()
            return (row["purchase_transaction_id"], row["joined_battles"]) if row else None

    async def removable_collectibles(self, member_id):
        async with self.db.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                """SELECT purchase.item_id, purchase.transaction_id, purchase.buyer_id, purchase.amount,
                          purchase.role_id, NULL::bigint AS paid_prompt_id, item.title, purchase.unique_copy
                   FROM shop_purchase_receipts AS purchase JOIN shop_items AS item USING (guild_id, item_id)
                   WHERE purchase.guild_id = %s AND purchase.member_id = %s
                   UNION ALL
                   SELECT purchase.item_id, NULL, NULL, 0, purchase.role_id, purchase.paid_prompt_id,
                          item.title, purchase.unique_copy
                   FROM shop_purchases AS purchase JOIN shop_items AS item USING (guild_id, item_id)
                   WHERE purchase.guild_id = %s AND purchase.member_id = %s AND purchase.paid_prompt_id IS NOT NULL
                   ORDER BY item_id""",
                (self.guild_id, member_id, self.guild_id, member_id),
            )
            return await cur.fetchall()

    async def remove_prompt_drop(self, member_id, item_id, prompt_id):
        cur = await self.db.execute(
            """WITH removed AS (
                   DELETE FROM shop_purchases WHERE (guild_id, member_id, item_id, paid_prompt_id) = (%s, %s, %s, %s)
                   RETURNING guild_id, member_id, role_id
               ), pending AS (
                   INSERT INTO shop_role_updates SELECT guild_id, member_id, role_id FROM removed
                   WHERE role_id IS NOT NULL ON CONFLICT DO NOTHING
               )
               SELECT role_id FROM removed""",
            (self.guild_id, member_id, item_id, prompt_id),
        )
        return await cur.fetchone()

    async def remove_purchase(self, member_id, item_id, transaction_id, *, refund):
        # A positive purchase entry reverses the original charge using the existing wallet history.
        cur = await self.db.execute(
            """WITH charge AS MATERIALIZED (
                   SELECT * FROM shop_purchase_receipts
                   WHERE (guild_id, member_id, item_id, transaction_id) =
                         (%(guild)s, %(member)s, %(item)s, %(transaction)s)
               ), locked_wallet AS (
                   SELECT wallet.guild_id, wallet.member_id FROM currency_balances AS wallet JOIN charge
                     ON (wallet.guild_id, wallet.member_id) = (charge.guild_id, charge.buyer_id)
                   WHERE %(refund)s
                   FOR NO KEY UPDATE OF wallet
               ), removed AS (
                   DELETE FROM shop_purchases AS purchase USING charge
                   WHERE (purchase.guild_id, purchase.member_id, purchase.item_id) =
                         (charge.guild_id, charge.member_id, charge.item_id)
                     AND (NOT %(refund)s OR EXISTS (SELECT 1 FROM locked_wallet))
                   RETURNING purchase.guild_id, purchase.member_id, purchase.role_id, purchase.item_id,
                             charge.buyer_id, charge.amount
               ), pending AS (
                   INSERT INTO shop_role_updates SELECT guild_id, member_id, role_id FROM removed
                   WHERE role_id IS NOT NULL ON CONFLICT DO NOTHING
               ), credited AS (
                   UPDATE currency_balances AS wallet SET balance = wallet.balance + removed.amount
                   FROM removed WHERE (wallet.guild_id, wallet.member_id) = (removed.guild_id, removed.buyer_id)
                     AND %(refund)s
                   RETURNING removed.guild_id, removed.buyer_id, removed.item_id, removed.amount
               ), logged AS (
                   INSERT INTO currency_transactions (guild_id, member_id, amount, kind, item_id)
                   SELECT guild_id, buyer_id, amount, 'purchase', item_id FROM credited
               )
               SELECT role_id, buyer_id, amount FROM removed""",
            {"guild": self.guild_id, "member": member_id, "item": item_id, "transaction": transaction_id,
             "refund": refund},
        )
        return await cur.fetchone()

    async def gift_purchase(self, sender_id, recipient_id, item_id, transaction_id, *, paid_prompt_id=None):
        cur = await self.db.execute(
            """WITH moved AS (
                   UPDATE shop_purchases AS purchase SET member_id = %s, purchase_transaction_id = %s,
                       role_pending = purchase.role_id IS NOT NULL, battle_eligible = true
                   FROM currency_settings AS settings
                   WHERE purchase.guild_id = settings.guild_id AND settings.enabled AND purchase.unique_copy
                     AND (purchase.guild_id, purchase.member_id, purchase.item_id) = (%s, %s, %s)
                     AND member_accepts_currency(purchase.guild_id, purchase.member_id)
                     AND member_accepts_currency(purchase.guild_id, %s)
                     AND (purchase.paid_prompt_id = %s OR EXISTS (
                         SELECT 1 FROM shop_purchase_receipts AS receipt
                         WHERE (receipt.guild_id, receipt.member_id, receipt.item_id, receipt.transaction_id) =
                               (purchase.guild_id, purchase.member_id, purchase.item_id, %s)
                     ))
                   RETURNING purchase.guild_id, purchase.member_id, purchase.role_id
               ), pending AS (
                   INSERT INTO shop_role_updates (guild_id, member_id, role_id)
                   SELECT guild_id, member_id, role_id FROM moved WHERE role_id IS NOT NULL
                   UNION ALL SELECT guild_id, %s, role_id FROM moved WHERE role_id IS NOT NULL
                   ON CONFLICT DO NOTHING
               ) SELECT role_id FROM moved""",
            (recipient_id, transaction_id, self.guild_id, sender_id, item_id, recipient_id,
             paid_prompt_id, transaction_id, sender_id),
        )
        return await cur.fetchone()

    async def role_reserved(self, role_id):
        cur = await self.db.execute(
            """SELECT EXISTS (SELECT 1 FROM shop_items WHERE (guild_id, role_id) = (%(guild)s, %(role)s))
                   OR EXISTS (SELECT 1 FROM shop_purchases WHERE (guild_id, role_id) = (%(guild)s, %(role)s))
                   OR EXISTS (SELECT 1 FROM shop_series_roles WHERE (guild_id, role_id) = (%(guild)s, %(role)s))
                   OR EXISTS (SELECT 1 FROM shop_role_updates WHERE (guild_id, role_id) = (%(guild)s, %(role)s))""",
            {"guild": self.guild_id, "role": role_id},
        )
        return (await cur.fetchone())[0]

    async def role_used_elsewhere(self, role_id):
        cur = await self.db.execute(
            """SELECT EXISTS (SELECT 1 FROM reputation_settings WHERE guild_id = %s AND roles ? %s)
                   OR EXISTS (SELECT 1 FROM reaction_roles_groups CROSS JOIN LATERAL jsonb_each_text(reactions) AS reaction
                              WHERE guild_id = %s AND reaction.value = %s)""",
            (self.guild_id, str(role_id), self.guild_id, str(role_id)),
        )
        return (await cur.fetchone())[0]

    async def owns_role(self, member_id, role_id):
        cur = await self.db.execute(
            """SELECT EXISTS (
                   SELECT 1 FROM shop_purchases
                   WHERE (guild_id, member_id, role_id) = (%(guild)s, %(member)s, %(role)s)
               ) OR EXISTS (
                   SELECT 1 FROM shop_series_roles AS award
                   JOIN shop_items AS item ON (award.guild_id, award.collection_key, award.series_number) =
                      (item.guild_id, lower(replace(item.collection_name, ' ', '')), item.series_number)
                   LEFT JOIN shop_purchases AS purchase ON (purchase.guild_id, purchase.item_id, purchase.member_id) =
                      (item.guild_id, item.item_id, %(member)s)
                   WHERE (award.guild_id, award.role_id) = (%(guild)s, %(role)s) AND NOT item.draft
                   GROUP BY award.collection_key, award.series_number
                   HAVING count(*) = count(purchase.item_id)
               )""",
            {"guild": self.guild_id, "member": member_id, "role": role_id},
        )
        return (await cur.fetchone())[0]

    async def purchased_role(self, member_id, item_id):
        cur = await self.db.execute(
            """SELECT role_id FROM shop_purchases
               WHERE guild_id = %s AND member_id = %s AND item_id = %s AND role_pending""",
            (self.guild_id, member_id, item_id),
        )
        row = await cur.fetchone()
        return row[0] if row else None

    async def complete_role(self, member_id, role_id):
        await self.db.execute(
            """WITH completed AS (
                   DELETE FROM shop_role_updates WHERE guild_id = %s AND member_id = %s AND role_id = %s
               ) UPDATE shop_purchases SET role_pending = false WHERE guild_id = %s AND member_id = %s AND role_id = %s""",
            (self.guild_id, member_id, role_id, self.guild_id, member_id, role_id),
        )
