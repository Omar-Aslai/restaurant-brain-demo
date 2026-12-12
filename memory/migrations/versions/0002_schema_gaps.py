"""Schema gaps found by the POS dashboard mapping.

Adds: payment ids, paid/unpaid breaks, every category of an item, channel prices, item cost and tax,
the staff schedule, what each loader run covered (entity) and its allowed statuses, and smaller
POS fields (staff department, customer loyalty, campaign active). Renames shift.break_minutes.

Revision ID: 0002_schema_gaps
Revises: 0001_initial
Create Date: 2026-12-06
"""
from pathlib import Path

from alembic import op

revision = "0002_schema_gaps"
down_revision = "0001_initial"
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0002_schema_gaps.sql"


def upgrade() -> None:
    # Same approach as 0001: send the reviewed SQL file to the driver as-is.
    cursor = op.get_bind().connection.dbapi_connection.cursor()
    cursor.execute(SQL_FILE.read_text())


def downgrade() -> None:
    # Undo 0002_schema_gaps.sql in reverse order.
    op.execute("COMMENT ON COLUMN sales_order.net IS NULL")
    op.execute("ALTER TABLE payment DROP CONSTRAINT payment_restaurant_id_pos_id_key, DROP COLUMN pos_id")
    op.execute("ALTER TABLE campaign DROP COLUMN is_active")
    op.execute("ALTER TABLE contact DROP COLUMN loyalty_points_earned, DROP COLUMN loyalty_balance")
    op.execute("DROP TABLE staff_schedule")
    op.execute("ALTER TABLE shift DROP COLUMN paid_break_minutes")
    op.execute("ALTER TABLE shift RENAME COLUMN unpaid_break_minutes TO break_minutes")
    op.execute("ALTER TABLE staff_member DROP COLUMN department")
    op.execute("DROP TABLE menu_item_category")
    op.execute("ALTER TABLE tax_rate DROP CONSTRAINT tax_rate_restaurant_id_code_key")
    op.execute("ALTER TABLE modifier DROP COLUMN cost")
    op.execute("ALTER TABLE menu_item DROP COLUMN base_price, DROP COLUMN pickup_price, DROP COLUMN delivery_price, "
               "DROP COLUMN qr_price, DROP COLUMN cost, DROP COLUMN tax_rate_id")  # also drops its FK and index
    op.execute("COMMENT ON COLUMN ingestion_run.status IS NULL")
    op.execute("COMMENT ON COLUMN ingestion_run.range_to IS NULL")
    op.execute("ALTER TABLE ingestion_run DROP CONSTRAINT ingestion_run_status_check, DROP COLUMN entity")  # and its index
