-- 0002: fill the schema gaps found by the POS dashboard -> Restaurant Brain mapping (Dec 2026).
-- Goal: store every restaurant's POS data in the same format as the dashboard, even features the
-- pilot restaurant does not use yet (other restaurants will).
-- Everything here is additive except one rename (shift.break_minutes), which keeps its data.


-- ----------------------------------------------------------------------
-- Loading: what each loader run covered (used by the server's coverage and freshness rules)
-- ----------------------------------------------------------------------

-- Fails loudly if ingestion_run already has rows: every run must say what it loaded.
ALTER TABLE ingestion_run ADD COLUMN entity text NOT NULL;
ALTER TABLE ingestion_run ADD CONSTRAINT ingestion_run_status_check CHECK (status IN ('running', 'success', 'failed'));
CREATE INDEX ingestion_run_restaurant_id_entity_idx ON ingestion_run (restaurant_id, entity);
COMMENT ON COLUMN ingestion_run.entity IS 'What this run loaded, e.g. orders, menu, staff, shifts, reviews, settings';
COMMENT ON COLUMN ingestion_run.status IS 'running while loading; success only if the whole range loaded; otherwise failed';
COMMENT ON COLUMN ingestion_run.range_to IS 'End of the loaded period, exclusive: the run covers range_from <= t < range_to';


-- ----------------------------------------------------------------------
-- Menu
-- ----------------------------------------------------------------------

-- POS shows a Base Price next to the Current Price, separate Pickup / Delivery / QR prices on the
-- Online Menu, an item cost and a tax code.
ALTER TABLE menu_item
  ADD COLUMN base_price numeric(10,2),
  ADD COLUMN pickup_price numeric(10,2),
  ADD COLUMN delivery_price numeric(10,2),
  ADD COLUMN qr_price numeric(10,2),
  ADD COLUMN cost numeric(10,2),
  ADD COLUMN tax_rate_id uuid CONSTRAINT menu_item_tax_rate_id_fkey REFERENCES tax_rate(id) ON DELETE SET NULL;
CREATE INDEX menu_item_tax_rate_id_idx ON menu_item (tax_rate_id);
COMMENT ON COLUMN menu_item.pickup_price IS 'Online pickup price; NULL means the same as current_price';
COMMENT ON COLUMN menu_item.delivery_price IS 'Online delivery price; NULL means the same as current_price';
COMMENT ON COLUMN menu_item.qr_price IS 'QR table-ordering price; NULL means the same as current_price';

ALTER TABLE modifier ADD COLUMN cost numeric(10,2);

-- Items reference a tax by its code (NO_TAX, SALES_TAX2), so the code is the loader's key.
ALTER TABLE tax_rate ADD CONSTRAINT tax_rate_restaurant_id_code_key UNIQUE (restaurant_id, code);

-- In POS one item can sit in several categories. menu_item.menu_category_id stays as the main one;
-- this table lists every category the item is in, the main one included.
CREATE TABLE menu_item_category (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT menu_item_category_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  menu_item_id uuid NOT NULL CONSTRAINT menu_item_category_menu_item_id_fkey REFERENCES menu_item(id) ON DELETE CASCADE,
  menu_category_id uuid NOT NULL CONSTRAINT menu_item_category_menu_category_id_fkey REFERENCES menu_category(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT menu_item_category_menu_item_id_menu_category_id_key UNIQUE (menu_item_id, menu_category_id)
);
CREATE TRIGGER menu_item_category_set_updated_at BEFORE UPDATE ON menu_item_category FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX menu_item_category_restaurant_id_idx ON menu_item_category (restaurant_id);
CREATE INDEX menu_item_category_menu_item_id_idx ON menu_item_category (menu_item_id);
CREATE INDEX menu_item_category_menu_category_id_idx ON menu_item_category (menu_category_id);
ALTER TABLE menu_item_category ENABLE ROW LEVEL SECURITY;


-- ----------------------------------------------------------------------
-- Staff
-- ----------------------------------------------------------------------

ALTER TABLE staff_member ADD COLUMN department text;

-- The POS timesheet has Paid Break and Unpaid Break. Only unpaid breaks come off paid time.
ALTER TABLE shift RENAME COLUMN break_minutes TO unpaid_break_minutes;
ALTER TABLE shift ADD COLUMN paid_break_minutes integer;

-- A planned shift from the POS: Employee > Schedule. Owner-only. Worked time stays in shift.
CREATE TABLE staff_schedule (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT staff_schedule_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  staff_member_id uuid NOT NULL CONSTRAINT staff_schedule_staff_member_id_fkey REFERENCES staff_member(id) ON DELETE CASCADE,
  start_at timestamptz NOT NULL,
  end_at timestamptz NOT NULL,
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT staff_schedule_check CHECK (end_at > start_at),
  CONSTRAINT staff_schedule_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER staff_schedule_set_updated_at BEFORE UPDATE ON staff_schedule FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX staff_schedule_restaurant_id_idx ON staff_schedule (restaurant_id);
CREATE INDEX staff_schedule_staff_member_id_idx ON staff_schedule (staff_member_id);
ALTER TABLE staff_schedule ENABLE ROW LEVEL SECURITY;


-- ----------------------------------------------------------------------
-- Customers and marketing
-- ----------------------------------------------------------------------

-- the POS: Marketing > Customer List shows Total Points Earned, Available Points and Available Balance.
ALTER TABLE contact
  ADD COLUMN loyalty_points_earned integer,
  ADD COLUMN loyalty_balance numeric(10,2);

ALTER TABLE campaign ADD COLUMN is_active boolean NOT NULL DEFAULT false;


-- ----------------------------------------------------------------------
-- Orders
-- ----------------------------------------------------------------------

-- the POS's payment id, so a re-run updates the payment instead of adding a second copy.
ALTER TABLE payment ADD COLUMN pos_id text;
ALTER TABLE payment ADD CONSTRAINT payment_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id);

COMMENT ON COLUMN sales_order.net IS 'POS Net Sales for this order: gross - discount - food part of refunds; excludes tax, tip and fees';
