-- 0004: refunds made on a later day than the order was paid.
-- POS counts such a refund on the day it was made, not on the order's day. The order keeps its paid-day figures; each later refund is a
-- row here with its own time, so sales can be counted per day the way POS does.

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
ALTER TABLE order_refund ENABLE ROW LEVEL SECURITY;

COMMENT ON TABLE order_refund IS 'A refund made on a later local day than its order was paid; counted on its own day, as POS does (source: the POS: Order History)';
COMMENT ON COLUMN order_refund.food IS 'Refunded items at full price (POS Refunds); Net Sales drops by food - discount';
COMMENT ON COLUMN order_refund.amount IS 'All money returned to the customer';
