"""Refunds made on a later day than their order was paid get their own table, order_refund.

Revision ID: 0004_order_refund
Revises: 0003_item_without_category
Create Date: 2026-12-07
"""
from pathlib import Path

from alembic import op

revision = "0004_order_refund"
down_revision = "0003_item_without_category"
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0004_order_refund.sql"


def upgrade() -> None:
    # Same approach as 0001 to 0003: send the reviewed SQL file to the driver as-is.
    cursor = op.get_bind().connection.dbapi_connection.cursor()
    cursor.execute(SQL_FILE.read_text())


def downgrade() -> None:
    op.execute("DROP TABLE order_refund")
