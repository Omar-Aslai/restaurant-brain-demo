-- 0003: a menu item may have no category.
-- In POS some active items (for example some add-ons) are in no category.
-- We load them as they are rather than skip them or invent a category.
-- The link becomes optional, so it follows the rule for optional links: deleting the category clears it.

ALTER TABLE menu_item ALTER COLUMN menu_category_id DROP NOT NULL;

ALTER TABLE menu_item
  DROP CONSTRAINT menu_item_menu_category_id_fkey,
  ADD CONSTRAINT menu_item_menu_category_id_fkey
    FOREIGN KEY (menu_category_id) REFERENCES menu_category(id) ON DELETE SET NULL;

COMMENT ON COLUMN menu_item.menu_category_id IS 'Main category; NULL when the item has no category in the POS';
