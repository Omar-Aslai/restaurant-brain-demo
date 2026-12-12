"""Initial schema: all 61 tables of the Restaurant Brain, plus triggers, the consent view and row-level security.

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-22
"""
from pathlib import Path

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None

SQL_FILE = Path(__file__).resolve().parent.parent / "sql" / "0001_initial.sql"


def upgrade() -> None:
    # Run the tested DDL file as-is. It is sent straight to the database driver (no parameter
    # substitution), so the PL/pgSQL functions and their % signs reach Postgres unchanged.
    sql = SQL_FILE.read_text()
    cursor = op.get_bind().connection.dbapi_connection.cursor()
    cursor.execute(sql)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS contact_with_consent")
    op.execute("DROP TABLE IF EXISTS qa_log, lead_score, failed_call_review, campaign_recipient, campaign, weekly_digest_insight, weekly_digest, agg_observation, intel_insight, intel_review_theme, intel_question_rank, intel_item_demand, intel_demand_hourly, customer_persona, contact_summary, action_item, consent_event, event_question, event_item, order_item_modifier, order_item, payment, sales_order, event, owner_document, reservation, review, message, recording, interaction, contact, config_change, shift, staff_member, tax_rate, loyalty_rule, promotion, menu_schedule_category, menu_schedule, item_modifier_group, modifier, modifier_group, menu_item_version, menu_item, menu_category, dining_table, fee_rule, restaurant_fact, owner_note, closure, opening_hours, raw_import, ingestion_run, data_source, sms_registration, agent_setting, agent, app_user, data_sharing_agreement, restaurant, organization CASCADE")
    op.execute("DROP FUNCTION IF EXISTS set_updated_at() CASCADE")
    op.execute("DROP FUNCTION IF EXISTS forbid_change() CASCADE")
