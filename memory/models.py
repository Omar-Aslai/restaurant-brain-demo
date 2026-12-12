"""Restaurant Brain: SQLAlchemy models for all 63 tables.

The first version was generated from the master spec (the same source as the Lucid ER diagrams), so
table, column and constraint names match the database exactly; `alembic check` proves it.

How to change the database from now on:
  1. Edit the model here (e.g. add a column).
  2. alembic revision --autogenerate -m "add is_vegetarian to menu_item"
  3. Read the new file in migrations/versions/, then: alembic upgrade head
  4. Update the Lucid diagrams so they keep matching.

Not expressed here (they live in the SQL files in migrations/sql/): the updated_at and append-only
triggers, the contact_with_consent view and row-level security.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, MetaData, Numeric,
                        SmallInteger, Text, Time, UniqueConstraint)
from sqlalchemy import text as sql_text  # renamed: some tables have a column called "text"
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    metadata = MetaData()


# ============================================================================
# Base: restaurant, access and loading
# ============================================================================


class Organization(Base):
    """The owner or company; one owner can have 1 to 3 restaurants (source: the POS: Organization > Company)"""

    __tablename__ = "organization"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    name: Mapped[str] = mapped_column(Text, nullable=False)
    pos_company_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Restaurant(Base):
    """One location. Every other table carries its restaurant_id so restaurants never mix (source: the POS: Company page; owner setup)"""

    __tablename__ = "restaurant"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'paused')", name="restaurant_status_check"),
        Index("restaurant_organization_id_idx", "organization_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("organization.id", ondelete="CASCADE", name="restaurant_organization_id_fkey"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    state: Mapped[str | None] = mapped_column(Text, nullable=True)
    timezone: Mapped[str] = mapped_column(Text, nullable=False)
    cuisine: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    pos_location_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class DataSharingAgreement(Base):
    """The owner agreed to let us copy and use their data (restaurant-to-us consent) (source: Ours (signed with each pilot restaurant))"""

    __tablename__ = "data_sharing_agreement"
    __table_args__ = (
        Index("data_sharing_agreement_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="data_sharing_agreement_restaurant_id_fkey"), nullable=False)
    signed_by: Mapped[str] = mapped_column(Text, nullable=False)
    scope: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[str | None] = mapped_column(Text, nullable=True)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_aggregate_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    is_pos_leads_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class AppUser(Base):
    """A person who logs into the Brain (not a POS login) (source: Ours)"""

    __tablename__ = "app_user"
    __table_args__ = (
        CheckConstraint("role IN ('owner', 'staff_limited', 'platform_internal')", name="app_user_role_check"),
        Index("app_user_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="app_user_restaurant_id_fkey"), nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Agent(Base):
    """An AI hire working for the restaurant, such as the phone agent (source: Ours)"""

    __tablename__ = "agent"
    __table_args__ = (
        Index("agent_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="agent_restaurant_id_fkey"), nullable=False)
    agent_type: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    model_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class AgentSetting(Base):
    """Owner controls for one agent (source: Ours (owner sets))"""

    __tablename__ = "agent_setting"
    __table_args__ = (
        UniqueConstraint("agent_id", name="agent_setting_agent_id_key"),
        Index("agent_setting_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="agent_setting_restaurant_id_fkey"), nullable=False)
    agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("agent.id", ondelete="CASCADE", name="agent_setting_agent_id_fkey"), nullable=False)
    forward_after_rings: Mapped[int | None] = mapped_column(Integer, nullable=True)
    active_hours: Mapped[str | None] = mapped_column(Text, nullable=True)
    quiet_hours: Mapped[str | None] = mapped_column(Text, nullable=True)
    greeting: Mapped[str | None] = mapped_column(Text, nullable=True)
    recording_disclosure_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class SmsRegistration(Base):
    """Texting is switched on only after approval (A2P 10DLC) (source: Ours)"""

    __tablename__ = "sms_registration"
    __table_args__ = (
        Index("sms_registration_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="sms_registration_restaurant_id_fkey"), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class DataSource(Base):
    """Where data comes from (source: Ours)"""

    __tablename__ = "data_source"
    __table_args__ = (
        CheckConstraint("type IN ('pos_export', 'pos_api', 'google', 'yelp', 'phone')", name="data_source_type_check"),
        Index("data_source_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="data_source_restaurant_id_fkey"), nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class IngestionRun(Base):
    """One data pull: a one-time backfill, then every 15 minutes, plus a nightly re-pull (source: Ours (the loader))"""

    __tablename__ = "ingestion_run"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'success', 'failed')", name="ingestion_run_status_check"),
        Index("ingestion_run_restaurant_id_idx", "restaurant_id"),
        Index("ingestion_run_data_source_id_idx", "data_source_id"),
        Index("ingestion_run_restaurant_id_entity_idx", "restaurant_id", "entity"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="ingestion_run_restaurant_id_fkey"), nullable=False)
    data_source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("data_source.id", ondelete="CASCADE", name="ingestion_run_data_source_id_fkey"), nullable=False)
    entity: Mapped[str] = mapped_column(Text, nullable=False, comment="What this run loaded, e.g. orders, menu, staff, shifts, reviews, settings")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    range_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    range_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, comment="End of the loaded period, exclusive: the run covers range_from <= t < range_to")
    status: Mapped[str] = mapped_column(Text, nullable=False, comment="running while loading; success only if the whole range loaded; otherwise failed")
    rows_read: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rows_inserted: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rows_updated: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rows_failed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class RawImport(Base):
    """The untouched record from each pull, kept for checking and reloading (source: Loader)"""

    __tablename__ = "raw_import"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "ingestion_run_id", "entity", "pos_id", name="raw_import_restaurant_id_ingestion_run_id_entity_pos_id_key"),
        Index("raw_import_restaurant_id_idx", "restaurant_id"),
        Index("raw_import_ingestion_run_id_idx", "ingestion_run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="raw_import_restaurant_id_fkey"), nullable=False)
    ingestion_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ingestion_run.id", ondelete="CASCADE", name="raw_import_ingestion_run_id_fkey"), nullable=False)
    entity: Mapped[str] = mapped_column(Text, nullable=False)
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload: Mapped[dict[str, Any] | list[Any]] = mapped_column(JSONB, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))

# ============================================================================
# Layer 0: restaurant knowledge
# ============================================================================


class OpeningHours(Base):
    """Opening hours, one row per weekday and service (source: the POS: Online Setup > Online Schedule)"""

    __tablename__ = "opening_hours"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "service", "weekday", "open_time", name="opening_hours_restaurant_id_service_weekday_open_time_key"),
        CheckConstraint("service IN ('dine_in', 'pickup', 'delivery')", name="opening_hours_service_check"),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="opening_hours_check1"),
        CheckConstraint("close_time > open_time", name="opening_hours_check2"),
        Index("opening_hours_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="opening_hours_restaurant_id_fkey"), nullable=False)
    service: Mapped[str] = mapped_column(Text, nullable=False)
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    open_time: Mapped[time] = mapped_column(Time, nullable=False)
    close_time: Mapped[time] = mapped_column(Time, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Closure(Base):
    """Days the restaurant is closed (source: the POS: Closed Days; owner notes)"""

    __tablename__ = "closure"
    __table_args__ = (
        CheckConstraint("end_date >= start_date", name="closure_check1"),
        Index("closure_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="closure_restaurant_id_fkey"), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class OwnerNote(Base):
    """Something the owner told the Brain (source: Owner)"""

    __tablename__ = "owner_note"
    __table_args__ = (
        CheckConstraint("source IN ('voice', 'email', 'text', 'dashboard')", name="owner_note_source_check"),
        Index("owner_note_restaurant_id_idx", "restaurant_id"),
        Index("owner_note_app_user_id_idx", "app_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="owner_note_restaurant_id_fkey"), nullable=False)
    app_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL", name="owner_note_app_user_id_fkey"), nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class RestaurantFact(Base):
    """Free-text facts the agent can tell callers (parking, policies). Not hours: those are in opening_hours (source: the POS: Tip, Rewards, Dining Options; owner)"""

    __tablename__ = "restaurant_fact"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "key", name="restaurant_fact_restaurant_id_key_key"),
        Index("restaurant_fact_restaurant_id_idx", "restaurant_id"),
        Index("restaurant_fact_owner_note_id_idx", "owner_note_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="restaurant_fact_restaurant_id_fkey"), nullable=False)
    owner_note_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("owner_note.id", ondelete="SET NULL", name="restaurant_fact_owner_note_id_fkey"), nullable=True)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    is_caller_safe: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    source: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class FeeRule(Base):
    """Service, convenience and delivery fees (source: the POS: Settings > Charges, Delivery Settings)"""

    __tablename__ = "fee_rule"
    __table_args__ = (
        CheckConstraint("channel IN ('pos', 'kiosk', 'online_pickup', 'online_delivery', 'qr')", name="fee_rule_channel_check"),
        Index("fee_rule_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="fee_rule_restaurant_id_fkey"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    amount_type: Mapped[str] = mapped_column(Text, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    minimum_order: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    free_after: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class DiningTable(Base):
    """A table in the restaurant (source: the POS: Table Management)"""

    __tablename__ = "dining_table"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "pos_id", name="dining_table_restaurant_id_pos_id_key"),
        Index("dining_table_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="dining_table_restaurant_id_fkey"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    floor: Mapped[str | None] = mapped_column(Text, nullable=True)
    seats: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class MenuCategory(Base):
    """Menu section (source: the POS: Menus > Categories)"""

    __tablename__ = "menu_category"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "pos_id", name="menu_category_restaurant_id_pos_id_key"),
        Index("menu_category_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="menu_category_restaurant_id_fkey"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    sort_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class MenuItem(Base):
    """A dish or drink. current_price is updated by the loader together with menu_item_version (source: the POS: Menus > Items, Popular, UpSell)"""

    __tablename__ = "menu_item"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "pos_id", name="menu_item_restaurant_id_pos_id_key"),
        Index("menu_item_restaurant_id_idx", "restaurant_id"),
        Index("menu_item_menu_category_id_idx", "menu_category_id"),
        Index("menu_item_tax_rate_id_idx", "tax_rate_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="menu_item_restaurant_id_fkey"), nullable=False)
    menu_category_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("menu_category.id", ondelete="SET NULL", name="menu_item_menu_category_id_fkey"), nullable=True, comment="Main category; NULL when the item has no category in the POS")
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    base_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    pickup_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True, comment="Online pickup price; NULL means the same as current_price")
    delivery_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True, comment="Online delivery price; NULL means the same as current_price")
    qr_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True, comment="QR table-ordering price; NULL means the same as current_price")
    cost: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    tax_rate_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("tax_rate.id", ondelete="SET NULL", name="menu_item_tax_rate_id_fkey"), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    is_out_of_stock: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    available_on: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    is_alcohol: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    is_popular: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    is_upsell: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class MenuItemVersion(Base):
    """Every name and price a dish has had (append-only) (source: Built by the loader)"""

    __tablename__ = "menu_item_version"
    __table_args__ = (
        CheckConstraint("effective_to IS NULL OR effective_to > effective_from", name="menu_item_version_check1"),
        Index("menu_item_version_restaurant_id_idx", "restaurant_id"),
        Index("menu_item_version_menu_item_id_idx", "menu_item_id"),
        Index("menu_item_version_one_open", "menu_item_id", unique=True, postgresql_where=sql_text("effective_to IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="menu_item_version_restaurant_id_fkey"), nullable=False)
    menu_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("menu_item.id", ondelete="CASCADE", name="menu_item_version_menu_item_id_fkey"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    effective_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class ModifierGroup(Base):
    """A choice group such as Size or Meat Choice (source: the POS: Menus > Modifier Groups)"""

    __tablename__ = "modifier_group"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "pos_id", name="modifier_group_restaurant_id_pos_id_key"),
        Index("modifier_group_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="modifier_group_restaurant_id_fkey"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    max_choices: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Modifier(Base):
    """One choice inside a group (source: the POS: Menus > Modifiers)"""

    __tablename__ = "modifier"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "pos_id", name="modifier_restaurant_id_pos_id_key"),
        Index("modifier_restaurant_id_idx", "restaurant_id"),
        Index("modifier_modifier_group_id_idx", "modifier_group_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="modifier_restaurant_id_fkey"), nullable=False)
    modifier_group_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("modifier_group.id", ondelete="CASCADE", name="modifier_modifier_group_id_fkey"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    cost: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    sort_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_out_of_stock: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class ItemModifierGroup(Base):
    """Link table: which modifier groups apply to which dish (source: the POS: Items)"""

    __tablename__ = "item_modifier_group"
    __table_args__ = (
        UniqueConstraint("menu_item_id", "modifier_group_id", name="item_modifier_group_menu_item_id_modifier_group_id_key"),
        Index("item_modifier_group_restaurant_id_idx", "restaurant_id"),
        Index("item_modifier_group_menu_item_id_idx", "menu_item_id"),
        Index("item_modifier_group_modifier_group_id_idx", "modifier_group_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="item_modifier_group_restaurant_id_fkey"), nullable=False)
    menu_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("menu_item.id", ondelete="CASCADE", name="item_modifier_group_menu_item_id_fkey"), nullable=False)
    modifier_group_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("modifier_group.id", ondelete="CASCADE", name="item_modifier_group_modifier_group_id_fkey"), nullable=False)
    sort_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class MenuItemCategory(Base):
    """Link table: every category an item is in, the main one included; menu_item.menu_category_id is the main one (source: the POS: Menus > Items)"""

    __tablename__ = "menu_item_category"
    __table_args__ = (
        UniqueConstraint("menu_item_id", "menu_category_id", name="menu_item_category_menu_item_id_menu_category_id_key"),
        Index("menu_item_category_restaurant_id_idx", "restaurant_id"),
        Index("menu_item_category_menu_item_id_idx", "menu_item_id"),
        Index("menu_item_category_menu_category_id_idx", "menu_category_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="menu_item_category_restaurant_id_fkey"), nullable=False)
    menu_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("menu_item.id", ondelete="CASCADE", name="menu_item_category_menu_item_id_fkey"), nullable=False)
    menu_category_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("menu_category.id", ondelete="CASCADE", name="menu_item_category_menu_category_id_fkey"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class MenuSchedule(Base):
    """Time-based menu such as Happy Hour (source: the POS: Settings > Time Based Menu)"""

    __tablename__ = "menu_schedule"
    __table_args__ = (
        Index("menu_schedule_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="menu_schedule_restaurant_id_fkey"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)
    weekdays: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class MenuScheduleCategory(Base):
    """Link table: which categories a time-based menu shows (source: the POS: Settings > Time Based Menu)"""

    __tablename__ = "menu_schedule_category"
    __table_args__ = (
        UniqueConstraint("menu_schedule_id", "menu_category_id", name="menu_schedule_category_menu_schedule_id_menu_category_id_key"),
        Index("menu_schedule_category_restaurant_id_idx", "restaurant_id"),
        Index("menu_schedule_category_menu_schedule_id_idx", "menu_schedule_id"),
        Index("menu_schedule_category_menu_category_id_idx", "menu_category_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="menu_schedule_category_restaurant_id_fkey"), nullable=False)
    menu_schedule_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("menu_schedule.id", ondelete="CASCADE", name="menu_schedule_category_menu_schedule_id_fkey"), nullable=False)
    menu_category_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("menu_category.id", ondelete="CASCADE", name="menu_schedule_category_menu_category_id_fkey"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Promotion(Base):
    """Discounts and coupons (source: the POS: Settings > Discount, Coupons)"""

    __tablename__ = "promotion"
    __table_args__ = (
        CheckConstraint("kind IN ('discount', 'coupon')", name="promotion_kind_check"),
        Index("promotion_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="promotion_restaurant_id_fkey"), nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str | None] = mapped_column(Text, nullable=True)
    discount_type: Mapped[str] = mapped_column(Text, nullable=False)
    discount_value: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    applies_to: Mapped[str | None] = mapped_column(Text, nullable=True)
    min_order: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    usage_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    redeemed_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class LoyaltyRule(Base):
    """Rewards program rules (source: the POS: Rewards)"""

    __tablename__ = "loyalty_rule"
    __table_args__ = (
        Index("loyalty_rule_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="loyalty_rule_restaurant_id_fkey"), nullable=False)
    points_per_dollar: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    reward_name: Mapped[str] = mapped_column(Text, nullable=False)
    points_cost: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class TaxRate(Base):
    """Tax codes (source: the POS: Settings > Tax)"""

    __tablename__ = "tax_rate"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "code", name="tax_rate_restaurant_id_code_key"),
        Index("tax_rate_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="tax_rate_restaurant_id_fkey"), nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    rate: Mapped[Decimal] = mapped_column(Numeric(6, 4), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class StaffMember(Base):
    """A person who works at the restaurant. Owner-only. No pay data (source: the POS: Employee List, Roles)"""

    __tablename__ = "staff_member"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "pos_id", name="staff_member_restaurant_id_pos_id_key"),
        Index("staff_member_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="staff_member_restaurant_id_fkey"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    department: Mapped[str | None] = mapped_column(Text, nullable=True)
    position: Mapped[str | None] = mapped_column(Text, nullable=True)
    role: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Shift(Base):
    """When staff worked. Owner-only (source: the POS: Employee > Timesheet)"""

    __tablename__ = "shift"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "pos_id", name="shift_restaurant_id_pos_id_key"),
        Index("shift_restaurant_id_idx", "restaurant_id"),
        Index("shift_staff_member_id_idx", "staff_member_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="shift_restaurant_id_fkey"), nullable=False)
    staff_member_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("staff_member.id", ondelete="CASCADE", name="shift_staff_member_id_fkey"), nullable=False)
    clock_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    clock_out_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_break_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unpaid_break_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    regular_hours: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    overtime_hours: Mapped[Decimal | None] = mapped_column(Numeric(5, 2), nullable=True)
    tip: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class StaffSchedule(Base):
    """A planned shift. Owner-only. Worked time stays in shift (source: the POS: Employee > Schedule)"""

    __tablename__ = "staff_schedule"
    __table_args__ = (
        CheckConstraint("end_at > start_at", name="staff_schedule_check"),
        UniqueConstraint("restaurant_id", "pos_id", name="staff_schedule_restaurant_id_pos_id_key"),
        Index("staff_schedule_restaurant_id_idx", "restaurant_id"),
        Index("staff_schedule_staff_member_id_idx", "staff_member_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="staff_schedule_restaurant_id_fkey"), nullable=False)
    staff_member_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("staff_member.id", ondelete="CASCADE", name="staff_schedule_staff_member_id_fkey"), nullable=False)
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class ConfigChange(Base):
    """What was changed in POS and when (append-only). Owner-only (source: the POS: Organization > Activity Logs)"""

    __tablename__ = "config_change"
    __table_args__ = (
        Index("config_change_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="config_change_restaurant_id_fkey"), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    entity_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    entity_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))

# ============================================================================
# Layer 1: capture
# ============================================================================


class Contact(Base):
    """A customer or caller. Phone is stored only here. The owner can delete; the row stays as an empty shell (source: the POS: Marketing > Customer List; calls; orders)"""

    __tablename__ = "contact"
    __table_args__ = (
        CheckConstraint("source IN ('call', 'pos_customer', 'online_order', 'reservation')", name="contact_source_check"),
        Index("contact_restaurant_id_idx", "restaurant_id"),
        Index("contact_merged_into_contact_id_idx", "merged_into_contact_id"),
        Index("contact_phone_unique", "restaurant_id", "phone", unique=True, postgresql_where=sql_text("phone IS NOT NULL AND deleted_at IS NULL AND merged_into_contact_id IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="contact_restaurant_id_fkey"), nullable=False)
    merged_into_contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contact.id", ondelete="SET NULL", name="contact_merged_into_contact_id_fkey"), nullable=True)
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    phone: Mapped[str | None] = mapped_column(Text, nullable=True)
    email: Mapped[str | None] = mapped_column(Text, nullable=True)
    pos_customer_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    preferences: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONB, nullable=True)
    loyalty_points_available: Mapped[int | None] = mapped_column(Integer, nullable=True)
    loyalty_points_earned: Mapped[int | None] = mapped_column(Integer, nullable=True)
    loyalty_balance: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Interaction(Base):
    """One call, text, online visit or QR scan, stored as it arrived (source: Phone agent; online ordering)"""

    __tablename__ = "interaction"
    __table_args__ = (
        CheckConstraint("channel IN ('pos', 'kiosk', 'online', 'qr', 'call', 'sms')", name="interaction_channel_check"),
        CheckConstraint("direction IN ('inbound', 'outbound')", name="interaction_direction_check"),
        CheckConstraint("answered_by IN ('agent', 'staff', 'missed')", name="interaction_answered_by_check"),
        Index("interaction_restaurant_id_idx", "restaurant_id"),
        Index("interaction_contact_id_idx", "contact_id"),
        Index("interaction_agent_id_idx", "agent_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="interaction_restaurant_id_fkey"), nullable=False)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contact.id", ondelete="SET NULL", name="interaction_contact_id_fkey"), nullable=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("agent.id", ondelete="SET NULL", name="interaction_agent_id_fkey"), nullable=True)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ring_count: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    answered_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    raw_payload: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Recording(Base):
    """Audio and transcript of a call (source: Phone agent)"""

    __tablename__ = "recording"
    __table_args__ = (
        UniqueConstraint("interaction_id", name="recording_interaction_id_key"),
        Index("recording_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="recording_restaurant_id_fkey"), nullable=False)
    interaction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("interaction.id", ondelete="CASCADE", name="recording_interaction_id_fkey"), nullable=False)
    audio_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    keep_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Message(Base):
    """A text message. contact_id is filled only when there is no interaction (for example a campaign text) (source: Phone agent)"""

    __tablename__ = "message"
    __table_args__ = (
        CheckConstraint("direction IN ('inbound', 'outbound')", name="message_direction_check"),
        CheckConstraint("purpose IN ('transactional', 'marketing')", name="message_purpose_check"),
        Index("message_restaurant_id_idx", "restaurant_id"),
        Index("message_interaction_id_idx", "interaction_id"),
        Index("message_contact_id_idx", "contact_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="message_restaurant_id_fkey"), nullable=False)
    interaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("interaction.id", ondelete="SET NULL", name="message_interaction_id_fkey"), nullable=True)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contact.id", ondelete="SET NULL", name="message_contact_id_fkey"), nullable=True)
    direction: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Review(Base):
    """A public review (source: the POS: Marketing > Reviews; Google; Yelp)"""

    __tablename__ = "review"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "source", "source_review_id", name="review_restaurant_id_source_source_review_id_key"),
        CheckConstraint("source IN ('google', 'yelp', 'pos')", name="review_source_check"),
        CheckConstraint("rating IS NULL OR rating BETWEEN 0 AND 5", name="review_check1"),
        Index("review_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="review_restaurant_id_fkey"), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_review_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewer_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    rating: Mapped[Decimal | None] = mapped_column(Numeric(2, 1), nullable=True)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reply_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Reservation(Base):
    """A table booking, including requests turned away when full. contact_id only when there is no interaction (source: Ours (phone agent); POS Waitlist)"""

    __tablename__ = "reservation"
    __table_args__ = (
        CheckConstraint("status IN ('confirmed', 'declined_full', 'waitlisted', 'cancelled', 'no_show', 'completed')", name="reservation_status_check"),
        CheckConstraint("party_size > 0", name="reservation_check1"),
        CheckConstraint("status <> 'declined_full' OR booked_for IS NULL", name="reservation_check2"),
        Index("reservation_restaurant_id_idx", "restaurant_id"),
        Index("reservation_interaction_id_idx", "interaction_id"),
        Index("reservation_contact_id_idx", "contact_id"),
        Index("reservation_dining_table_id_idx", "dining_table_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="reservation_restaurant_id_fkey"), nullable=False)
    interaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("interaction.id", ondelete="SET NULL", name="reservation_interaction_id_fkey"), nullable=True)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contact.id", ondelete="SET NULL", name="reservation_contact_id_fkey"), nullable=True)
    dining_table_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("dining_table.id", ondelete="SET NULL", name="reservation_dining_table_id_fkey"), nullable=True)
    party_size: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    requested_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    booked_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_minutes: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    is_alternative_offered: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    is_alternative_accepted: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class OwnerDocument(Base):
    """A file the owner sent (invoice, price sheet). Later version (source: Owner)"""

    __tablename__ = "owner_document"
    __table_args__ = (
        Index("owner_document_restaurant_id_idx", "restaurant_id"),
        Index("owner_document_owner_note_id_idx", "owner_note_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="owner_document_restaurant_id_fkey"), nullable=False)
    owner_note_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("owner_note.id", ondelete="CASCADE", name="owner_document_owner_note_id_fkey"), nullable=False)
    file_ref: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str | None] = mapped_column(Text, nullable=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))

# ============================================================================
# Layer 2: structured events
# ============================================================================


class Event(Base):
    """One thing that happened, with its type and outcome. contact_id only when there is no interaction (for example a POS order) (source: Loader (orders) and the AI pass (calls))"""

    __tablename__ = "event"
    __table_args__ = (
        CheckConstraint("channel IN ('pos', 'kiosk', 'online', 'qr', 'call', 'sms')", name="event_channel_check"),
        CheckConstraint("type IN ('order', 'hours', 'reservation', 'catering', 'complaint', 'other')", name="event_type_check"),
        Index("event_restaurant_id_idx", "restaurant_id"),
        Index("event_interaction_id_idx", "interaction_id"),
        Index("event_contact_id_idx", "contact_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="event_restaurant_id_fkey"), nullable=False)
    interaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("interaction.id", ondelete="SET NULL", name="event_interaction_id_fkey"), nullable=True)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contact.id", ondelete="SET NULL", name="event_contact_id_fkey"), nullable=True)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    outcome: Mapped[str | None] = mapped_column(Text, nullable=True)
    sentiment: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(3, 2), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class SalesOrder(Base):
    """Money detail for an order event. POS totals are the official numbers (source: the POS: Reports > Order History)"""

    __tablename__ = "sales_order"
    __table_args__ = (
        UniqueConstraint("event_id", name="sales_order_event_id_key"),
        UniqueConstraint("restaurant_id", "pos_id", name="sales_order_restaurant_id_pos_id_key"),
        Index("sales_order_restaurant_id_idx", "restaurant_id"),
        Index("sales_order_dining_table_id_idx", "dining_table_id"),
        Index("sales_order_promotion_id_idx", "promotion_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="sales_order_restaurant_id_fkey"), nullable=False)
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("event.id", ondelete="CASCADE", name="sales_order_event_id_fkey"), nullable=False)
    dining_table_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("dining_table.id", ondelete="SET NULL", name="sales_order_dining_table_id_fkey"), nullable=True)
    promotion_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("promotion.id", ondelete="SET NULL", name="sales_order_promotion_id_fkey"), nullable=True)
    order_number: Mapped[str | None] = mapped_column(Text, nullable=True)
    dining_option: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    ordered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    gross: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    discount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    tax: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    tip: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    service_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    convenience_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    delivery_fee: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    net: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, comment="POS Net Sales for this order: gross - discount - food part of refunds; excludes tax, tip and fees")
    amount_paid: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    amount_refunded: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Payment(Base):
    """How an order was paid (no card numbers) (source: the POS: Order History, Elavon)"""

    __tablename__ = "payment"
    __table_args__ = (
        CheckConstraint("method IN ('cash', 'card', 'gift_card', 'other')", name="payment_method_check"),
        UniqueConstraint("restaurant_id", "pos_id", name="payment_restaurant_id_pos_id_key"),
        Index("payment_restaurant_id_idx", "restaurant_id"),
        Index("payment_sales_order_id_idx", "sales_order_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="payment_restaurant_id_fkey"), nullable=False)
    sales_order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("sales_order.id", ondelete="CASCADE", name="payment_sales_order_id_fkey"), nullable=False)
    method: Mapped[str] = mapped_column(Text, nullable=False)
    card_network: Mapped[str | None] = mapped_column(Text, nullable=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    tip: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class OrderRefund(Base):
    """A refund made on a later day than its order was paid; counted on its own day, as POS does (source: the POS: Order History)"""

    __tablename__ = "order_refund"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "pos_id", name="order_refund_restaurant_id_pos_id_key"),
        Index("order_refund_restaurant_id_refunded_at_idx", "restaurant_id", "refunded_at"),
        Index("order_refund_sales_order_id_idx", "sales_order_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="order_refund_restaurant_id_fkey"), nullable=False)
    sales_order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("sales_order.id", ondelete="CASCADE", name="order_refund_sales_order_id_fkey"), nullable=False)
    refunded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    food: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    discount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default=sql_text("0"))
    tax: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default=sql_text("0"))
    tip: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default=sql_text("0"))
    service_fee: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default=sql_text("0"))
    convenience_fee: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False, server_default=sql_text("0"))
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class OrderItem(Base):
    """One line on an order. Name and price are frozen at the time of sale (source: the POS: Order History)"""

    __tablename__ = "order_item"
    __table_args__ = (
        CheckConstraint("quantity > 0", name="order_item_check1"),
        Index("order_item_restaurant_id_idx", "restaurant_id"),
        Index("order_item_sales_order_id_idx", "sales_order_id"),
        Index("order_item_menu_item_id_idx", "menu_item_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="order_item_restaurant_id_fkey"), nullable=False)
    sales_order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("sales_order.id", ondelete="CASCADE", name="order_item_sales_order_id_fkey"), nullable=False)
    menu_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("menu_item.id", ondelete="SET NULL", name="order_item_menu_item_id_fkey"), nullable=True)
    item_name_at_sale: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    line_total: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class OrderItemModifier(Base):
    """A choice made on an order line (source: the POS: Order History)"""

    __tablename__ = "order_item_modifier"
    __table_args__ = (
        Index("order_item_modifier_restaurant_id_idx", "restaurant_id"),
        Index("order_item_modifier_order_item_id_idx", "order_item_id"),
        Index("order_item_modifier_modifier_id_idx", "modifier_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="order_item_modifier_restaurant_id_fkey"), nullable=False)
    order_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("order_item.id", ondelete="CASCADE", name="order_item_modifier_order_item_id_fkey"), nullable=False)
    modifier_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("modifier.id", ondelete="SET NULL", name="order_item_modifier_modifier_id_fkey"), nullable=True)
    name_at_sale: Mapped[str] = mapped_column(Text, nullable=False)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class EventItem(Base):
    """A dish mentioned in a call (source: The AI pass)"""

    __tablename__ = "event_item"
    __table_args__ = (
        Index("event_item_restaurant_id_idx", "restaurant_id"),
        Index("event_item_event_id_idx", "event_id"),
        Index("event_item_menu_item_id_idx", "menu_item_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="event_item_restaurant_id_fkey"), nullable=False)
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("event.id", ondelete="CASCADE", name="event_item_event_id_fkey"), nullable=False)
    menu_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("menu_item.id", ondelete="SET NULL", name="event_item_menu_item_id_fkey"), nullable=True)
    text_as_said: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class EventQuestion(Base):
    """A question a caller asked, and the fact used to answer it (source: The AI pass)"""

    __tablename__ = "event_question"
    __table_args__ = (
        Index("event_question_restaurant_id_idx", "restaurant_id"),
        Index("event_question_event_id_idx", "event_id"),
        Index("event_question_restaurant_fact_id_idx", "restaurant_fact_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="event_question_restaurant_id_fkey"), nullable=False)
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("event.id", ondelete="CASCADE", name="event_question_event_id_fkey"), nullable=False)
    restaurant_fact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant_fact.id", ondelete="SET NULL", name="event_question_restaurant_fact_id_fkey"), nullable=True)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    topic: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_answered: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class ConsentEvent(Base):
    """A customer said yes, no or STOP (append-only). The only place consent is stored (source: Phone agent; POS customer list (with records))"""

    __tablename__ = "consent_event"
    __table_args__ = (
        CheckConstraint("kind IN ('recording', 'transactional_sms', 'marketing_sms', 'marketing_email')", name="consent_event_kind_check"),
        CheckConstraint("action IN ('granted', 'declined', 'revoked')", name="consent_event_action_check"),
        Index("consent_event_restaurant_id_idx", "restaurant_id"),
        Index("consent_event_contact_id_idx", "contact_id"),
        Index("consent_event_interaction_id_idx", "interaction_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="consent_event_restaurant_id_fkey"), nullable=False)
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("contact.id", ondelete="CASCADE", name="consent_event_contact_id_fkey"), nullable=False)
    interaction_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("interaction.id", ondelete="SET NULL", name="consent_event_interaction_id_fkey"), nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str | None] = mapped_column(Text, nullable=True)
    script_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class ActionItem(Base):
    """A callback, catering lead or complaint the owner must handle (source: The AI pass)"""

    __tablename__ = "action_item"
    __table_args__ = (
        CheckConstraint("kind IN ('callback', 'catering_lead', 'complaint')", name="action_item_kind_check"),
        Index("action_item_restaurant_id_idx", "restaurant_id"),
        Index("action_item_event_id_idx", "event_id"),
        Index("action_item_app_user_id_idx", "app_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="action_item_restaurant_id_fkey"), nullable=False)
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("event.id", ondelete="CASCADE", name="action_item_event_id_fkey"), nullable=False)
    app_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("app_user.id", ondelete="SET NULL", name="action_item_app_user_id_fkey"), nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    party_size: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    requested_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    estimated_value: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))

# ============================================================================
# Layer 3: compiled
# ============================================================================


class ContactSummary(Base):
    """Counts per customer, rebuilt on a schedule (not stored on contact) (source: Built from interaction and sales_order)"""

    __tablename__ = "contact_summary"
    __table_args__ = (
        UniqueConstraint("contact_id", name="contact_summary_contact_id_key"),
        Index("contact_summary_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="contact_summary_restaurant_id_fkey"), nullable=False)
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("contact.id", ondelete="CASCADE", name="contact_summary_contact_id_fkey"), nullable=False)
    call_count: Mapped[int] = mapped_column(Integer, nullable=False)
    order_count: Mapped[int] = mapped_column(Integer, nullable=False)
    first_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_call_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_order_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    channels_used: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class CustomerPersona(Base):
    """A typical customer group, for example weekend lunch families (source: Built from orders)"""

    __tablename__ = "customer_persona"
    __table_args__ = (
        Index("customer_persona_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="customer_persona_restaurant_id_fkey"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    rule: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONB, nullable=True)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class IntelDemandHourly(Base):
    """Busy times by date and hour (source: Built from orders and calls)"""

    __tablename__ = "intel_demand_hourly"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "date", "hour", name="intel_demand_hourly_restaurant_id_date_hour_key"),
        CheckConstraint("hour BETWEEN 0 AND 23", name="intel_demand_hourly_check1"),
        Index("intel_demand_hourly_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="intel_demand_hourly_restaurant_id_fkey"), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    hour: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    order_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    net_sales: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    call_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    missed_call_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class IntelItemDemand(Base):
    """What sells, per dish per day (source: Built from orders)"""

    __tablename__ = "intel_item_demand"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "menu_item_id", "date", name="intel_item_demand_restaurant_id_menu_item_id_date_key"),
        Index("intel_item_demand_restaurant_id_idx", "restaurant_id"),
        Index("intel_item_demand_menu_item_id_idx", "menu_item_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="intel_item_demand_restaurant_id_fkey"), nullable=False)
    menu_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("menu_item.id", ondelete="CASCADE", name="intel_item_demand_menu_item_id_fkey"), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    revenue: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class IntelQuestionRank(Base):
    """What callers keep asking (source: Built from event_question)"""

    __tablename__ = "intel_question_rank"
    __table_args__ = (
        Index("intel_question_rank_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="intel_question_rank_restaurant_id_fkey"), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    ask_count: Mapped[int] = mapped_column(Integer, nullable=False)
    unanswered_count: Mapped[int] = mapped_column(Integer, nullable=False)
    suggested_fix: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class IntelReviewTheme(Base):
    """What reviews praise or complain about (source: Built from reviews and complaints)"""

    __tablename__ = "intel_review_theme"
    __table_args__ = (
        Index("intel_review_theme_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="intel_review_theme_restaurant_id_fkey"), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    theme: Mapped[str] = mapped_column(Text, nullable=False)
    polarity: Mapped[str] = mapped_column(Text, nullable=False)
    review_count: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_review_ids: Mapped[list[uuid.UUID] | None] = mapped_column(ARRAY(UUID(as_uuid=True)), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class IntelInsight(Base):
    """A written finding for the owner (source: Built by the AI)"""

    __tablename__ = "intel_insight"
    __table_args__ = (
        Index("intel_insight_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="intel_insight_restaurant_id_fkey"), nullable=False)
    period_start: Mapped[date | None] = mapped_column(Date, nullable=True)
    period_end: Mapped[date | None] = mapped_column(Date, nullable=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[dict[str, Any] | list[Any] | None] = mapped_column(JSONB, nullable=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    model_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class AggObservation(Base):
    """Anonymised numbers shared across restaurants. No contact data and no restaurant_id (source: Built from many restaurants (only if allowed))"""

    __tablename__ = "agg_observation"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    metric: Mapped[str] = mapped_column(Text, nullable=False)
    cuisine: Mapped[str | None] = mapped_column(Text, nullable=True)
    metro: Mapped[str | None] = mapped_column(Text, nullable=True)
    daypart: Mapped[str | None] = mapped_column(Text, nullable=True)
    value: Mapped[Decimal] = mapped_column(Numeric, nullable=False)
    restaurant_count: Mapped[int] = mapped_column(Integer, nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))

# ============================================================================
# Layer 4: use
# ============================================================================


class WeeklyDigest(Base):
    """The weekly summary sent to the owner (source: Built from Layer 3)"""

    __tablename__ = "weekly_digest"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "week_start", name="weekly_digest_restaurant_id_week_start_key"),
        CheckConstraint("channel IN ('email', 'sms', 'whatsapp')", name="weekly_digest_channel_check"),
        Index("weekly_digest_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="weekly_digest_restaurant_id_fkey"), nullable=False)
    week_start: Mapped[date] = mapped_column(Date, nullable=False)
    week_end: Mapped[date] = mapped_column(Date, nullable=False)
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class WeeklyDigestInsight(Base):
    """Link table: which insights a weekly digest shows (source: Built with the digest)"""

    __tablename__ = "weekly_digest_insight"
    __table_args__ = (
        UniqueConstraint("weekly_digest_id", "intel_insight_id", name="weekly_digest_insight_weekly_digest_id_intel_insight_id_key"),
        Index("weekly_digest_insight_restaurant_id_idx", "restaurant_id"),
        Index("weekly_digest_insight_weekly_digest_id_idx", "weekly_digest_id"),
        Index("weekly_digest_insight_intel_insight_id_idx", "intel_insight_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="weekly_digest_insight_restaurant_id_fkey"), nullable=False)
    weekly_digest_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("weekly_digest.id", ondelete="CASCADE", name="weekly_digest_insight_weekly_digest_id_fkey"), nullable=False)
    intel_insight_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("intel_insight.id", ondelete="CASCADE", name="weekly_digest_insight_intel_insight_id_fkey"), nullable=False)
    sort_order: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class Campaign(Base):
    """Marketing campaign history (sending comes in v1.5) (source: the POS: Marketing > Automated Campaigns)"""

    __tablename__ = "campaign"
    __table_args__ = (
        UniqueConstraint("restaurant_id", "pos_id", name="campaign_restaurant_id_pos_id_key"),
        Index("campaign_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="campaign_restaurant_id_fkey"), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    segment: Mapped[str | None] = mapped_column(Text, nullable=True)
    audience_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    email_sent_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sms_sent_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    pos_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class CampaignRecipient(Base):
    """Link table: who a campaign went to (source: Ours (v1.5))"""

    __tablename__ = "campaign_recipient"
    __table_args__ = (
        UniqueConstraint("campaign_id", "contact_id", "channel", name="campaign_recipient_campaign_id_contact_id_channel_key"),
        Index("campaign_recipient_restaurant_id_idx", "restaurant_id"),
        Index("campaign_recipient_campaign_id_idx", "campaign_id"),
        Index("campaign_recipient_contact_id_idx", "contact_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="campaign_recipient_restaurant_id_fkey"), nullable=False)
    campaign_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("campaign.id", ondelete="CASCADE", name="campaign_recipient_campaign_id_fkey"), nullable=False)
    contact_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("contact.id", ondelete="CASCADE", name="campaign_recipient_contact_id_fkey"), nullable=False)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class FailedCallReview(Base):
    """Calls that went wrong, reviewed weekly (source: The AI pass)"""

    __tablename__ = "failed_call_review"
    __table_args__ = (
        Index("failed_call_review_restaurant_id_idx", "restaurant_id"),
        Index("failed_call_review_event_id_idx", "event_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="failed_call_review_restaurant_id_fkey"), nullable=False)
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("event.id", ondelete="CASCADE", name="failed_call_review_event_id_fkey"), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    fix_applied: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class LeadScore(Base):
    """POS lead score (meaning to be confirmed; only with consent) (source: Built from Layer 3)"""

    __tablename__ = "lead_score"
    __table_args__ = (
        Index("lead_score_restaurant_id_idx", "restaurant_id"),
        Index("lead_score_contact_id_idx", "contact_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="lead_score_restaurant_id_fkey"), nullable=False)
    contact_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("contact.id", ondelete="SET NULL", name="lead_score_contact_id_fkey"), nullable=True)
    score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    reasons: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_consented: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=sql_text("false"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))


class QaLog(Base):
    """Every question asked of the Brain, for the 10-question test (source: Question-answering layer)"""

    __tablename__ = "qa_log"
    __table_args__ = (
        CheckConstraint("channel IN ('dashboard', 'whatsapp', 'sms')", name="qa_log_channel_check"),
        Index("qa_log_restaurant_id_idx", "restaurant_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, server_default=sql_text("gen_random_uuid()"))
    restaurant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("restaurant.id", ondelete="CASCADE", name="qa_log_restaurant_id_fkey"), nullable=False)
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    asked_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    channel: Mapped[str] = mapped_column(Text, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    functions_called: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True)
    is_correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=sql_text("now()"))
