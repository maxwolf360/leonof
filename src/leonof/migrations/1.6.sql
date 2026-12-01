ALTER TABLE shop_items
    ADD COLUMN draft boolean NOT NULL DEFAULT false,
    ALTER COLUMN listed SET DEFAULT false,
    ADD CONSTRAINT shop_items_draft_is_hidden CHECK (NOT draft OR NOT listed);

ALTER TABLE shop_items ALTER COLUMN draft SET DEFAULT true;
