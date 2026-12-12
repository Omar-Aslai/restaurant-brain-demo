-- Restaurant Brain: relational schema (PostgreSQL 15+ / Supabase)
-- Generated from the same master spec as the Lucid diagrams (Tables and attributes page).
-- This file is the readable picture of the CURRENT schema (migrations 0001 to 0004). The database itself
-- is built by the migrations in migrations/ (sql/0001_initial.sql, 0002_schema_gaps.sql, 0003_item_without_category.sql,
-- 0004_order_refund.sql).
-- Rules: every table has id (uuid PK), restaurant_id (except organization, restaurant, agg_observation),
-- created_at and updated_at. A required link (NOT NULL FK) deletes with its parent (ON DELETE CASCADE);
-- an optional link is cleared (ON DELETE SET NULL). Deleting a restaurant deletes all of its data.
-- Tables copied from POS have UNIQUE (restaurant_id, pos_id) so the loader can upsert instead of duplicating.

CREATE EXTENSION IF NOT EXISTS pgcrypto;  -- gen_random_uuid()

CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at := now(); RETURN NEW; END $$;


-- ======================================================================
-- Base: restaurant, access and loading
-- ======================================================================

-- The owner or company; one owner can have 1 to 3 restaurants  (source: the POS: Organization > Company)
CREATE TABLE organization (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL,
  pos_company_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER organization_set_updated_at BEFORE UPDATE ON organization FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- One location. Every other table carries its restaurant_id so restaurants never mix  (source: the POS: Company page; owner setup)
CREATE TABLE restaurant (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL CONSTRAINT restaurant_organization_id_fkey REFERENCES organization(id) ON DELETE CASCADE,
  name text NOT NULL,
  phone text,
  email text,
  address text,
  state text,
  timezone text NOT NULL,
  cuisine text,
  status text NOT NULL CONSTRAINT restaurant_status_check CHECK (status IN ('active', 'paused')),
  pos_location_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER restaurant_set_updated_at BEFORE UPDATE ON restaurant FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX restaurant_organization_id_idx ON restaurant (organization_id);

-- The owner agreed to let us copy and use their data (restaurant-to-us consent)  (source: Ours (signed with each pilot restaurant))
CREATE TABLE data_sharing_agreement (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT data_sharing_agreement_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  signed_by text NOT NULL,
  scope text,
  version text,
  granted_at timestamptz NOT NULL,
  revoked_at timestamptz,
  is_aggregate_allowed boolean NOT NULL DEFAULT false,
  is_pos_leads_allowed boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER data_sharing_agreement_set_updated_at BEFORE UPDATE ON data_sharing_agreement FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX data_sharing_agreement_restaurant_id_idx ON data_sharing_agreement (restaurant_id);

-- A person who logs into the Brain (not a POS login)  (source: Ours)
CREATE TABLE app_user (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT app_user_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  email text NOT NULL,
  role text NOT NULL CONSTRAINT app_user_role_check CHECK (role IN ('owner', 'staff_limited', 'platform_internal')),
  is_active boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER app_user_set_updated_at BEFORE UPDATE ON app_user FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX app_user_restaurant_id_idx ON app_user (restaurant_id);

-- An AI hire working for the restaurant, such as the phone agent  (source: Ours)
CREATE TABLE agent (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT agent_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  agent_type text NOT NULL,
  status text NOT NULL,
  model_version text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER agent_set_updated_at BEFORE UPDATE ON agent FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX agent_restaurant_id_idx ON agent (restaurant_id);

-- Owner controls for one agent  (source: Ours (owner sets))
CREATE TABLE agent_setting (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT agent_setting_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  agent_id uuid NOT NULL CONSTRAINT agent_setting_agent_id_fkey REFERENCES agent(id) ON DELETE CASCADE CONSTRAINT agent_setting_agent_id_key UNIQUE,
  forward_after_rings integer,
  active_hours text,
  quiet_hours text,
  greeting text,
  recording_disclosure_text text,
  is_paused boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER agent_setting_set_updated_at BEFORE UPDATE ON agent_setting FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX agent_setting_restaurant_id_idx ON agent_setting (restaurant_id);

-- Texting is switched on only after approval (A2P 10DLC)  (source: Ours)
CREATE TABLE sms_registration (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT sms_registration_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  status text NOT NULL,
  submitted_at timestamptz,
  approved_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER sms_registration_set_updated_at BEFORE UPDATE ON sms_registration FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX sms_registration_restaurant_id_idx ON sms_registration (restaurant_id);

-- Where data comes from  (source: Ours)
CREATE TABLE data_source (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT data_source_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  type text NOT NULL CONSTRAINT data_source_type_check CHECK (type IN ('pos_export', 'pos_api', 'google', 'yelp', 'phone')),
  name text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER data_source_set_updated_at BEFORE UPDATE ON data_source FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX data_source_restaurant_id_idx ON data_source (restaurant_id);

-- One data pull: a one-time backfill, then every 15 minutes, plus a nightly re-pull  (source: Ours (the loader))
CREATE TABLE ingestion_run (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT ingestion_run_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  data_source_id uuid NOT NULL CONSTRAINT ingestion_run_data_source_id_fkey REFERENCES data_source(id) ON DELETE CASCADE,
  entity text NOT NULL,
  started_at timestamptz NOT NULL,
  finished_at timestamptz,
  range_from timestamptz,
  range_to timestamptz,
  status text NOT NULL CONSTRAINT ingestion_run_status_check CHECK (status IN ('running', 'success', 'failed')),
  rows_read integer,
  rows_inserted integer,
  rows_updated integer,
  rows_failed integer,
  error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER ingestion_run_set_updated_at BEFORE UPDATE ON ingestion_run FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX ingestion_run_restaurant_id_idx ON ingestion_run (restaurant_id);
CREATE INDEX ingestion_run_data_source_id_idx ON ingestion_run (data_source_id);
CREATE INDEX ingestion_run_restaurant_id_entity_idx ON ingestion_run (restaurant_id, entity);
COMMENT ON COLUMN ingestion_run.entity IS 'What this run loaded, e.g. orders, menu, staff, shifts, reviews, settings';
COMMENT ON COLUMN ingestion_run.status IS 'running while loading; success only if the whole range loaded; otherwise failed';
COMMENT ON COLUMN ingestion_run.range_to IS 'End of the loaded period, exclusive: the run covers range_from <= t < range_to';

-- The untouched record from each pull, kept for checking and reloading  (source: Loader)
CREATE TABLE raw_import (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT raw_import_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  ingestion_run_id uuid NOT NULL CONSTRAINT raw_import_ingestion_run_id_fkey REFERENCES ingestion_run(id) ON DELETE CASCADE,
  entity text NOT NULL,
  pos_id text,
  payload jsonb NOT NULL,
  received_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT raw_import_restaurant_id_ingestion_run_id_entity_pos_id_key UNIQUE (restaurant_id, ingestion_run_id, entity, pos_id)
);
CREATE TRIGGER raw_import_set_updated_at BEFORE UPDATE ON raw_import FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX raw_import_restaurant_id_idx ON raw_import (restaurant_id);
CREATE INDEX raw_import_ingestion_run_id_idx ON raw_import (ingestion_run_id);

-- ======================================================================
-- Layer 0: restaurant knowledge
-- ======================================================================

-- Opening hours, one row per weekday and service  (source: the POS: Online Setup > Online Schedule)
CREATE TABLE opening_hours (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT opening_hours_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  service text NOT NULL CONSTRAINT opening_hours_service_check CHECK (service IN ('dine_in', 'pickup', 'delivery')),
  weekday smallint NOT NULL,
  open_time time NOT NULL,
  close_time time NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT opening_hours_restaurant_id_service_weekday_open_time_key UNIQUE (restaurant_id, service, weekday, open_time),
  CONSTRAINT opening_hours_check1 CHECK (weekday BETWEEN 0 AND 6),
  CONSTRAINT opening_hours_check2 CHECK (close_time > open_time)
);
CREATE TRIGGER opening_hours_set_updated_at BEFORE UPDATE ON opening_hours FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX opening_hours_restaurant_id_idx ON opening_hours (restaurant_id);

-- Days the restaurant is closed  (source: the POS: Closed Days; owner notes)
CREATE TABLE closure (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT closure_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  start_date date NOT NULL,
  end_date date NOT NULL,
  reason text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT closure_check1 CHECK (end_date >= start_date)
);
CREATE TRIGGER closure_set_updated_at BEFORE UPDATE ON closure FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX closure_restaurant_id_idx ON closure (restaurant_id);

-- Something the owner told the Brain  (source: Owner)
CREATE TABLE owner_note (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT owner_note_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  app_user_id uuid CONSTRAINT owner_note_app_user_id_fkey REFERENCES app_user(id) ON DELETE SET NULL,
  text text NOT NULL,
  source text NOT NULL CONSTRAINT owner_note_source_check CHECK (source IN ('voice', 'email', 'text', 'dashboard')),
  effective_from date,
  effective_to date,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER owner_note_set_updated_at BEFORE UPDATE ON owner_note FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX owner_note_restaurant_id_idx ON owner_note (restaurant_id);
CREATE INDEX owner_note_app_user_id_idx ON owner_note (app_user_id);

-- Free-text facts the agent can tell callers (parking, policies). Not hours: those are in opening_hours  (source: the POS: Tip, Rewards, Dining Options; owner)
CREATE TABLE restaurant_fact (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT restaurant_fact_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  owner_note_id uuid CONSTRAINT restaurant_fact_owner_note_id_fkey REFERENCES owner_note(id) ON DELETE SET NULL,
  key text NOT NULL,
  value text NOT NULL,
  is_caller_safe boolean NOT NULL DEFAULT false,
  source text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT restaurant_fact_restaurant_id_key_key UNIQUE (restaurant_id, key)
);
CREATE TRIGGER restaurant_fact_set_updated_at BEFORE UPDATE ON restaurant_fact FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX restaurant_fact_restaurant_id_idx ON restaurant_fact (restaurant_id);
CREATE INDEX restaurant_fact_owner_note_id_idx ON restaurant_fact (owner_note_id);

-- Service, convenience and delivery fees  (source: the POS: Settings > Charges, Delivery Settings)
CREATE TABLE fee_rule (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT fee_rule_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  kind text NOT NULL,
  channel text NOT NULL CONSTRAINT fee_rule_channel_check CHECK (channel IN ('pos', 'kiosk', 'online_pickup', 'online_delivery', 'qr')),
  amount_type text NOT NULL,
  amount numeric(10,2) NOT NULL,
  minimum_order numeric(10,2),
  free_after numeric(10,2),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER fee_rule_set_updated_at BEFORE UPDATE ON fee_rule FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX fee_rule_restaurant_id_idx ON fee_rule (restaurant_id);

-- A table in the restaurant  (source: the POS: Table Management)
CREATE TABLE dining_table (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT dining_table_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  name text NOT NULL,
  floor text,
  seats smallint NOT NULL,
  is_active boolean NOT NULL DEFAULT false,
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT dining_table_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER dining_table_set_updated_at BEFORE UPDATE ON dining_table FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX dining_table_restaurant_id_idx ON dining_table (restaurant_id);

-- Menu section  (source: the POS: Menus > Categories)
CREATE TABLE menu_category (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT menu_category_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  name text NOT NULL,
  sort_order integer,
  is_active boolean NOT NULL DEFAULT false,
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT menu_category_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER menu_category_set_updated_at BEFORE UPDATE ON menu_category FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX menu_category_restaurant_id_idx ON menu_category (restaurant_id);

-- A dish or drink. current_price is updated by the loader together with menu_item_version  (source: the POS: Menus > Items, Popular, UpSell)
CREATE TABLE menu_item (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT menu_item_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  menu_category_id uuid CONSTRAINT menu_item_menu_category_id_fkey REFERENCES menu_category(id) ON DELETE SET NULL,
  name text NOT NULL,
  description text,
  current_price numeric(10,2) NOT NULL,
  base_price numeric(10,2),
  pickup_price numeric(10,2),
  delivery_price numeric(10,2),
  qr_price numeric(10,2),
  cost numeric(10,2),
  tax_rate_id uuid CONSTRAINT menu_item_tax_rate_id_fkey REFERENCES tax_rate(id) ON DELETE SET NULL,
  is_active boolean NOT NULL DEFAULT false,
  is_out_of_stock boolean NOT NULL DEFAULT false,
  available_on text[],
  is_alcohol boolean NOT NULL DEFAULT false,
  is_popular boolean NOT NULL DEFAULT false,
  is_upsell boolean NOT NULL DEFAULT false,
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT menu_item_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER menu_item_set_updated_at BEFORE UPDATE ON menu_item FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX menu_item_restaurant_id_idx ON menu_item (restaurant_id);
CREATE INDEX menu_item_menu_category_id_idx ON menu_item (menu_category_id);
CREATE INDEX menu_item_tax_rate_id_idx ON menu_item (tax_rate_id);
COMMENT ON COLUMN menu_item.menu_category_id IS 'Main category; NULL when the item has no category in the POS';
COMMENT ON COLUMN menu_item.pickup_price IS 'Online pickup price; NULL means the same as current_price';
COMMENT ON COLUMN menu_item.delivery_price IS 'Online delivery price; NULL means the same as current_price';
COMMENT ON COLUMN menu_item.qr_price IS 'QR table-ordering price; NULL means the same as current_price';

-- Every name and price a dish has had (append-only)  (source: Built by the loader)
CREATE TABLE menu_item_version (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT menu_item_version_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  menu_item_id uuid NOT NULL CONSTRAINT menu_item_version_menu_item_id_fkey REFERENCES menu_item(id) ON DELETE CASCADE,
  name text NOT NULL,
  price numeric(10,2) NOT NULL,
  effective_from timestamptz NOT NULL,
  effective_to timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT menu_item_version_check1 CHECK (effective_to IS NULL OR effective_to > effective_from)
);
CREATE TRIGGER menu_item_version_set_updated_at BEFORE UPDATE ON menu_item_version FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX menu_item_version_restaurant_id_idx ON menu_item_version (restaurant_id);
CREATE INDEX menu_item_version_menu_item_id_idx ON menu_item_version (menu_item_id);
CREATE UNIQUE INDEX menu_item_version_one_open ON menu_item_version (menu_item_id) WHERE effective_to IS NULL;

-- A choice group such as Size or Meat Choice  (source: the POS: Menus > Modifier Groups)
CREATE TABLE modifier_group (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT modifier_group_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  name text NOT NULL,
  is_required boolean NOT NULL DEFAULT false,
  max_choices smallint,
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT modifier_group_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER modifier_group_set_updated_at BEFORE UPDATE ON modifier_group FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX modifier_group_restaurant_id_idx ON modifier_group (restaurant_id);

-- One choice inside a group  (source: the POS: Menus > Modifiers)
CREATE TABLE modifier (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT modifier_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  modifier_group_id uuid NOT NULL CONSTRAINT modifier_modifier_group_id_fkey REFERENCES modifier_group(id) ON DELETE CASCADE,
  name text NOT NULL,
  price numeric(10,2) NOT NULL,
  cost numeric(10,2),
  sort_order integer,
  is_out_of_stock boolean NOT NULL DEFAULT false,
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT modifier_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER modifier_set_updated_at BEFORE UPDATE ON modifier FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX modifier_restaurant_id_idx ON modifier (restaurant_id);
CREATE INDEX modifier_modifier_group_id_idx ON modifier (modifier_group_id);

-- Link table: which modifier groups apply to which dish  (source: the POS: Items)
CREATE TABLE item_modifier_group (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT item_modifier_group_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  menu_item_id uuid NOT NULL CONSTRAINT item_modifier_group_menu_item_id_fkey REFERENCES menu_item(id) ON DELETE CASCADE,
  modifier_group_id uuid NOT NULL CONSTRAINT item_modifier_group_modifier_group_id_fkey REFERENCES modifier_group(id) ON DELETE CASCADE,
  sort_order integer,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT item_modifier_group_menu_item_id_modifier_group_id_key UNIQUE (menu_item_id, modifier_group_id)
);
CREATE TRIGGER item_modifier_group_set_updated_at BEFORE UPDATE ON item_modifier_group FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX item_modifier_group_restaurant_id_idx ON item_modifier_group (restaurant_id);
CREATE INDEX item_modifier_group_menu_item_id_idx ON item_modifier_group (menu_item_id);
CREATE INDEX item_modifier_group_modifier_group_id_idx ON item_modifier_group (modifier_group_id);

-- Link table: every category an item is in, the main one included; menu_item.menu_category_id is the main one  (source: the POS: Menus > Items)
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

-- Time-based menu such as Happy Hour  (source: the POS: Settings > Time Based Menu)
CREATE TABLE menu_schedule (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT menu_schedule_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  name text NOT NULL,
  start_time time NOT NULL,
  end_time time NOT NULL,
  weekdays smallint[] NOT NULL,
  is_active boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER menu_schedule_set_updated_at BEFORE UPDATE ON menu_schedule FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX menu_schedule_restaurant_id_idx ON menu_schedule (restaurant_id);

-- Link table: which categories a time-based menu shows  (source: the POS: Settings > Time Based Menu)
CREATE TABLE menu_schedule_category (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT menu_schedule_category_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  menu_schedule_id uuid NOT NULL CONSTRAINT menu_schedule_category_menu_schedule_id_fkey REFERENCES menu_schedule(id) ON DELETE CASCADE,
  menu_category_id uuid NOT NULL CONSTRAINT menu_schedule_category_menu_category_id_fkey REFERENCES menu_category(id) ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT menu_schedule_category_menu_schedule_id_menu_category_id_key UNIQUE (menu_schedule_id, menu_category_id)
);
CREATE TRIGGER menu_schedule_category_set_updated_at BEFORE UPDATE ON menu_schedule_category FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX menu_schedule_category_restaurant_id_idx ON menu_schedule_category (restaurant_id);
CREATE INDEX menu_schedule_category_menu_schedule_id_idx ON menu_schedule_category (menu_schedule_id);
CREATE INDEX menu_schedule_category_menu_category_id_idx ON menu_schedule_category (menu_category_id);

-- Discounts and coupons  (source: the POS: Settings > Discount, Coupons)
CREATE TABLE promotion (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT promotion_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  kind text NOT NULL CONSTRAINT promotion_kind_check CHECK (kind IN ('discount', 'coupon')),
  title text NOT NULL,
  code text,
  discount_type text NOT NULL,
  discount_value numeric(10,2) NOT NULL,
  applies_to text,
  min_order numeric(10,2),
  start_date date,
  end_date date,
  usage_limit integer,
  redeemed_count integer,
  is_active boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER promotion_set_updated_at BEFORE UPDATE ON promotion FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX promotion_restaurant_id_idx ON promotion (restaurant_id);

-- Rewards program rules  (source: the POS: Rewards)
CREATE TABLE loyalty_rule (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT loyalty_rule_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  points_per_dollar numeric(6,2) NOT NULL,
  reward_name text NOT NULL,
  points_cost integer NOT NULL,
  is_active boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER loyalty_rule_set_updated_at BEFORE UPDATE ON loyalty_rule FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX loyalty_rule_restaurant_id_idx ON loyalty_rule (restaurant_id);

-- Tax codes  (source: the POS: Settings > Tax)
CREATE TABLE tax_rate (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT tax_rate_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  code text NOT NULL,
  rate numeric(6,4) NOT NULL,
  is_active boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT tax_rate_restaurant_id_code_key UNIQUE (restaurant_id, code)
);
CREATE TRIGGER tax_rate_set_updated_at BEFORE UPDATE ON tax_rate FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX tax_rate_restaurant_id_idx ON tax_rate (restaurant_id);

-- A person who works at the restaurant. Owner-only. No pay data  (source: the POS: Employee List, Roles)
CREATE TABLE staff_member (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT staff_member_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  name text NOT NULL,
  department text,
  position text,
  role text,
  is_active boolean NOT NULL DEFAULT false,
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT staff_member_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER staff_member_set_updated_at BEFORE UPDATE ON staff_member FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX staff_member_restaurant_id_idx ON staff_member (restaurant_id);

-- When staff worked. Owner-only  (source: the POS: Employee > Timesheet)
CREATE TABLE shift (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT shift_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  staff_member_id uuid NOT NULL CONSTRAINT shift_staff_member_id_fkey REFERENCES staff_member(id) ON DELETE CASCADE,
  clock_in_at timestamptz NOT NULL,
  clock_out_at timestamptz,
  paid_break_minutes integer,
  unpaid_break_minutes integer,
  regular_hours numeric(5,2),
  overtime_hours numeric(5,2),
  tip numeric(10,2),
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT shift_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER shift_set_updated_at BEFORE UPDATE ON shift FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX shift_restaurant_id_idx ON shift (restaurant_id);
CREATE INDEX shift_staff_member_id_idx ON shift (staff_member_id);

-- A planned shift. Owner-only. Worked time stays in shift  (source: the POS: Employee > Schedule)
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

-- What was changed in POS and when (append-only). Owner-only  (source: the POS: Organization > Activity Logs)
CREATE TABLE config_change (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT config_change_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  occurred_at timestamptz NOT NULL,
  actor text,
  kind text NOT NULL,
  entity_type text,
  entity_id text,
  description text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER config_change_set_updated_at BEFORE UPDATE ON config_change FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX config_change_restaurant_id_idx ON config_change (restaurant_id);

-- ======================================================================
-- Layer 1: capture
-- ======================================================================

-- A customer or caller. Phone is stored only here. The owner can delete; the row stays as an empty shell  (source: the POS: Marketing > Customer List; calls; orders)
CREATE TABLE contact (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT contact_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  merged_into_contact_id uuid CONSTRAINT contact_merged_into_contact_id_fkey REFERENCES contact(id) ON DELETE SET NULL,
  name text,
  phone text,
  email text,
  pos_customer_id text,
  source text NOT NULL CONSTRAINT contact_source_check CHECK (source IN ('call', 'pos_customer', 'online_order', 'reservation')),
  preferences jsonb,
  loyalty_points_available integer,
  loyalty_points_earned integer,
  loyalty_balance numeric(10,2),
  deleted_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER contact_set_updated_at BEFORE UPDATE ON contact FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX contact_restaurant_id_idx ON contact (restaurant_id);
CREATE INDEX contact_merged_into_contact_id_idx ON contact (merged_into_contact_id);
CREATE UNIQUE INDEX contact_phone_unique ON contact (restaurant_id, phone) WHERE phone IS NOT NULL AND deleted_at IS NULL AND merged_into_contact_id IS NULL;

-- One call, text, online visit or QR scan, stored as it arrived  (source: Phone agent; online ordering)
CREATE TABLE interaction (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT interaction_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  contact_id uuid CONSTRAINT interaction_contact_id_fkey REFERENCES contact(id) ON DELETE SET NULL,
  agent_id uuid CONSTRAINT interaction_agent_id_fkey REFERENCES agent(id) ON DELETE SET NULL,
  channel text NOT NULL CONSTRAINT interaction_channel_check CHECK (channel IN ('pos', 'kiosk', 'online', 'qr', 'call', 'sms')),
  direction text NOT NULL CONSTRAINT interaction_direction_check CHECK (direction IN ('inbound', 'outbound')),
  started_at timestamptz NOT NULL,
  ended_at timestamptz,
  ring_count smallint,
  answered_by text CONSTRAINT interaction_answered_by_check CHECK (answered_by IN ('agent', 'staff', 'missed')),
  raw_payload jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER interaction_set_updated_at BEFORE UPDATE ON interaction FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX interaction_restaurant_id_idx ON interaction (restaurant_id);
CREATE INDEX interaction_contact_id_idx ON interaction (contact_id);
CREATE INDEX interaction_agent_id_idx ON interaction (agent_id);

-- Audio and transcript of a call  (source: Phone agent)
CREATE TABLE recording (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT recording_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  interaction_id uuid NOT NULL CONSTRAINT recording_interaction_id_fkey REFERENCES interaction(id) ON DELETE CASCADE CONSTRAINT recording_interaction_id_key UNIQUE,
  audio_ref text,
  transcript text,
  keep_until date,
  purged_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER recording_set_updated_at BEFORE UPDATE ON recording FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX recording_restaurant_id_idx ON recording (restaurant_id);

-- A text message. contact_id is filled only when there is no interaction (for example a campaign text)  (source: Phone agent)
CREATE TABLE message (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT message_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  interaction_id uuid CONSTRAINT message_interaction_id_fkey REFERENCES interaction(id) ON DELETE SET NULL,
  contact_id uuid CONSTRAINT message_contact_id_fkey REFERENCES contact(id) ON DELETE SET NULL,
  direction text NOT NULL CONSTRAINT message_direction_check CHECK (direction IN ('inbound', 'outbound')),
  body text,
  sent_at timestamptz NOT NULL,
  status text NOT NULL,
  purpose text NOT NULL CONSTRAINT message_purpose_check CHECK (purpose IN ('transactional', 'marketing')),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER message_set_updated_at BEFORE UPDATE ON message FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX message_restaurant_id_idx ON message (restaurant_id);
CREATE INDEX message_interaction_id_idx ON message (interaction_id);
CREATE INDEX message_contact_id_idx ON message (contact_id);

-- A public review  (source: the POS: Marketing > Reviews; Google; Yelp)
CREATE TABLE review (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT review_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  source text NOT NULL CONSTRAINT review_source_check CHECK (source IN ('google', 'yelp', 'pos')),
  source_review_id text,
  reviewer_name text,
  rating numeric(2,1),
  text text,
  published_at timestamptz,
  reply_text text,
  replied_at timestamptz,
  fetched_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT review_restaurant_id_source_source_review_id_key UNIQUE (restaurant_id, source, source_review_id),
  CONSTRAINT review_check1 CHECK (rating IS NULL OR rating BETWEEN 0 AND 5)
);
CREATE TRIGGER review_set_updated_at BEFORE UPDATE ON review FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX review_restaurant_id_idx ON review (restaurant_id);

-- A table booking, including requests turned away when full. contact_id only when there is no interaction  (source: Ours (phone agent); POS Waitlist)
CREATE TABLE reservation (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT reservation_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  interaction_id uuid CONSTRAINT reservation_interaction_id_fkey REFERENCES interaction(id) ON DELETE SET NULL,
  contact_id uuid CONSTRAINT reservation_contact_id_fkey REFERENCES contact(id) ON DELETE SET NULL,
  dining_table_id uuid CONSTRAINT reservation_dining_table_id_fkey REFERENCES dining_table(id) ON DELETE SET NULL,
  party_size smallint NOT NULL,
  requested_for timestamptz NOT NULL,
  booked_for timestamptz,
  duration_minutes smallint,
  status text NOT NULL CONSTRAINT reservation_status_check CHECK (status IN ('confirmed', 'declined_full', 'waitlisted', 'cancelled', 'no_show', 'completed')),
  is_alternative_offered boolean NOT NULL DEFAULT false,
  is_alternative_accepted boolean,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT reservation_check1 CHECK (party_size > 0),
  CONSTRAINT reservation_check2 CHECK (status <> 'declined_full' OR booked_for IS NULL)
);
CREATE TRIGGER reservation_set_updated_at BEFORE UPDATE ON reservation FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX reservation_restaurant_id_idx ON reservation (restaurant_id);
CREATE INDEX reservation_interaction_id_idx ON reservation (interaction_id);
CREATE INDEX reservation_contact_id_idx ON reservation (contact_id);
CREATE INDEX reservation_dining_table_id_idx ON reservation (dining_table_id);

-- A file the owner sent (invoice, price sheet). Later version  (source: Owner)
CREATE TABLE owner_document (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT owner_document_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  owner_note_id uuid NOT NULL CONSTRAINT owner_document_owner_note_id_fkey REFERENCES owner_note(id) ON DELETE CASCADE,
  file_ref text NOT NULL,
  type text,
  uploaded_at timestamptz NOT NULL,
  summary text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER owner_document_set_updated_at BEFORE UPDATE ON owner_document FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX owner_document_restaurant_id_idx ON owner_document (restaurant_id);
CREATE INDEX owner_document_owner_note_id_idx ON owner_document (owner_note_id);

-- ======================================================================
-- Layer 2: structured events
-- ======================================================================

-- One thing that happened, with its type and outcome. contact_id only when there is no interaction (for example a POS order)  (source: Loader (orders) and the AI pass (calls))
CREATE TABLE event (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT event_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  interaction_id uuid CONSTRAINT event_interaction_id_fkey REFERENCES interaction(id) ON DELETE SET NULL,
  contact_id uuid CONSTRAINT event_contact_id_fkey REFERENCES contact(id) ON DELETE SET NULL,
  channel text NOT NULL CONSTRAINT event_channel_check CHECK (channel IN ('pos', 'kiosk', 'online', 'qr', 'call', 'sms')),
  type text NOT NULL CONSTRAINT event_type_check CHECK (type IN ('order', 'hours', 'reservation', 'catering', 'complaint', 'other')),
  occurred_at timestamptz NOT NULL,
  outcome text,
  sentiment text,
  summary text,
  confidence numeric(3,2),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER event_set_updated_at BEFORE UPDATE ON event FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX event_restaurant_id_idx ON event (restaurant_id);
CREATE INDEX event_interaction_id_idx ON event (interaction_id);
CREATE INDEX event_contact_id_idx ON event (contact_id);

-- Money detail for an order event. POS totals are the official numbers  (source: the POS: Reports > Order History)
CREATE TABLE sales_order (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT sales_order_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  event_id uuid NOT NULL CONSTRAINT sales_order_event_id_fkey REFERENCES event(id) ON DELETE CASCADE CONSTRAINT sales_order_event_id_key UNIQUE,
  dining_table_id uuid CONSTRAINT sales_order_dining_table_id_fkey REFERENCES dining_table(id) ON DELETE SET NULL,
  promotion_id uuid CONSTRAINT sales_order_promotion_id_fkey REFERENCES promotion(id) ON DELETE SET NULL,
  order_number text,
  dining_option text,
  status text NOT NULL,
  ordered_at timestamptz NOT NULL,
  paid_at timestamptz,
  gross numeric(10,2) NOT NULL,
  discount numeric(10,2),
  tax numeric(10,2),
  tip numeric(10,2),
  service_fee numeric(10,2),
  convenience_fee numeric(10,2),
  delivery_fee numeric(10,2),
  net numeric(10,2) NOT NULL,
  amount_paid numeric(10,2),
  amount_refunded numeric(10,2),
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT sales_order_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER sales_order_set_updated_at BEFORE UPDATE ON sales_order FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX sales_order_restaurant_id_idx ON sales_order (restaurant_id);
CREATE INDEX sales_order_dining_table_id_idx ON sales_order (dining_table_id);
CREATE INDEX sales_order_promotion_id_idx ON sales_order (promotion_id);
COMMENT ON COLUMN sales_order.net IS 'POS Net Sales for this order: gross - discount - food part of refunds; excludes tax, tip and fees';

-- How an order was paid (no card numbers)  (source: the POS: Order History, Elavon)
CREATE TABLE payment (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT payment_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  sales_order_id uuid NOT NULL CONSTRAINT payment_sales_order_id_fkey REFERENCES sales_order(id) ON DELETE CASCADE,
  method text NOT NULL CONSTRAINT payment_method_check CHECK (method IN ('cash', 'card', 'gift_card', 'other')),
  card_network text,
  amount numeric(10,2) NOT NULL,
  tip numeric(10,2),
  paid_at timestamptz NOT NULL,
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT payment_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER payment_set_updated_at BEFORE UPDATE ON payment FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX payment_restaurant_id_idx ON payment (restaurant_id);
CREATE INDEX payment_sales_order_id_idx ON payment (sales_order_id);

-- One line on an order. Name and price are frozen at the time of sale  (source: the POS: Order History)
CREATE TABLE order_refund (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT order_refund_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  sales_order_id uuid NOT NULL CONSTRAINT order_refund_sales_order_id_fkey REFERENCES sales_order(id) ON DELETE CASCADE,
  refunded_at timestamptz NOT NULL,
  food numeric(10,2) NOT NULL,
  discount numeric(10,2) NOT NULL DEFAULT 0,
  tax numeric(10,2) NOT NULL DEFAULT 0,
  tip numeric(10,2) NOT NULL DEFAULT 0,
  service_fee numeric(10,2) NOT NULL DEFAULT 0,
  convenience_fee numeric(10,2) NOT NULL DEFAULT 0,
  amount numeric(10,2) NOT NULL,
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT order_refund_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER order_refund_set_updated_at BEFORE UPDATE ON order_refund FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX order_refund_restaurant_id_refunded_at_idx ON order_refund (restaurant_id, refunded_at);
CREATE INDEX order_refund_sales_order_id_idx ON order_refund (sales_order_id);

COMMENT ON TABLE order_refund IS 'A refund made on a later local day than its order was paid; counted on its own day, as POS does (source: the POS: Order History)';
COMMENT ON COLUMN order_refund.food IS 'Refunded items at full price (POS Refunds); Net Sales drops by food - discount';
COMMENT ON COLUMN order_refund.amount IS 'All money returned to the customer';

CREATE TABLE order_item (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT order_item_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  sales_order_id uuid NOT NULL CONSTRAINT order_item_sales_order_id_fkey REFERENCES sales_order(id) ON DELETE CASCADE,
  menu_item_id uuid CONSTRAINT order_item_menu_item_id_fkey REFERENCES menu_item(id) ON DELETE SET NULL,
  item_name_at_sale text NOT NULL,
  quantity integer NOT NULL,
  unit_price numeric(10,2) NOT NULL,
  line_total numeric(10,2) NOT NULL,
  notes text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT order_item_check1 CHECK (quantity > 0)
);
CREATE TRIGGER order_item_set_updated_at BEFORE UPDATE ON order_item FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX order_item_restaurant_id_idx ON order_item (restaurant_id);
CREATE INDEX order_item_sales_order_id_idx ON order_item (sales_order_id);
CREATE INDEX order_item_menu_item_id_idx ON order_item (menu_item_id);

-- A choice made on an order line  (source: the POS: Order History)
CREATE TABLE order_item_modifier (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT order_item_modifier_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  order_item_id uuid NOT NULL CONSTRAINT order_item_modifier_order_item_id_fkey REFERENCES order_item(id) ON DELETE CASCADE,
  modifier_id uuid CONSTRAINT order_item_modifier_modifier_id_fkey REFERENCES modifier(id) ON DELETE SET NULL,
  name_at_sale text NOT NULL,
  price numeric(10,2) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER order_item_modifier_set_updated_at BEFORE UPDATE ON order_item_modifier FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX order_item_modifier_restaurant_id_idx ON order_item_modifier (restaurant_id);
CREATE INDEX order_item_modifier_order_item_id_idx ON order_item_modifier (order_item_id);
CREATE INDEX order_item_modifier_modifier_id_idx ON order_item_modifier (modifier_id);

-- A dish mentioned in a call  (source: The AI pass)
CREATE TABLE event_item (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT event_item_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  event_id uuid NOT NULL CONSTRAINT event_item_event_id_fkey REFERENCES event(id) ON DELETE CASCADE,
  menu_item_id uuid CONSTRAINT event_item_menu_item_id_fkey REFERENCES menu_item(id) ON DELETE SET NULL,
  text_as_said text NOT NULL,
  quantity integer,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER event_item_set_updated_at BEFORE UPDATE ON event_item FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX event_item_restaurant_id_idx ON event_item (restaurant_id);
CREATE INDEX event_item_event_id_idx ON event_item (event_id);
CREATE INDEX event_item_menu_item_id_idx ON event_item (menu_item_id);

-- A question a caller asked, and the fact used to answer it  (source: The AI pass)
CREATE TABLE event_question (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT event_question_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  event_id uuid NOT NULL CONSTRAINT event_question_event_id_fkey REFERENCES event(id) ON DELETE CASCADE,
  restaurant_fact_id uuid CONSTRAINT event_question_restaurant_fact_id_fkey REFERENCES restaurant_fact(id) ON DELETE SET NULL,
  question text NOT NULL,
  topic text,
  is_answered boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER event_question_set_updated_at BEFORE UPDATE ON event_question FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX event_question_restaurant_id_idx ON event_question (restaurant_id);
CREATE INDEX event_question_event_id_idx ON event_question (event_id);
CREATE INDEX event_question_restaurant_fact_id_idx ON event_question (restaurant_fact_id);

-- A customer said yes, no or STOP (append-only). The only place consent is stored  (source: Phone agent; POS customer list (with records))
CREATE TABLE consent_event (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT consent_event_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  contact_id uuid NOT NULL CONSTRAINT consent_event_contact_id_fkey REFERENCES contact(id) ON DELETE CASCADE,
  interaction_id uuid CONSTRAINT consent_event_interaction_id_fkey REFERENCES interaction(id) ON DELETE SET NULL,
  kind text NOT NULL CONSTRAINT consent_event_kind_check CHECK (kind IN ('recording', 'transactional_sms', 'marketing_sms', 'marketing_email')),
  action text NOT NULL CONSTRAINT consent_event_action_check CHECK (action IN ('granted', 'declined', 'revoked')),
  source text NOT NULL,
  method text,
  script_version text,
  occurred_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER consent_event_set_updated_at BEFORE UPDATE ON consent_event FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX consent_event_restaurant_id_idx ON consent_event (restaurant_id);
CREATE INDEX consent_event_contact_id_idx ON consent_event (contact_id);
CREATE INDEX consent_event_interaction_id_idx ON consent_event (interaction_id);

-- A callback, catering lead or complaint the owner must handle  (source: The AI pass)
CREATE TABLE action_item (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT action_item_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  event_id uuid NOT NULL CONSTRAINT action_item_event_id_fkey REFERENCES event(id) ON DELETE CASCADE,
  app_user_id uuid CONSTRAINT action_item_app_user_id_fkey REFERENCES app_user(id) ON DELETE SET NULL,
  kind text NOT NULL CONSTRAINT action_item_kind_check CHECK (kind IN ('callback', 'catering_lead', 'complaint')),
  status text NOT NULL,
  due_at timestamptz,
  party_size smallint,
  requested_date date,
  estimated_value numeric(10,2),
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER action_item_set_updated_at BEFORE UPDATE ON action_item FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX action_item_restaurant_id_idx ON action_item (restaurant_id);
CREATE INDEX action_item_event_id_idx ON action_item (event_id);
CREATE INDEX action_item_app_user_id_idx ON action_item (app_user_id);

-- ======================================================================
-- Layer 3: compiled
-- ======================================================================

-- Counts per customer, rebuilt on a schedule (not stored on contact)  (source: Built from interaction and sales_order)
CREATE TABLE contact_summary (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT contact_summary_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  contact_id uuid NOT NULL CONSTRAINT contact_summary_contact_id_fkey REFERENCES contact(id) ON DELETE CASCADE CONSTRAINT contact_summary_contact_id_key UNIQUE,
  call_count integer NOT NULL,
  order_count integer NOT NULL,
  first_seen_at timestamptz,
  last_call_at timestamptz,
  last_order_at timestamptz,
  channels_used text[],
  generated_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER contact_summary_set_updated_at BEFORE UPDATE ON contact_summary FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX contact_summary_restaurant_id_idx ON contact_summary (restaurant_id);

-- A typical customer group, for example weekend lunch families  (source: Built from orders)
CREATE TABLE customer_persona (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT customer_persona_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  name text NOT NULL,
  description text,
  rule jsonb,
  size integer,
  generated_at timestamptz NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER customer_persona_set_updated_at BEFORE UPDATE ON customer_persona FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX customer_persona_restaurant_id_idx ON customer_persona (restaurant_id);

-- Busy times by date and hour  (source: Built from orders and calls)
CREATE TABLE intel_demand_hourly (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT intel_demand_hourly_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  date date NOT NULL,
  hour smallint NOT NULL,
  order_count integer,
  net_sales numeric(12,2),
  call_count integer,
  missed_call_count integer,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT intel_demand_hourly_restaurant_id_date_hour_key UNIQUE (restaurant_id, date, hour),
  CONSTRAINT intel_demand_hourly_check1 CHECK (hour BETWEEN 0 AND 23)
);
CREATE TRIGGER intel_demand_hourly_set_updated_at BEFORE UPDATE ON intel_demand_hourly FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX intel_demand_hourly_restaurant_id_idx ON intel_demand_hourly (restaurant_id);

-- What sells, per dish per day  (source: Built from orders)
CREATE TABLE intel_item_demand (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT intel_item_demand_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  menu_item_id uuid NOT NULL CONSTRAINT intel_item_demand_menu_item_id_fkey REFERENCES menu_item(id) ON DELETE CASCADE,
  date date NOT NULL,
  quantity integer NOT NULL,
  revenue numeric(12,2) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT intel_item_demand_restaurant_id_menu_item_id_date_key UNIQUE (restaurant_id, menu_item_id, date)
);
CREATE TRIGGER intel_item_demand_set_updated_at BEFORE UPDATE ON intel_item_demand FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX intel_item_demand_restaurant_id_idx ON intel_item_demand (restaurant_id);
CREATE INDEX intel_item_demand_menu_item_id_idx ON intel_item_demand (menu_item_id);

-- What callers keep asking  (source: Built from event_question)
CREATE TABLE intel_question_rank (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT intel_question_rank_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  period_start date NOT NULL,
  period_end date NOT NULL,
  topic text NOT NULL,
  ask_count integer NOT NULL,
  unanswered_count integer NOT NULL,
  suggested_fix text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER intel_question_rank_set_updated_at BEFORE UPDATE ON intel_question_rank FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX intel_question_rank_restaurant_id_idx ON intel_question_rank (restaurant_id);

-- What reviews praise or complain about  (source: Built from reviews and complaints)
CREATE TABLE intel_review_theme (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT intel_review_theme_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  period_start date NOT NULL,
  period_end date NOT NULL,
  theme text NOT NULL,
  polarity text NOT NULL,
  review_count integer NOT NULL,
  sample_review_ids uuid[],
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER intel_review_theme_set_updated_at BEFORE UPDATE ON intel_review_theme FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX intel_review_theme_restaurant_id_idx ON intel_review_theme (restaurant_id);

-- A written finding for the owner  (source: Built by the AI)
CREATE TABLE intel_insight (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT intel_insight_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  period_start date,
  period_end date,
  kind text NOT NULL,
  text text NOT NULL,
  evidence jsonb,
  generated_at timestamptz NOT NULL,
  model_version text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER intel_insight_set_updated_at BEFORE UPDATE ON intel_insight FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX intel_insight_restaurant_id_idx ON intel_insight (restaurant_id);

-- Anonymised numbers shared across restaurants. No contact data and no restaurant_id  (source: Built from many restaurants (only if allowed))
CREATE TABLE agg_observation (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  metric text NOT NULL,
  cuisine text,
  metro text,
  daypart text,
  value numeric NOT NULL,
  restaurant_count integer NOT NULL,
  period_start date NOT NULL,
  period_end date NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER agg_observation_set_updated_at BEFORE UPDATE ON agg_observation FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ======================================================================
-- Layer 4: use
-- ======================================================================

-- The weekly summary sent to the owner  (source: Built from Layer 3)
CREATE TABLE weekly_digest (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT weekly_digest_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  week_start date NOT NULL,
  week_end date NOT NULL,
  content text,
  channel text NOT NULL CONSTRAINT weekly_digest_channel_check CHECK (channel IN ('email', 'sms', 'whatsapp')),
  sent_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT weekly_digest_restaurant_id_week_start_key UNIQUE (restaurant_id, week_start)
);
CREATE TRIGGER weekly_digest_set_updated_at BEFORE UPDATE ON weekly_digest FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX weekly_digest_restaurant_id_idx ON weekly_digest (restaurant_id);

-- Link table: which insights a weekly digest shows  (source: Built with the digest)
CREATE TABLE weekly_digest_insight (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT weekly_digest_insight_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  weekly_digest_id uuid NOT NULL CONSTRAINT weekly_digest_insight_weekly_digest_id_fkey REFERENCES weekly_digest(id) ON DELETE CASCADE,
  intel_insight_id uuid NOT NULL CONSTRAINT weekly_digest_insight_intel_insight_id_fkey REFERENCES intel_insight(id) ON DELETE CASCADE,
  sort_order integer,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT weekly_digest_insight_weekly_digest_id_intel_insight_id_key UNIQUE (weekly_digest_id, intel_insight_id)
);
CREATE TRIGGER weekly_digest_insight_set_updated_at BEFORE UPDATE ON weekly_digest_insight FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX weekly_digest_insight_restaurant_id_idx ON weekly_digest_insight (restaurant_id);
CREATE INDEX weekly_digest_insight_weekly_digest_id_idx ON weekly_digest_insight (weekly_digest_id);
CREATE INDEX weekly_digest_insight_intel_insight_id_idx ON weekly_digest_insight (intel_insight_id);

-- Marketing campaign history (sending comes in v1.5)  (source: the POS: Marketing > Automated Campaigns)
CREATE TABLE campaign (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT campaign_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  name text NOT NULL,
  description text,
  start_date date,
  end_date date,
  segment text,
  audience_size integer,
  email_sent_count integer,
  sms_sent_count integer,
  is_active boolean NOT NULL DEFAULT false,
  pos_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT campaign_restaurant_id_pos_id_key UNIQUE (restaurant_id, pos_id)
);
CREATE TRIGGER campaign_set_updated_at BEFORE UPDATE ON campaign FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX campaign_restaurant_id_idx ON campaign (restaurant_id);

-- Link table: who a campaign went to  (source: Ours (v1.5))
CREATE TABLE campaign_recipient (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT campaign_recipient_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  campaign_id uuid NOT NULL CONSTRAINT campaign_recipient_campaign_id_fkey REFERENCES campaign(id) ON DELETE CASCADE,
  contact_id uuid NOT NULL CONSTRAINT campaign_recipient_contact_id_fkey REFERENCES contact(id) ON DELETE CASCADE,
  channel text NOT NULL,
  sent_at timestamptz,
  status text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT campaign_recipient_campaign_id_contact_id_channel_key UNIQUE (campaign_id, contact_id, channel)
);
CREATE TRIGGER campaign_recipient_set_updated_at BEFORE UPDATE ON campaign_recipient FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX campaign_recipient_restaurant_id_idx ON campaign_recipient (restaurant_id);
CREATE INDEX campaign_recipient_campaign_id_idx ON campaign_recipient (campaign_id);
CREATE INDEX campaign_recipient_contact_id_idx ON campaign_recipient (contact_id);

-- Calls that went wrong, reviewed weekly  (source: The AI pass)
CREATE TABLE failed_call_review (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT failed_call_review_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  event_id uuid NOT NULL CONSTRAINT failed_call_review_event_id_fkey REFERENCES event(id) ON DELETE CASCADE,
  reason text NOT NULL,
  status text NOT NULL,
  fix_applied text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER failed_call_review_set_updated_at BEFORE UPDATE ON failed_call_review FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX failed_call_review_restaurant_id_idx ON failed_call_review (restaurant_id);
CREATE INDEX failed_call_review_event_id_idx ON failed_call_review (event_id);

-- POS lead score (meaning to be confirmed; only with consent)  (source: Built from Layer 3)
CREATE TABLE lead_score (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT lead_score_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  contact_id uuid CONSTRAINT lead_score_contact_id_fkey REFERENCES contact(id) ON DELETE SET NULL,
  score numeric(5,2) NOT NULL,
  reasons text,
  is_consented boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER lead_score_set_updated_at BEFORE UPDATE ON lead_score FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX lead_score_restaurant_id_idx ON lead_score (restaurant_id);
CREATE INDEX lead_score_contact_id_idx ON lead_score (contact_id);

-- Every question asked of the Brain, for the 10-question test  (source: Question-answering layer)
CREATE TABLE qa_log (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id uuid NOT NULL CONSTRAINT qa_log_restaurant_id_fkey REFERENCES restaurant(id) ON DELETE CASCADE,
  asked_at timestamptz NOT NULL,
  asked_by text,
  channel text NOT NULL CONSTRAINT qa_log_channel_check CHECK (channel IN ('dashboard', 'whatsapp', 'sms')),
  question text NOT NULL,
  answer text,
  functions_called text[],
  is_correct boolean,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER qa_log_set_updated_at BEFORE UPDATE ON qa_log FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE INDEX qa_log_restaurant_id_idx ON qa_log (restaurant_id);

-- Links to tables defined later in the file

-- ======================================================================
-- Views
-- ======================================================================
-- Current consent per contact, read from the latest consent_event of each kind. Consent is never stored on contact.
CREATE VIEW contact_with_consent AS
SELECT c.*,
  COALESCE((SELECT ce.action = 'granted' FROM consent_event ce
            WHERE ce.contact_id = c.id AND ce.kind = 'transactional_sms'
            ORDER BY ce.occurred_at DESC LIMIT 1), false) AS transactional_consent,
  COALESCE((SELECT ce.action = 'granted' FROM consent_event ce
            WHERE ce.contact_id = c.id AND ce.kind = 'marketing_sms'
            ORDER BY ce.occurred_at DESC LIMIT 1), false) AS marketing_consent,
  COALESCE((SELECT ce.action = 'granted' FROM consent_event ce
            WHERE ce.contact_id = c.id AND ce.kind = 'recording'
            ORDER BY ce.occurred_at DESC LIMIT 1), false) AS recording_consent
FROM contact c
WHERE c.deleted_at IS NULL;

-- Append-only tables: rows are never edited (they can only be deleted when a whole restaurant or contact is erased on request).
CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END $$;
CREATE TRIGGER consent_event_append_only BEFORE UPDATE ON consent_event FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER config_change_append_only BEFORE UPDATE ON config_change FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER raw_import_append_only BEFORE UPDATE ON raw_import FOR EACH ROW EXECUTE FUNCTION forbid_change();  -- raw copies are kept exactly as received

-- Row-level security: every table with restaurant_id is visible only to users of that restaurant.
-- The policy expression (how a logged-in Supabase user maps to restaurant_id) is set when auth is built;
-- RLS is switched on now so no table is ever left open by mistake.
ALTER TABLE data_sharing_agreement ENABLE ROW LEVEL SECURITY;
ALTER TABLE app_user ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent ENABLE ROW LEVEL SECURITY;
ALTER TABLE agent_setting ENABLE ROW LEVEL SECURITY;
ALTER TABLE sms_registration ENABLE ROW LEVEL SECURITY;
ALTER TABLE data_source ENABLE ROW LEVEL SECURITY;
ALTER TABLE ingestion_run ENABLE ROW LEVEL SECURITY;
ALTER TABLE raw_import ENABLE ROW LEVEL SECURITY;
ALTER TABLE opening_hours ENABLE ROW LEVEL SECURITY;
ALTER TABLE closure ENABLE ROW LEVEL SECURITY;
ALTER TABLE owner_note ENABLE ROW LEVEL SECURITY;
ALTER TABLE restaurant_fact ENABLE ROW LEVEL SECURITY;
ALTER TABLE fee_rule ENABLE ROW LEVEL SECURITY;
ALTER TABLE dining_table ENABLE ROW LEVEL SECURITY;
ALTER TABLE menu_category ENABLE ROW LEVEL SECURITY;
ALTER TABLE menu_item ENABLE ROW LEVEL SECURITY;
ALTER TABLE menu_item_version ENABLE ROW LEVEL SECURITY;
ALTER TABLE modifier_group ENABLE ROW LEVEL SECURITY;
ALTER TABLE modifier ENABLE ROW LEVEL SECURITY;
ALTER TABLE item_modifier_group ENABLE ROW LEVEL SECURITY;
ALTER TABLE menu_item_category ENABLE ROW LEVEL SECURITY;
ALTER TABLE menu_schedule ENABLE ROW LEVEL SECURITY;
ALTER TABLE menu_schedule_category ENABLE ROW LEVEL SECURITY;
ALTER TABLE promotion ENABLE ROW LEVEL SECURITY;
ALTER TABLE loyalty_rule ENABLE ROW LEVEL SECURITY;
ALTER TABLE tax_rate ENABLE ROW LEVEL SECURITY;
ALTER TABLE staff_member ENABLE ROW LEVEL SECURITY;
ALTER TABLE shift ENABLE ROW LEVEL SECURITY;
ALTER TABLE staff_schedule ENABLE ROW LEVEL SECURITY;
ALTER TABLE config_change ENABLE ROW LEVEL SECURITY;
ALTER TABLE contact ENABLE ROW LEVEL SECURITY;
ALTER TABLE interaction ENABLE ROW LEVEL SECURITY;
ALTER TABLE recording ENABLE ROW LEVEL SECURITY;
ALTER TABLE message ENABLE ROW LEVEL SECURITY;
ALTER TABLE review ENABLE ROW LEVEL SECURITY;
ALTER TABLE reservation ENABLE ROW LEVEL SECURITY;
ALTER TABLE owner_document ENABLE ROW LEVEL SECURITY;
ALTER TABLE event ENABLE ROW LEVEL SECURITY;
ALTER TABLE sales_order ENABLE ROW LEVEL SECURITY;
ALTER TABLE payment ENABLE ROW LEVEL SECURITY;
ALTER TABLE order_refund ENABLE ROW LEVEL SECURITY;
ALTER TABLE order_item ENABLE ROW LEVEL SECURITY;
ALTER TABLE order_item_modifier ENABLE ROW LEVEL SECURITY;
ALTER TABLE event_item ENABLE ROW LEVEL SECURITY;
ALTER TABLE event_question ENABLE ROW LEVEL SECURITY;
ALTER TABLE consent_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE action_item ENABLE ROW LEVEL SECURITY;
ALTER TABLE contact_summary ENABLE ROW LEVEL SECURITY;
ALTER TABLE customer_persona ENABLE ROW LEVEL SECURITY;
ALTER TABLE intel_demand_hourly ENABLE ROW LEVEL SECURITY;
ALTER TABLE intel_item_demand ENABLE ROW LEVEL SECURITY;
ALTER TABLE intel_question_rank ENABLE ROW LEVEL SECURITY;
ALTER TABLE intel_review_theme ENABLE ROW LEVEL SECURITY;
ALTER TABLE intel_insight ENABLE ROW LEVEL SECURITY;
ALTER TABLE weekly_digest ENABLE ROW LEVEL SECURITY;
ALTER TABLE weekly_digest_insight ENABLE ROW LEVEL SECURITY;
ALTER TABLE campaign ENABLE ROW LEVEL SECURITY;
ALTER TABLE campaign_recipient ENABLE ROW LEVEL SECURITY;
ALTER TABLE failed_call_review ENABLE ROW LEVEL SECURITY;
ALTER TABLE lead_score ENABLE ROW LEVEL SECURITY;
ALTER TABLE qa_log ENABLE ROW LEVEL SECURITY;
