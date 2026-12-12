"""A menu item may have no category: menu_item.menu_category_id becomes nullable, ON DELETE SET NULL.

Revision ID: 0003_item_without_category
Revises: 0002_schema_gaps
Create Date: 2026-12-06
"""
from pathlib import Path

from alembic import op

revision = "0003_item_without_category"
down_revision = "0002_schema_gaps"
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0003_item_without_category.sql"


def upgrade() -> None:
    # Same approach as 0001 and 0002: send the reviewed SQL file to the driver as-is.
    cursor = op.get_bind().connection.dbapi_connection.cursor()
    cursor.execute(SQL_FILE.read_text())


def downgrade() -> None:
    # Fails if any item has no category; assign one first.
    op.execute("COMMENT ON COLUMN menu_item.menu_category_id IS NULL")
    op.execute(
        "ALTER TABLE menu_item DROP CONSTRAINT menu_item_menu_category_id_fkey, "
        "ADD CONSTRAINT menu_item_menu_category_id_fkey FOREIGN KEY (menu_category_id) "
        "REFERENCES menu_category(id) ON DELETE CASCADE"
    )
    op.execute("ALTER TABLE menu_item ALTER COLUMN menu_category_id SET NOT NULL")
