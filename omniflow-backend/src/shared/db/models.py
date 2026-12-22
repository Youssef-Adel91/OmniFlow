"""
shared/db/models.py — OmniFlow AI Core ORM Models

SQLAlchemy 2.0 style (Mapped + mapped_column) for all 9 core entities.
Every table except `Tenant` carries a tenant_id FK for PostgreSQL RLS.

Table inventory:
  1. Tenant             — SaaS subscriber (real estate agency)
  2. TenantUser         — B2B dashboard agent / admin
  3. Customer           — End customer (B2C, unified across channels)
  4. PropertyListing    — REGA-verified property ad
  5. Conversation       — Omni-channel thread (AI or human-active)
  6. Message            — Individual message inside a Conversation
  7. CustomerReport     — Paid PDF report (Deed-Check-29, etc.)
  8. SupportTicket      — Tenant support request
  9. BroadcastCampaign  — VIP/marketing campaign
 10. VipSubscriber      — Customer VIP subscription record (SRS §5 VIP)
 11. BroadcastDelivery  — Per-recipient delivery status for a campaign
 12. CompanyProfile     — Tenant's structured business knowledge (SRS §4.2)
 13. KnowledgeDocument  — Uploaded file + RAG ingestion state (SRS §4.2)

References: SRS §6 — Data Models
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    FetchedValue,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import DateTime
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.shared.core.enums import (
    AppointmentStatus,
    BroadcastCampaignStatus,
    Channel,
    KnowledgeDocumentStatus,
    NoteSeverity,
    ConversationStatus,
    CustomerVCardState,
    ListingStatus,
    MessageType,
    PropertyType,
    ReportType,
    SubscriptionStatus,
    SupportTicketStatus,
    TenantTier,
    TenantUserRole,
    OnboardingStatus,
)
from src.shared.db.base import Base, TimestampMixin, TenantScopedMixin


# ══════════════════════════════════════════════════════════════════════════════
# 1. Tenant
# ══════════════════════════════════════════════════════════════════════════════
class Tenant(Base, TimestampMixin):
    """
    Top-level SaaS subscriber — one per real estate agency.

    Does NOT inherit TenantScopedMixin (it IS the tenant).
    All other tables FK back to this table's PK.

    fal_license_number:
        Unique FAL license number issued by the Saudi Real Estate General
        Authority.  Verified on signup via the REGA Broker Verification API.
    """
    __tablename__ = "tenants"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        comment="Primary key — RLS partition key referenced by all other tables",
    )
    business_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Legal business name of the agency",
    )
    fal_license_number: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        unique=True,
        index=True,
        comment="FAL license number — verified via REGA Broker Verification API",
    )
    onboarding_state: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"), comment="Checklist state: bot_tested_at, dismissed_at")
    bot_activated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="When the office switched its bot on (go-live readiness page); NULL = not live yet")
    legal_accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    legal_accepted_version: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    legal_accepted_by: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    facebook_user_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, comment="Facebook user who connected the Page (for Meta data-deletion requests)")
    vat_number: Mapped[Optional[str]] = mapped_column(String(15), comment="Buyer VAT number for B2B e-invoices; empty = simplified (B2C) invoice")
    cr_number: Mapped[Optional[str]] = mapped_column(String(20))
    billing_address: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="street / building / district / city / postal_zone")
    subscription_tier: Mapped[TenantTier] = mapped_column(
        String(30),
        nullable=False,
        default=TenantTier.ECONOMIC,
        comment="Subscription plan: economic | professional | enterprise",
    )
    status: Mapped[SubscriptionStatus] = mapped_column(
        String(30),
        nullable=False,
        default=SubscriptionStatus.TRIAL,
        comment="Billing / access status",
    )
    onboarding_status: Mapped[OnboardingStatus] = mapped_column(
        String(30),
        nullable=False,
        default=OnboardingStatus.PENDING_SELECTION,
        comment="Tenant onboarding flow status",
    )
    meta_access_token: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Meta WhatsApp/Omnichannel API Access Token",
    )
    whatsapp_phone_number_id: Mapped[Optional[str]] = mapped_column(
        String(30),
        nullable=True,
        comment="Meta WhatsApp Business Phone Number ID",
    )
    whatsapp_waba_id: Mapped[Optional[str]] = mapped_column(
        String(30),
        nullable=True,
        comment="Meta WhatsApp Business Account ID",
    )
    instagram_page_id: Mapped[Optional[str]] = mapped_column(
        String(30),
        nullable=True,
        comment="Meta Page ID connected for Instagram DM / Messenger delivery",
    )
    instagram_page_access_token: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Per-tenant Meta Page access token for Instagram DM / Messenger sends",
    )
    instagram_account_id: Mapped[Optional[str]] = mapped_column(
        String(30),
        nullable=True,
        comment="Instagram professional account ID linked to instagram_page_id. "
        "Meta sends Instagram webhooks with object='instagram' and entry.id = this "
        "ID (not the Page ID), so tenant routing must be able to match on it.",
    )
    facebook_page_name: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True,
        comment="Name of the connected Facebook Page, saved at connect time so the channel card can show it without a Graph call",
    )
    instagram_username: Mapped[Optional[str]] = mapped_column(
        String(100), nullable=True,
        comment="@username of the linked Instagram professional account, saved at connect time",
    )
    whatsapp_display_phone_number: Mapped[Optional[str]] = mapped_column(
        String(30),
        nullable=True,
        comment="Tenant's own dialable WhatsApp number (E.164) — shown to "
        "customers via the VCard gate. Distinct from the opaque Meta "
        "whatsapp_phone_number_id, which cannot be dialed or saved as a contact.",
    )
    max_ai_conversations: Mapped[int] = mapped_column(
        default=500,
        nullable=False,
        comment="Monthly AI conversation quota per subscription tier",
    )
    ai_system_prompt: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Custom AI personality / system prompt override for this tenant",
    )
    custom_ai_instructions: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment=(
            "How the AI should behave with customers: tone, objection handling, "
            "closing a sale, sector-specific guidance. Distinct from "
            "ai_system_prompt (base identity/persona) -- composed together in "
            "company_context.get_tenant_persona()."
        ),
    )
    persona_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("personas.persona_id", ondelete="SET NULL"), nullable=True,
        comment="Bot persona (style only). NULL = the standard professional style. Re-checked against the plan on every use.",
    )
    logo_url: Mapped[Optional[str]] = mapped_column(
        String(1000),
        nullable=True,
        comment="Public URL of the tenant's company logo (stored in S3/MinIO)",
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    users: Mapped[list[TenantUser]] = relationship(
        "TenantUser", back_populates="tenant", cascade="all, delete-orphan"
    )
    customers: Mapped[list[Customer]] = relationship(
        "Customer", back_populates="tenant", cascade="all, delete-orphan"
    )
    listings: Mapped[list[PropertyListing]] = relationship(
        "PropertyListing", back_populates="tenant", cascade="all, delete-orphan"
    )
    conversations: Mapped[list[Conversation]] = relationship(
        "Conversation", back_populates="tenant", cascade="all, delete-orphan"
    )
    reports: Mapped[list[CustomerReport]] = relationship(
        "CustomerReport", back_populates="tenant", cascade="all, delete-orphan"
    )
    vip_subscribers: Mapped[list["VipSubscriber"]] = relationship(
        "VipSubscriber", back_populates="tenant", cascade="all, delete-orphan"
    )
    company_profile: Mapped[Optional["CompanyProfile"]] = relationship(
        "CompanyProfile",
        back_populates="tenant",
        uselist=False,
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        return f"<Tenant id={self.tenant_id} name={self.business_name!r}>"


# ══════════════════════════════════════════════════════════════════════════════
# 2. TenantUser  (B2B Dashboard Agent / Admin)
# ══════════════════════════════════════════════════════════════════════════════
class TenantUser(Base, TimestampMixin, TenantScopedMixin):
    """
    A human operator of the OmniFlow B2B dashboard.

    Roles:
      - ADMIN   — Full tenant management + all agent capabilities.
      - AGENT   — Handle human-takeover conversations; view customer data.
      - AUDITOR — Read-only access to conversations and reports.
    """
    __tablename__ = "tenant_users"
    __table_args__ = (
        UniqueConstraint("tenant_id", "email", name="uq_tenant_users_tenant_email"),
        Index("ix_tenant_users_tenant_role", "tenant_id", "role"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    clerk_id: Mapped[Optional[str]] = mapped_column(
        String(100),
        nullable=True,
        unique=True,
        index=True,
        comment="Clerk User ID (user_2abcdef...)",
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(
        String(254),
        nullable=False,
        comment="Login email — unique within tenant scope",
    )
    phone_number: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True,
        comment="User phone number",
    )
    hashed_password: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Argon2id / bcrypt hash — NEVER store plaintext",
    )
    role: Mapped[TenantUserRole] = mapped_column(
        String(20),
        nullable=False,
        default=TenantUserRole.AGENT,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    last_login_at: Mapped[Optional[datetime]] = mapped_column(nullable=True)

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="users")
    assigned_conversations: Mapped[list[Conversation]] = relationship(
        "Conversation",
        back_populates="assigned_agent",
        foreign_keys="Conversation.assigned_agent_id",
    )

    def __repr__(self) -> str:
        return f"<TenantUser id={self.user_id} email={self.email!r} role={self.role}>"


# ══════════════════════════════════════════════════════════════════════════════
# 3. Customer  (Unified B2C Identity)
# ══════════════════════════════════════════════════════════════════════════════
class Customer(Base, TimestampMixin, TenantScopedMixin):
    """
    A single end-customer record, unified across all channels.

    Identity Resolution:
      The unified_phone (E.164) is the golden identifier.
      One customer may have conversations on WhatsApp, TikTok, etc. — all
      linked back to this single record.

    PDPL Compliance:
      is_processing_restricted = True means the customer has exercised their
      right to restrict data processing under Saudi PDPL. Any AI worker that
      reads this flag MUST bypass LLM processing and route immediately to
      a human agent.
    """
    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "unified_phone",
            name="uq_customers_tenant_phone",
        ),
        Index("ix_customers_vcard_state", "tenant_id", "vcard_state"),
    )

    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    unified_phone: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        comment="E.164 phone number — golden identifier across all channels",
    )
    display_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    whatsapp_profile_name: Mapped[Optional[str]] = mapped_column(
        String(200), nullable=True
    )

    # Identity & CRM (migration 0022). `unified_phone` stays the messaging contact key (a phone for
    # WhatsApp, the platform user id for Instagram/Messenger); `phone_e164` is the REAL phone only.
    source: Mapped[str] = mapped_column(
        String(20), nullable=False, default="whatsapp", server_default="whatsapp",
        comment="whatsapp | instagram | messenger | manual | import",
    )
    channel_user_ids: Mapped[dict] = mapped_column(
        JSONB, nullable=False, default=dict, server_default="{}",
        comment='channel -> platform user id, e.g. {"instagram": "1784..."}',
    )
    phone_e164: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, comment="real phone number (E.164) or NULL")
    email: Mapped[Optional[str]] = mapped_column(String(254), nullable=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    tags: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # PDPL marketing consent: no opt-in, no broadcast. opt_out_at wins over any import/re-import.
    marketing_opt_in: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    opt_in_source: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    opt_in_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    opt_out_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    erased_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="PDPL erasure: PII wiped, row kept for aggregates")

    # PDPL / Privacy
    is_processing_restricted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True,
        comment="PDPL opt-out — if True, skip AI and route to human immediately",
    )
    is_vip: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )

    # VCard state machine
    vcard_state: Mapped[CustomerVCardState] = mapped_column(
        String(40),
        nullable=False,
        default=CustomerVCardState.NEW,
        comment="State in the VCard follow-up drip sequence",
    )
    vcard_opened_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Set the first time the vcard message's delivery_status reaches READ (lead scoring signal)",
    )

    # AI-extracted explicit profile (sector-agnostic buying signals) ────────
    extracted_profile: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True,
        comment='Generic LLM-extracted buying signals, e.g. {"budget_min":..,"budget_max":..,'
                '"location":..,"stated_need":..,"urgency":bool}. Null fields mean not stated. '
                "See shared/services/customer_profile_extractor.py.",
    )
    extracted_profile_updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When extracted_profile was last (re)computed",
    )

    # Sales closing (migration 0036): what the customer SAID, extracted by rules -- see src/sales/qualification.py
    qualification: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")

    # AI Lead Scoring
    engagement_score: Mapped[Optional[int]] = mapped_column(
        nullable=True,
        default=0,
        index=True,
        comment="AI-computed engagement score 0–100. Higher = hotter lead.",
    )

    # Vault
    vault_s3_prefix: Mapped[Optional[str]] = mapped_column(
        String(500),
        nullable=True,
        comment="S3 prefix for this customer's private document vault",
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="customers")
    conversations: Mapped[list[Conversation]] = relationship(
        "Conversation", back_populates="customer", cascade="all, delete-orphan"
    )
    reports: Mapped[list[CustomerReport]] = relationship(
        "CustomerReport", back_populates="customer", cascade="all, delete-orphan"
    )

    def contact_key_for(self, channel: str | None) -> str:
        """Recipient id for `channel`: the platform user id for Instagram/Messenger, else `unified_phone`.
        Needed once two identities were merged into one customer (one `unified_phone`, several channels)."""
        if channel and channel != "whatsapp":
            key = (self.channel_user_ids or {}).get(str(channel))
            if key:
                return key
            return self.unified_phone
        # WhatsApp: the real phone wins (the contact key may be a platform id after an Instagram+WhatsApp merge)
        return self.phone_e164 or self.unified_phone

    def __repr__(self) -> str:
        return f"<Customer id={self.customer_id} phone={self.unified_phone!r}>"


# ══════════════════════════════════════════════════════════════════════════════
# 4. PropertyListing
# ══════════════════════════════════════════════════════════════════════════════
class PropertyListing(Base, TimestampMixin, TenantScopedMixin):
    """
    A single real estate listing owned by a Tenant.

    rega_ad_number:
        Mandatory REGA advertisement number (رقم الإعلان).
        Validated via REGA Property Verification API before is_verified=True.

    The Qdrant vector index for RAG is keyed by `listing_id` (str form),
    so the UUID here must be serializable to string cheaply.
    """
    __tablename__ = "property_listings"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "rega_ad_number",
            name="uq_listings_tenant_rega",
        ),
        Index("ix_listings_tenant_status", "tenant_id", "status"),
        Index("ix_listings_tenant_type", "tenant_id", "property_type"),
    )

    listing_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    rega_ad_number: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        comment="REGA advertisement number (رقم الإعلان) — unique per tenant",
    )
    property_type: Mapped[PropertyType] = mapped_column(
        String(30), nullable=False
    )
    status: Mapped[ListingStatus] = mapped_column(
        String(30),
        nullable=False,
        default=ListingStatus.PENDING_VERIFICATION,
    )
    is_verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        index=True,
        comment="True only after REGA API confirms the ad number",
    )

    # Location
    city: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    district: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    latitude: Mapped[Optional[float]] = mapped_column(nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(nullable=True)

    # Pricing
    price: Mapped[Optional[float]] = mapped_column(
        Numeric(14, 2), nullable=True, comment="Price in SAR"
    )
    area_sqm: Mapped[Optional[float]] = mapped_column(
        Numeric(10, 2), nullable=True
    )
    bedrooms: Mapped[Optional[int]] = mapped_column(nullable=True)
    bathrooms: Mapped[Optional[int]] = mapped_column(nullable=True)

    # RAG content
    description_ar: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="Arabic description — embedded in Qdrant"
    )
    description_en: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, comment="English description — embedded in Qdrant"
    )
    qdrant_point_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        nullable=True,
        unique=True,
        comment="UUID string referencing the Qdrant vector point",
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="listings")

    def __repr__(self) -> str:
        return (
            f"<PropertyListing id={self.listing_id} "
            f"rega={self.rega_ad_number!r} type={self.property_type}>"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 5. Conversation
# ══════════════════════════════════════════════════════════════════════════════
class Conversation(Base, TimestampMixin, TenantScopedMixin):
    """
    An omni-channel conversation thread between a Customer and the system.

    Status state machine:
        AI_ACTIVE  →  HUMAN_ACTIVE  →  CLOSED
                   ↘  ESCALATED     →  HUMAN_ACTIVE
                                    →  CLOSED
        Any state  →  DORMANT  (no activity for N days)

    channel:
        The originating channel (whatsapp, tiktok, etc.). A customer may
        have multiple concurrent conversations on different channels, each
        tracked as a separate Conversation row.

    assigned_agent_id:
        NULL when AI_ACTIVE. Set to a TenantUser.user_id when a human
        takes over via the B2B dashboard.
    """
    __tablename__ = "conversations"
    __table_args__ = (
        Index("ix_conversations_tenant_status", "tenant_id", "status"),
        Index("ix_conversations_customer", "customer_id"),
        Index("ix_conversations_agent", "assigned_agent_id"),
    )

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    assigned_agent_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenant_users.user_id", ondelete="SET NULL"),
        nullable=True,
        comment="NULL = AI active; set when human takes over",
    )
    channel: Mapped[Channel] = mapped_column(
        String(20), nullable=False, comment="Originating channel"
    )
    platform_conversation_id: Mapped[Optional[str]] = mapped_column(
        String(200),
        nullable=True,
        index=True,
        comment="Platform-native thread/conversation ID for deduplication",
    )
    status: Mapped[ConversationStatus] = mapped_column(
        String(20),
        nullable=False,
        default=ConversationStatus.AI_ACTIVE,
        index=True,
    )
    ai_reply_epoch: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
        comment=(
            "Fencing token, bumped atomically every time a human takes over "
            "this conversation (repository.assign_agent) -- and never reset "
            "by return_to_ai, unlike `status`. An AI-generated reply "
            "captures this value before starting its LLM call; "
            "outbound_dispatcher atomically re-checks it right before "
            "dispatch. This specifically catches a takeover that started "
            "AND ENDED (agent returned control to AI) within that window --"
            " `status` alone is back to AI_ACTIVE by then and blind to it, "
            "but the epoch still shows a human read/replied to the customer "
            "in between. Does NOT close the much smaller, structurally "
            "irreducible gap between this check and the actual network "
            "call itself (no DB-only mechanism can make an HTTP request "
            "conditional on a DB row in one atomic step)."
        ),
    )
    last_message_at: Mapped[Optional[datetime]] = mapped_column(
        nullable=True, index=True
    )
    message_count: Mapped[int] = mapped_column(
        default=0, nullable=False, comment="Cached message count for pagination"
    )
    consultation: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True, comment="Consultation pack: case in progress and last handoff package"
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="conversations")
    customer: Mapped[Customer] = relationship(
        "Customer", back_populates="conversations"
    )
    assigned_agent: Mapped[Optional[TenantUser]] = relationship(
        "TenantUser",
        back_populates="assigned_conversations",
        foreign_keys=[assigned_agent_id],
    )
    messages: Mapped[list[Message]] = relationship(
        "Message", back_populates="conversation", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return (
            f"<Conversation id={self.conversation_id} "
            f"channel={self.channel} status={self.status}>"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 6. Message
# ══════════════════════════════════════════════════════════════════════════════
class Message(Base, TimestampMixin):
    """
    A single message inside a Conversation.

    Note: Message does NOT carry tenant_id directly. RLS is enforced via
    the parent Conversation row. Queries always JOIN through conversation_id.

    sender_type:
        - 'customer'     — inbound message from the end customer
        - 'ai_bot'       — outbound generated by the LLM pipeline
        - 'human_agent'  — outbound typed by a TenantUser

    agent_id:
        NULL unless sender_type = 'human_agent'. Points to TenantUser.user_id.

    s3_media_url:
        Pre-signed or permanent S3 URL for audio / image / video / document
        payloads. For voice messages this is the original audio file.
        The transcription (if any) is stored in text_content.
    """
    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_conversation_created", "conversation_id", "created_at"),
        # a platform message id is unique inside ONE tenant (the same id may legitimately reach two offices)
        UniqueConstraint("tenant_id", "platform_message_id", name="uq_messages_tenant_platform_message_id"),
    )

    message_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
        nullable=False,
        server_default=FetchedValue(),
        comment="Filled by the BEFORE INSERT trigger from the conversation (migration 0038); never set by hand",
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sender_type: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        comment="'customer' | 'ai_bot' | 'human_agent'",
    )
    agent_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenant_users.user_id", ondelete="SET NULL"),
        nullable=True,
        comment="Set only when sender_type = 'human_agent'",
    )
    message_type: Mapped[MessageType] = mapped_column(
        String(20), nullable=False, default=MessageType.TEXT
    )
    text_content: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Plaintext body or Whisper transcription of audio",
    )
    s3_media_url: Mapped[Optional[str]] = mapped_column(
        String(1000),
        nullable=True,
        comment="S3 URL for audio/image/video/document payloads",
    )
    transcribed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false"),
        comment="True when text_content is a machine transcript of a voice note",
    )
    platform_message_id: Mapped[Optional[str]] = mapped_column(
        String(200),
        nullable=True,
        comment="Platform-native message ID — used for deduplication (unique per tenant)",
    )
    llm_routing_tier: Mapped[Optional[str]] = mapped_column(
        String(10),
        nullable=True,
        comment="Routing tier that generated this response: L0–L3 | VAULT | HUMAN",
    )
    tokens_used: Mapped[Optional[int]] = mapped_column(
        nullable=True, comment="LLM token cost for this message"
    )
    latency_ms: Mapped[Optional[int]] = mapped_column(
        nullable=True, comment="End-to-end generation latency in milliseconds"
    )
    delivery_status: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
        default="PENDING",
        comment="'PENDING' | 'SENT' | 'DELIVERED' | 'READ' | 'FAILED'",
    )
    failure_reason: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Meta status-webhook error, set only when delivery_status='FAILED'",
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    conversation: Mapped[Conversation] = relationship(
        "Conversation", back_populates="messages"
    )
    agent: Mapped[Optional[TenantUser]] = relationship(
        "TenantUser",
        foreign_keys=[agent_id],
    )

    def __repr__(self) -> str:
        return (
            f"<Message id={self.message_id} "
            f"sender={self.sender_type} type={self.message_type}>"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 7. CustomerReport
# ══════════════════════════════════════════════════════════════════════════════
class CustomerReport(Base, TimestampMixin, TenantScopedMixin):
    """
    A paid PDF report generated for a Customer.

    Report types (from SRS §5):
      - deed_check_29       — Deed Check Report (SAR 29)
      - municipal_consulting_15 — Municipal Consulting Report (SAR 15)
      - premium_consultation — Premium AI consultation bundle

    s3_url:
        Permanent (non-expiring) S3 URL. The API layer generates short-lived
        pre-signed URLs for download to avoid direct S3 exposure.

    payment_reference:
        Transaction ID from Moyasar / Tap gateway.
    """
    __tablename__ = "customer_reports"
    __table_args__ = (
        Index("ix_reports_tenant_customer", "tenant_id", "customer_id"),
        Index("ix_reports_tenant_type", "tenant_id", "report_type"),
    )

    report_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    report_type: Mapped[ReportType] = mapped_column(
        String(40), nullable=False
    )
    s3_url: Mapped[Optional[str]] = mapped_column(
        String(1000),
        nullable=True,
        comment="Permanent S3 object URL — serve via pre-signed URL in API",
    )
    price_sar: Mapped[Optional[float]] = mapped_column(
        Numeric(8, 2), nullable=True, comment="Amount charged in SAR"
    )
    payment_reference: Mapped[Optional[str]] = mapped_column(
        String(200),
        nullable=True,
        comment="Gateway transaction ID (Moyasar / Tap)",
    )
    is_delivered: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False,
        comment="True after the report PDF was sent to the customer",
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="reports")
    customer: Mapped[Customer] = relationship(
        "Customer", back_populates="reports"
    )

    def __repr__(self) -> str:
        return (
            f"<CustomerReport id={self.report_id} "
            f"type={self.report_type} delivered={self.is_delivered}>"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 8. SupportTicket
# ══════════════════════════════════════════════════════════════════════════════
class SupportTicket(Base, TimestampMixin, TenantScopedMixin):
    """
    A support request raised by a tenant user from the B2B dashboard.

    Tenant-scoped: covered by the same RLS policy family as the other
    tenant tables (see migration 0007).
    """
    __tablename__ = "support_tickets"
    __table_args__ = (
        Index("ix_support_tickets_tenant_status", "tenant_id", "status"),
        Index("ix_support_tickets_created_by", "created_by_user_id"),
    )

    ticket_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    created_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenant_users.user_id", ondelete="SET NULL"),
        nullable=True,
        comment="Author of the ticket; NULL if the user was later removed",
    )
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[SupportTicketStatus] = mapped_column(
        String(20),
        nullable=False,
        default=SupportTicketStatus.OPEN,
        comment="open | in_progress | closed",
    )
    reference: Mapped[Optional[str]] = mapped_column(String(20), nullable=True, unique=True, comment="Human-friendly number shown to the customer, e.g. OF-7K3Q9ZP2")
    category: Mapped[str] = mapped_column(String(30), nullable=False, default="other", server_default="other")
    priority: Mapped[str] = mapped_column(String(10), nullable=False, default="normal", server_default="normal")
    first_response_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant")
    created_by: Mapped[Optional[TenantUser]] = relationship(
        "TenantUser", foreign_keys=[created_by_user_id]
    )

    def __repr__(self) -> str:
        return f"<SupportTicket id={self.ticket_id} status={self.status}>"


# ══════════════════════════════════════════════════════════════════════════════
# 9. BroadcastCampaign
# ══════════════════════════════════════════════════════════════════════════════
class BroadcastCampaign(Base, TimestampMixin, TenantScopedMixin):
    """
    A VIP / marketing broadcast campaign.

    Status machine:
        draft → scheduled → sending → completed
        draft/scheduled → cancelled
        sending → failed
    """
    __tablename__ = "broadcast_campaigns"
    __table_args__ = (
        Index("ix_broadcast_campaigns_tenant_status", "tenant_id", "status"),
        Index("ix_broadcast_campaigns_scheduled_at", "scheduled_at"),
    )

    campaign_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    message_template: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="Body sent to each recipient; may contain {{placeholders}}",
    )
    target_audience: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True,
        comment='Audience selector, e.g. {"list_type": "daily_rentals"}',
    )
    campaign_type: Mapped[Optional[str]] = mapped_column(
        String(40),
        nullable=True,
        comment="Free-form campaign classification used by the broadcast worker",
    )
    meta_template_id: Mapped[Optional[str]] = mapped_column(
        String(120),
        nullable=True,
        comment="Approved Meta WhatsApp template ID used for the send",
    )
    status: Mapped[BroadcastCampaignStatus] = mapped_column(
        String(20),
        nullable=False,
        default=BroadcastCampaignStatus.DRAFT,
        comment="draft | scheduled | sending | completed | cancelled | failed",
    )
    scheduled_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When the campaign should start sending (UTC)",
    )
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Set by the broadcast worker when the send finishes",
    )
    template_language: Mapped[str] = mapped_column(String(10), nullable=False, default="ar", server_default="ar")
    template_params: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]",
        comment='Body variables in order ({{1}}, {{2}}…); each may use {name} / {city} per recipient',
    )
    send_rate_per_second: Mapped[int] = mapped_column(Integer, nullable=False, default=20, server_default="20")
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="Why the campaign failed / was rejected")
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    recipients_count: Mapped[Optional[int]] = mapped_column(
        nullable=True,
        comment=(
            "Estimated audience size computed at creation time from "
            "target_audience (see gateway/routers/broadcasts.py::_count_audience). "
            "Recomputed by the broadcast worker at send time."
        ),
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant")
    deliveries: Mapped[list["BroadcastDelivery"]] = relationship(
        "BroadcastDelivery", back_populates="campaign", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return (
            f"<BroadcastCampaign id={self.campaign_id} "
            f"title={self.title!r} status={self.status}>"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 10. VipSubscriber
# ══════════════════════════════════════════════════════════════════════════════
class VipSubscriber(Base, TimestampMixin, TenantScopedMixin):
    """
    A customer who has opted into the VIP broadcast list.

    Status machine:
        pending → active         (after first message received)
        active  → opted_out      (customer sends opt-out keyword)
        active  → declined       (manually removed by agent)
        opted_out → active       (customer re-subscribes after cooldown)

    References: SRS §5 VIP Subscriber Management
    """
    __tablename__ = "vip_subscribers"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "customer_id",
            name="uq_vip_subscribers_tenant_customer",
        ),
        Index("ix_vip_subscribers_tenant_status", "tenant_id", "status"),
        Index("ix_vip_subscribers_customer", "customer_id"),
    )

    subscriber_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="active",
        comment="active | opted_out | declined | pending",
    )
    opted_in_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Timestamp when the customer confirmed VIP opt-in",
    )
    opted_out_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Timestamp when the customer opted out",
    )
    messages_sent_this_week: Mapped[int] = mapped_column(
        default=0,
        nullable=False,
        comment="Rolling count — reset by the weekly job; enforces send-rate SLA",
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="vip_subscribers")
    customer: Mapped[Customer] = relationship("Customer")

    def __repr__(self) -> str:
        return (
            f"<VipSubscriber id={self.subscriber_id} "
            f"customer={self.customer_id} status={self.status}>"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 11. BroadcastDelivery
# ══════════════════════════════════════════════════════════════════════════════
class BroadcastDelivery(Base, TimestampMixin, TenantScopedMixin):
    """
    Per-recipient delivery record for a BroadcastCampaign.

    The broadcast worker creates one row per (campaign, customer) pair
    and updates it as the message moves through the delivery pipeline.

    delivery_status:
        PENDING  — queued, not yet sent
        SENT     — dispatched to Meta API
        DELIVERED — Meta confirmed delivery
        READ     — read receipt received
        FAILED   — send attempt failed (see error_detail)

    References: SRS §5 VIP Broadcast
    """
    __tablename__ = "broadcast_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "campaign_id", "customer_id",
            name="uq_broadcast_deliveries_campaign_customer",
        ),
        Index("ix_broadcast_deliveries_tenant_status", "tenant_id", "delivery_status"),
        Index("ix_broadcast_deliveries_campaign", "campaign_id"),
        Index("ix_broadcast_deliveries_customer", "customer_id"),
    )

    delivery_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    campaign_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("broadcast_campaigns.campaign_id", ondelete="CASCADE"),
        nullable=False,
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    delivery_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="PENDING",
        comment="PENDING | SENT | DELIVERED | READ | FAILED",
    )
    platform_message_id: Mapped[Optional[str]] = mapped_column(
        String(200),
        nullable=True,
        comment="Platform-native message ID returned by Meta API",
    )
    sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When the message was dispatched to the channel API",
    )
    delivered_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When Meta confirmed delivery",
    )
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, comment="When Meta reported the read receipt")
    error_detail: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Error message if delivery_status = FAILED",
    )
    retry_count: Mapped[int] = mapped_column(
        default=0,
        nullable=False,
        comment="Number of send attempts made",
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant")
    campaign: Mapped[BroadcastCampaign] = relationship(
        "BroadcastCampaign", back_populates="deliveries"
    )
    customer: Mapped[Customer] = relationship("Customer")

    def __repr__(self) -> str:
        return (
            f"<BroadcastDelivery id={self.delivery_id} "
            f"campaign={self.campaign_id} status={self.delivery_status}>"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 12. CompanyProfile  (Knowledge Base — structured fields)
# ══════════════════════════════════════════════════════════════════════════════
class CompanyProfile(Base, TenantScopedMixin):
    """
    The tenant's own business knowledge, entered once in the dashboard and
    injected into EVERY AI system prompt (SRS §4.2 — Knowledge Base).

    Relationship to `tenants` is strictly 1:1 — `tenant_id` is both PK and FK,
    with ON DELETE CASCADE so removing a tenant removes its profile.

    This is the *static* half of the knowledge base. The *dynamic* half lives in
    `knowledge_documents` + Qdrant and is retrieved per-question by the RAG
    pipeline. Keep this table small: everything here is paid for on every single
    LLM call, so long-form material belongs in an uploaded document instead.

    No `created_at` — the row is created lazily on first PATCH /api/v1/knowledge/profile
    and only `updated_at` is meaningful.
    """
    __tablename__ = "company_profiles"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
        primary_key=True,
        comment="PK + FK — RLS partition key; one profile per tenant",
    )

    business_description: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Free-text description of the agency / office",
    )
    services_offered: Mapped[Optional[list]] = mapped_column(
        JSONB,
        nullable=True,
        comment='Array of service labels, e.g. ["بيع", "إيجار", "إدارة أملاك"]',
    )
    target_areas: Mapped[Optional[list]] = mapped_column(
        JSONB,
        nullable=True,
        comment='Array of cities/districts served, e.g. ["الرياض - النرجس"]',
    )
    pricing_policy: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Commission / pricing policy in the tenant's own words",
    )
    working_hours: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Free text ('الأحد–الخميس 9ص–6م'). Deliberately unstructured.",
    )
    contact_phone: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    contact_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    contact_address: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    social_links: Mapped[Optional[dict]] = mapped_column(
        JSONB,
        nullable=True,
        comment='Object, e.g. {"instagram": "...", "x": "...", "website": "..."}',
    )
    unique_selling_points: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="What differentiates this agency from competitors",
    )
    policies_text: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="General policies: cancellation, guarantees, refunds…",
    )
    faq: Mapped[Optional[list]] = mapped_column(
        JSONB,
        nullable=True,
        comment='Array of {"question": str, "answer": str}',
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant", back_populates="company_profile")

    def __repr__(self) -> str:
        return f"<CompanyProfile tenant={self.tenant_id}>"


# ══════════════════════════════════════════════════════════════════════════════
# 13. KnowledgeDocument  (Knowledge Base — uploaded files)
# ══════════════════════════════════════════════════════════════════════════════
class KnowledgeDocument(Base, TenantScopedMixin):
    """
    A file uploaded by the tenant (catalogue, FAQ sheet, price list…) that is
    parsed, chunked, embedded and stored in the tenant's Qdrant documents
    collection so the AI can cite it when answering customers.

    The row is the source of truth for ingestion state; the vectors themselves
    live in Qdrant keyed by `document_id` in their payload, which is what makes
    DELETE able to purge them.
    """
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        Index("ix_knowledge_documents_tenant_status", "tenant_id", "status"),
        Index("ix_knowledge_documents_created_at", "created_at"),
    )

    document_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    title: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Human-friendly title; defaults to the original filename",
    )
    original_filename: Mapped[str] = mapped_column(String(500), nullable=False)
    file_type: Mapped[str] = mapped_column(
        String(10),
        nullable=False,
        comment="pdf | docx | txt | csv",
    )
    s3_key: Mapped[str] = mapped_column(
        String(1000),
        nullable=False,
        comment="Object key inside the knowledge bucket",
    )
    file_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[KnowledgeDocumentStatus] = mapped_column(
        String(20),
        nullable=False,
        default=KnowledgeDocumentStatus.UPLOADED,
        comment="uploaded | processing | indexed | failed",
    )
    chunk_count: Mapped[Optional[int]] = mapped_column(
        nullable=True,
        comment="Number of vectors written to Qdrant; NULL until indexed",
    )
    error_message: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        comment="Populated when status = failed",
    )
    uploaded_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenant_users.user_id", ondelete="SET NULL"),
        nullable=True,
        comment="Uploader; NULL if the user was later removed",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )
    indexed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When ingestion finished successfully",
    )

    # ── Relationships ─────────────────────────────────────────────────────────
    tenant: Mapped[Tenant] = relationship("Tenant")

    def __repr__(self) -> str:
        return (
            f"<KnowledgeDocument id={self.document_id} "
            f"title={self.title!r} status={self.status}>"
        )


# ══════════════════════════════════════════════════════════════════════════════
# 15. ConversationNote — agent-authored internal note (inbox quick action)
# ══════════════════════════════════════════════════════════════════════════════
class ConversationNote(Base, TimestampMixin, TenantScopedMixin):
    """
    An internal note an agent attaches to a conversation — never shown to the
    customer. The "warning" severity is meant for the "إضافة ملاحظة تحذير"
    quick-action button (e.g. flagging a difficult or high-risk customer).
    """
    __tablename__ = "conversation_notes"
    __table_args__ = (
        Index("ix_conversation_notes_conversation", "conversation_id", "created_at"),
    )

    note_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"),
        nullable=False,
    )
    author_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenant_users.user_id", ondelete="SET NULL"),
        nullable=True,
        comment="NULL if the authoring agent was later removed",
    )
    body: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[NoteSeverity] = mapped_column(
        String(20), nullable=False, default=NoteSeverity.INFO,
    )

    def __repr__(self) -> str:
        return f"<ConversationNote id={self.note_id} severity={self.severity}>"


# ══════════════════════════════════════════════════════════════════════════════
# 16. Appointment — scheduled viewing (inbox quick action)
# ══════════════════════════════════════════════════════════════════════════════
class Appointment(Base, TimestampMixin, TenantScopedMixin):
    """
    A scheduled property-viewing appointment tied to a conversation.

    Deliberately minimal: a structured date/time + location note. Does NOT
    implement the full SRS §5 appointment subsystem (distance-based dispatch
    routing, CalDAV/Google Calendar/Outlook sync, conflict detection,
    automated 24h/1h reminders) — that's a substantial separate feature.
    See IMPLEMENTATION_STATUS.md for the scope-cut rationale.
    """
    __tablename__ = "appointments"
    __table_args__ = (
        Index("ix_appointments_conversation", "conversation_id", "scheduled_at"),
        Index("ix_appointments_tenant_status", "tenant_id", "status"),
    )

    appointment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"),
        nullable=False,
    )
    customer_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    created_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenant_users.user_id", ondelete="SET NULL"),
        nullable=True,
    )
    scheduled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
    )
    location_note: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    status: Mapped[AppointmentStatus] = mapped_column(
        String(20), nullable=False, default=AppointmentStatus.SCHEDULED,
    )
    listing_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("property_listings.listing_id", ondelete="SET NULL"), nullable=True)
    staff_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("tenant_users.user_id", ondelete="SET NULL"), nullable=True)
    reminder_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    source: Mapped[str] = mapped_column(String(10), nullable=False, default="staff", server_default="staff", comment="staff | bot")

    def __repr__(self) -> str:
        return f"<Appointment id={self.appointment_id} status={self.status} at={self.scheduled_at}>"


# ══════════════════════════════════════════════════════════════════════════════
# 17. ImportJob / ImportMappingTemplate -- bulk import (properties now, customers next)
# ══════════════════════════════════════════════════════════════════════════════
class ImportJob(Base, TimestampMixin, TenantScopedMixin):
    """
    One bulk-import run. The uploaded file and its normalised rows live in object
    storage (private bucket); this row holds state, mapping, options and counters.

    status: uploaded -> validated -> queued -> running -> completed | failed | cancelled
    A failed job can be re-committed: it resumes from `processed_rows`.
    """
    __tablename__ = "import_jobs"
    __table_args__ = (
        Index("ix_import_jobs_tenant_created", "tenant_id", "created_at"),
        Index("ix_import_jobs_status_lease", "status", "lease_expires_at"),
    )

    import_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False, index=True, comment="RLS partition key — must match app.current_tenant_id",
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False, comment="properties | customers")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="uploaded")
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_kind: Mapped[str] = mapped_column(String(10), nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_key: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="object key of the original upload")
    rows_key: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="object key of the normalised rows JSON")
    errors_key: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, comment="object key of the failed-rows CSV")
    columns: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    mapping: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    options: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    summary: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True, comment="dry-run summary + first issues")
    total_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processed_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    skipped_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    indexed_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="listings synced to Qdrant")
    index_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="listings that could not be synced to Qdrant")
    index_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True, comment="last real indexing error (type: message)")
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    lease_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class TenantPreferences(Base):
    """Per-tenant operating preferences (one row per tenant; sections are validated JSON, defaults live in code).
    business_hours / handoff / ai_behavior / identity -- see shared/services/tenant_prefs.py. Tenant RLS."""
    __tablename__ = "tenant_preferences"

    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), primary_key=True,
        comment="RLS partition key — must match app.current_tenant_id",
    )
    business_hours: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    handoff: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    ai_behavior: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    identity: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    social_comments: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    sales: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    media: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    privacy: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class SupportTicketMessage(Base):
    """One entry of a support ticket thread: a customer/support message or a status-change line. Tenant RLS."""
    __tablename__ = "support_ticket_messages"

    message_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("support_tickets.ticket_id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False,
                                                 comment="RLS partition key — must match app.current_tenant_id")
    author_type: Mapped[str] = mapped_column(String(10), nullable=False, comment="customer | support | system")
    author_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    kind: Mapped[str] = mapped_column(String(10), nullable=False, default="message", server_default="message", comment="message | status")
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class SupportAttachment(Base):
    """A file attached to a ticket/message. The bytes live in the private support bucket; served only through the API."""
    __tablename__ = "support_attachments"

    attachment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("support_tickets.ticket_id", ondelete="CASCADE"), nullable=False)
    message_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("support_ticket_messages.message_id", ondelete="CASCADE"), nullable=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False,
                                                 comment="RLS partition key — must match app.current_tenant_id")
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class AuditLog(Base, TenantScopedMixin):
    """Append-only record of sensitive actions (who, what, how many, when). Tenant RLS."""
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_tenant_created", "tenant_id", "created_at"),
        Index("ix_audit_logs_tenant_action", "tenant_id", "action"),
    )

    audit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False, comment="RLS partition key — must match app.current_tenant_id",
    )
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_type: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    entity_id: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    details: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ImportMappingTemplate(Base, TimestampMixin, TenantScopedMixin):
    """A saved column mapping ("my agency's export looks like this") reused on later imports."""
    __tablename__ = "import_mapping_templates"
    __table_args__ = (
        UniqueConstraint("tenant_id", "kind", "name", name="uq_import_template_name"),
    )

    template_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"),
        nullable=False, index=True, comment="RLS partition key — must match app.current_tenant_id",
    )
    kind: Mapped[str] = mapped_column(String(30), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    mapping: Mapped[dict] = mapped_column(JSONB, nullable=False)


# ══════════════════════════════════════════════════════════════════════════════
# Billing (migration 0026) — plans are a global catalogue; the rest are tenant RLS
# ══════════════════════════════════════════════════════════════════════════════

class Plan(Base):
    """Sellable plan. Prices are VAT-exclusive halalas. `is_placeholder` = the owner has not decided the real price yet."""
    __tablename__ = "plans"

    plan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    name_ar: Mapped[str] = mapped_column(String(100), nullable=False)
    description_ar: Mapped[Optional[str]] = mapped_column(Text)
    price_monthly_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    price_yearly_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="SAR")
    limits: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_placeholder: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    contact_sales: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, comment="Enterprise: never purchasable online")
    persona_tier: Mapped[str] = mapped_column(String(12), nullable=False, default="standard", comment="standard | signature | custom: which bot personas the plan may use")
    max_personas: Mapped[int] = mapped_column(Integer, nullable=False, default=1, comment="How many custom personas an office on this plan may own")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Persona(Base):
    """A bot persona: HOW the assistant speaks. Never a source of facts. owner_tenant_id NULL = shared platform persona (signature)."""
    __tablename__ = "personas"

    persona_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    key: Mapped[str] = mapped_column(String(60), nullable=False)
    kind: Mapped[str] = mapped_column(String(12), nullable=False, comment="signature | custom")
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    style_guide: Mapped[str] = mapped_column(Text, nullable=False)
    few_shot_examples: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    owner_tenant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=True)
    unapproved_style: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false", comment="Style not from the client: needs per-office approval before going live")
    consent_confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    consent_note: Mapped[Optional[str]] = mapped_column(String(500))
    consent_confirmed_by: Mapped[Optional[str]] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PlanAddon(Base):
    """Per-unit recurring add-on (extra seat, extra WhatsApp number). VAT-exclusive; yearly = 10 x monthly like the plans."""
    __tablename__ = "plan_addons"

    code: Mapped[str] = mapped_column(String(30), primary_key=True)
    name_ar: Mapped[str] = mapped_column(String(100), nullable=False)
    price_monthly_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    limit_key: Mapped[str] = mapped_column(String(30), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    unavailable_reason: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Subscription(Base):
    """One per tenant. The single source of truth for access; `tenants.status` is kept as a mirror."""
    __tablename__ = "subscriptions"

    subscription_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False, unique=True,
                                                 comment="RLS partition key — must match app.current_tenant_id")
    plan_code: Mapped[str] = mapped_column(String(30), nullable=False, default="economic")
    billing_interval: Mapped[str] = mapped_column(String(10), nullable=False, default="monthly")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="trial")
    is_exempt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    trial_ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    current_period_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    current_period_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancel_at_period_end: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    grace_ends_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_payment_error: Mapped[Optional[str]] = mapped_column(Text)
    pending_plan_code: Mapped[Optional[str]] = mapped_column(String(30))
    pending_interval: Mapped[Optional[str]] = mapped_column(String(10))
    provider: Mapped[Optional[str]] = mapped_column(String(20))
    payment_token: Mapped[Optional[str]] = mapped_column(Text, comment="Fernet-encrypted provider token; never a card number")
    card_brand: Mapped[Optional[str]] = mapped_column(String(20))
    card_last4: Mapped[Optional[str]] = mapped_column(String(4))
    addon_seats: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    addon_whatsapp_numbers: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quota_exhausted_action: Mapped[str] = mapped_column(String(10), nullable=False, default="handoff", comment="handoff | stop — when plan quota + credits are spent")
    auto_topup_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    auto_topup_pack: Mapped[Optional[str]] = mapped_column(String(30))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class PaymentTransaction(Base):
    __tablename__ = "transactions"

    transaction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False,
                                                 comment="RLS partition key — must match app.current_tenant_id")
    subscription_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("subscriptions.subscription_id", ondelete="RESTRICT"), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    plan_code: Mapped[str] = mapped_column(String(30), nullable=False)
    billing_interval: Mapped[str] = mapped_column(String(10), nullable=False)
    subtotal_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    vat_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="SAR")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    provider_payment_id: Mapped[Optional[str]] = mapped_column(String(100))
    provider_invoice_id: Mapped[Optional[str]] = mapped_column(String(100))
    checkout_url: Mapped[Optional[str]] = mapped_column(Text)
    failure_reason: Mapped[Optional[str]] = mapped_column(Text)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    period_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    paid_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    meta: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, comment="add-on / top-up details for non-plan transactions")


class TopupPack(Base):
    """Prepaid AI-reply pack (global catalogue). VAT-exclusive halalas."""
    __tablename__ = "topup_packs"

    code: Mapped[str] = mapped_column(String(30), primary_key=True)
    replies: Mapped[int] = mapped_column(Integer, nullable=False)
    price_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    validity_months: Mapped[int] = mapped_column(Integer, nullable=False, default=12)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ReplyCredit(Base):
    """A purchased block of AI replies (tenant RLS). Spent after the plan's monthly quota, earliest expiry first."""
    __tablename__ = "reply_credits"

    credit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False)
    pack_code: Mapped[str] = mapped_column(String(30), nullable=False)
    replies_total: Mapped[int] = mapped_column(Integer, nullable=False)
    replies_remaining: Mapped[int] = mapped_column(Integer, nullable=False)
    source: Mapped[str] = mapped_column(String(12), nullable=False, default="purchase")
    transaction_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("transactions.transaction_id", ondelete="RESTRICT"), unique=True)
    purchased_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class LlmUsage(Base):
    """One row per billable AI reply: measured tokens x configured prices (or the default per-reply cost when unmeasured)."""
    __tablename__ = "llm_usage"

    usage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False)
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    model: Mapped[str] = mapped_column(String(80), nullable=False)
    tier: Mapped[str] = mapped_column(String(30), nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_sar: Mapped[float] = mapped_column(Numeric(14, 6), nullable=False)
    cost_source: Mapped[str] = mapped_column(String(10), nullable=False)
    quota_source: Mapped[str] = mapped_column(String(8), nullable=False, default="plan")


class LlmUsageDaily(Base):
    __tablename__ = "llm_usage_daily"

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    tier: Mapped[str] = mapped_column(String(30), primary_key=True)
    model: Mapped[str] = mapped_column(String(80), primary_key=True)
    replies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    cost_sar: Mapped[float] = mapped_column(Numeric(14, 6), nullable=False, default=0)


class BillingInvoice(Base):
    __tablename__ = "invoices"

    invoice_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False,
                                                 comment="RLS partition key — must match app.current_tenant_id")
    transaction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("transactions.transaction_id", ondelete="RESTRICT"), nullable=False, unique=True)
    invoice_number: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="issued")
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    subtotal_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    vat_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    total_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    vat_rate_bp: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="SAR")
    description: Mapped[str] = mapped_column(Text, nullable=False)
    period_start: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    seller: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    buyer: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class Refund(Base):
    __tablename__ = "refunds"

    refund_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False)
    transaction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("transactions.transaction_id", ondelete="RESTRICT"), nullable=False)
    invoice_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("invoices.invoice_id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    gross_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    consumed_halalas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fee_halalas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    subtotal_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    vat_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    amount_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    provider_refund_id: Mapped[Optional[str]] = mapped_column(String(100))
    failure_reason: Mapped[Optional[str]] = mapped_column(Text)
    requested_by: Mapped[str] = mapped_column(String(254), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class CreditNote(Base):
    __tablename__ = "credit_notes"

    credit_note_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False)
    refund_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("refunds.refund_id", ondelete="RESTRICT"), nullable=False, unique=True)
    original_invoice_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("invoices.invoice_id", ondelete="RESTRICT"), nullable=False)
    credit_note_number: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    subtotal_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    vat_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    total_halalas: Mapped[int] = mapped_column(Integer, nullable=False)
    vat_rate_bp: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False, default="SAR")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    seller: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    buyer: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class TrialIdentity(Base):
    __tablename__ = "trial_identities"
    __table_args__ = (UniqueConstraint("kind", "value_hash", name="uq_trial_identity"),)

    identity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False)
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    value_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class EInvoiceUnit(Base):
    """The issuing unit (EGS): ICV counter + chain head + encrypted keys. System-context only (RLS)."""
    __tablename__ = "einvoice_units"
    __table_args__ = (UniqueConstraint("env", "name", name="uq_einvoice_unit_name"),)

    unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    env: Mapped[str] = mapped_column(String(12), nullable=False, default="sandbox")
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="new")
    vat_number: Mapped[str] = mapped_column(String(15), nullable=False)
    icv_counter: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    last_hash: Mapped[str] = mapped_column(Text, nullable=False)
    private_key_enc: Mapped[Optional[str]] = mapped_column(Text)
    certificate_b64: Mapped[Optional[str]] = mapped_column(Text)
    secret_enc: Mapped[Optional[str]] = mapped_column(Text)
    compliance_request_id: Mapped[Optional[str]] = mapped_column(String(64))
    csr_pem: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class EInvoiceDocument(Base):
    __tablename__ = "einvoice_documents"
    __table_args__ = (UniqueConstraint("unit_id", "icv", name="uq_einvoice_unit_icv"),)

    doc_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False)
    unit_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("einvoice_units.unit_id", ondelete="RESTRICT"), nullable=False)
    invoice_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("invoices.invoice_id", ondelete="RESTRICT"), unique=True)
    credit_note_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("credit_notes.credit_note_id", ondelete="RESTRICT"), unique=True)
    doc_number: Mapped[str] = mapped_column(String(40), nullable=False)
    type_code: Mapped[str] = mapped_column(String(3), nullable=False)
    subtype: Mapped[str] = mapped_column(String(7), nullable=False)
    uuid: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False, unique=True)
    icv: Mapped[int] = mapped_column(BigInteger, nullable=False)
    pih: Mapped[str] = mapped_column(Text, nullable=False)
    invoice_hash: Mapped[str] = mapped_column(Text, nullable=False)
    xml: Mapped[str] = mapped_column(Text, nullable=False)
    qr: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[Optional[str]] = mapped_column(Text)
    zatca_response: Mapped[Optional[dict]] = mapped_column(JSONB)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class DataDeletionRequest(Base):
    """A Meta "Data Deletion Request Callback" we received. The Facebook user id is stored only as a hash."""
    __tablename__ = "data_deletion_requests"

    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    confirmation_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    source: Mapped[str] = mapped_column(String(12), nullable=False, default="meta")
    fb_user_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="received")
    tenants_affected: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class PaymentEvent(Base):
    """Every provider webhook delivery, keyed for idempotency (provider + event_key)."""
    __tablename__ = "payment_events"
    __table_args__ = (UniqueConstraint("provider", "event_key", name="uq_payment_events_provider_key"),)

    event_pk: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(20), nullable=False)
    event_key: Mapped[str] = mapped_column(String(120), nullable=False)
    tenant_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"))
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    outcome: Mapped[str] = mapped_column(String(30), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class UsageCounter(Base):
    __tablename__ = "usage_counters"

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), primary_key=True,
                                                 comment="RLS partition key — must match app.current_tenant_id")
    period: Mapped[str] = mapped_column(String(7), primary_key=True)
    ai_messages: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    media_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    image_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    alerted_80_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    alerted_100_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# ══════════════════════════════════════════════════════════════════════════════
# Launch gaps (migration 0027): team invitations, notifications — tenant RLS
# ══════════════════════════════════════════════════════════════════════════════

class TeamInvitation(Base):
    __tablename__ = "team_invitations"

    invitation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False,
                                                 comment="RLS partition key — must match app.current_tenant_id")
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    invited_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending")
    clerk_invitation_id: Mapped[Optional[str]] = mapped_column(String(100))
    delivery: Mapped[Optional[str]] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Notification(Base):
    __tablename__ = "notifications"

    notification_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False,
                                                 comment="RLS partition key — must match app.current_tenant_id")
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenant_users.user_id", ondelete="CASCADE"), nullable=False)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[Optional[str]] = mapped_column(Text)
    link: Mapped[Optional[str]] = mapped_column(String(300))
    dedupe_key: Mapped[Optional[str]] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class NotificationPref(Base):
    __tablename__ = "notification_prefs"

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="RESTRICT"), nullable=False,
                                                 comment="RLS partition key — must match app.current_tenant_id")
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenant_users.user_id", ondelete="CASCADE"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), primary_key=True)
    in_app: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    email: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# ══════════════════════════════════════════════════════════════════════════════
# Developers v1 (night 2 #5): read-only API keys + outgoing signed webhooks
# ══════════════════════════════════════════════════════════════════════════════
class ApiKey(Base, TenantScopedMixin):
    """A read-only API key. Only the SHA-256 of the key is stored; the key is shown once at creation."""
    __tablename__ = "api_keys"

    key_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class ApiUsageLog(Base, TenantScopedMixin):
    __tablename__ = "api_usage_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False)
    key_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("api_keys.key_id", ondelete="CASCADE"), nullable=False)
    method: Mapped[str] = mapped_column(String(8), nullable=False)
    path: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WebhookEndpoint(Base, TenantScopedMixin):
    __tablename__ = "webhook_endpoints"

    endpoint_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False)
    url: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(120))
    secret_enc: Mapped[str] = mapped_column(Text, nullable=False)
    events: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    disabled_reason: Mapped[Optional[str]] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class WebhookDelivery(Base, TenantScopedMixin):
    __tablename__ = "webhook_deliveries"

    delivery_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False)
    endpoint_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("webhook_endpoints.endpoint_id", ondelete="CASCADE"), nullable=False)
    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_attempt_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_status_code: Mapped[Optional[int]] = mapped_column(Integer)
    last_error: Mapped[Optional[str]] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


# ════════════════════════════════════════════════════════
# Sales closing (migration 0036): deals pipeline + follow-up tasks
# ════════════════════════════════════════════════════════
DEAL_STAGES = ("new", "qualified", "viewing", "negotiation", "won", "lost")
OPEN_STAGES = ("new", "qualified", "viewing", "negotiation")
LOST_REASONS = ("price", "no_response", "competitor", "financing", "not_interested", "other")


class Deal(Base, TenantScopedMixin):
    """One sales opportunity for one customer. At most ONE open deal per customer (partial unique index). Tenant RLS."""
    __tablename__ = "deals"

    deal_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("customers.customer_id", ondelete="CASCADE"), nullable=False)
    conversation_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("conversations.conversation_id", ondelete="SET NULL"), nullable=True)
    listing_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("property_listings.listing_id", ondelete="SET NULL"), nullable=True)
    stage: Mapped[str] = mapped_column(String(12), nullable=False, default="new", server_default="new")
    reached_stage: Mapped[str] = mapped_column(String(12), nullable=False, default="new", server_default="new")
    lead_label: Mapped[Optional[str]] = mapped_column(String(5), nullable=True)
    score: Mapped[int] = mapped_column(nullable=False, default=0, server_default="0")
    assigned_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("tenant_users.user_id", ondelete="SET NULL"), nullable=True)
    value_sar: Mapped[Optional[float]] = mapped_column(Numeric(14, 2), nullable=True)
    offer_sar: Mapped[Optional[float]] = mapped_column(Numeric(14, 2), nullable=True)
    lost_reason: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    lost_note: Mapped[Optional[str]] = mapped_column(String(300), nullable=True)
    source_channel: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    stage_changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class FollowupTask(Base, TenantScopedMixin):
    """A scheduled automatic follow-up message (step 1/2/3) for a conversation that went quiet. Cancelled the moment the customer writes, opts out, a human takes over or the deal closes."""
    __tablename__ = "followup_tasks"

    task_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, index=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("customers.customer_id", ondelete="CASCADE"), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("conversations.conversation_id", ondelete="CASCADE"), nullable=False)
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    step: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending", server_default="pending")
    reason: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ChannelConnectionRequest(Base, TenantScopedMixin):
    """An office asked OmniFlow staff to connect a channel for it ("اطلب الربط"), used while self-service linking is not available (Meta app not reviewed yet).

    One OPEN (`pending`) request per tenant + channel (partial unique index). Staff close it from the admin panel, which for WhatsApp also stores the
    number on the tenant. Tenant RLS; the staff panel reads across tenants with a system session."""
    __tablename__ = "channel_connection_requests"

    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(12), nullable=False)                      # whatsapp | instagram | messenger
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="pending", server_default="pending")   # pending | completed | rejected | cancelled
    contact_phone: Mapped[str] = mapped_column(String(30), nullable=False)                # the business number (WhatsApp) / a number we can call
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)                # the business name as customers should see it
    preferred_time: Mapped[str] = mapped_column(String(120), nullable=False)              # free text: "after 4 pm", "mornings"
    notes: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    requested_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    requested_by_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    admin_note: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    handled_by_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class TelegramConnection(Base):
    """One Telegram bot per office (migration 0042). The bot token and the webhook secret are stored encrypted (encrypt_secret) and are never logged.
    `connection_id` is the opaque id in the public webhook URL (/webhooks/telegram/{connection_id}); the webhook is authenticated by the secret header, not by the URL.
    Tenant RLS; the webhook and the dispatcher read it with a system session."""
    __tablename__ = "telegram_connections"

    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, unique=True)
    bot_token_enc: Mapped[str] = mapped_column(Text, nullable=False)
    webhook_secret_enc: Mapped[str] = mapped_column(Text, nullable=False)
    bot_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    bot_username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class YoutubeConnection(Base):
    """The office's own YouTube channel (migration 0043). Refresh and access tokens are Fernet-encrypted (encrypt_secret), never logged, never returned by an API.
    status: active | needs_renewal (Google refused the refresh token: revoked / expired; polling stops until the office reconnects). Tenant RLS; the poller reads it with a system session."""
    __tablename__ = "youtube_connections"

    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, unique=True)
    channel_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    channel_title: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    refresh_token_enc: Mapped[str] = mapped_column(Text, nullable=False)
    access_token_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    access_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active", server_default="active")
    last_polled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class TiktokConnection(Base):
    """The office's TikTok business account (migration 0044). Tokens are Fernet-encrypted, never logged, never returned. status: active | needs_renewal. Tenant RLS; the webhook and the dispatcher read it with a system session."""
    __tablename__ = "tiktok_connections"

    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, unique=True)
    account_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)          # TikTok open_id
    account_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    refresh_token_enc: Mapped[str] = mapped_column(Text, nullable=False)
    access_token_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    access_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class XConnection(Base):
    """The office's X account (migration 0045). Same shape as TiktokConnection plus the hard monthly cost cap (halalas) and the DM poll watermark. Tenant RLS."""
    __tablename__ = "x_connections"

    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, unique=True)
    account_id: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    account_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    refresh_token_enc: Mapped[str] = mapped_column(Text, nullable=False)
    access_token_enc: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    access_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active", server_default="active")
    since_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    monthly_cap_halalas: Mapped[int] = mapped_column(Integer, nullable=False, default=2000, server_default="2000")
    spent_halalas: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    spent_month: Mapped[Optional[str]] = mapped_column(String(7), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


class SmsConnection(Base):
    """The office's SMS provider account (migration 0046): account sid (public id), Fernet-encrypted auth token, the office's own sender ID (EMPTY until it sets one: cannot send), the hard monthly cost cap. Tenant RLS."""
    __tablename__ = "sms_connections"

    connection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, unique=True)
    account_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    account_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    auth_token_enc: Mapped[str] = mapped_column(Text, nullable=False)
    sender_id: Mapped[str] = mapped_column(String(32), nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active", server_default="active")
    monthly_cap_halalas: Mapped[int] = mapped_column(Integer, nullable=False, default=2000, server_default="2000")
    spent_halalas: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    spent_month: Mapped[Optional[str]] = mapped_column(String(7), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)


# ══════════════════════════════════════════════════════════════════════════════
# Consultation pack (migration 0041) — tenant RLS
# ══════════════════════════════════════════════════════════════════════════════

class ApprovedReply(Base):
    """A client-approved reply, sent verbatim. An edit is a new draft version under the same reply_key."""
    __tablename__ = "approved_replies"
    __table_args__ = (UniqueConstraint("tenant_id", "reply_key", "version", name="uq_approved_replies_version"),)

    reply_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, index=True)
    persona_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("personas.persona_id", ondelete="CASCADE"), nullable=False)
    reply_key: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    topic: Mapped[str] = mapped_column(String(80), nullable=False)
    stage: Mapped[str] = mapped_column(String(16), nullable=False, comment="first_contact | answer")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    text_ar: Mapped[str] = mapped_column(Text, nullable=False)
    professional_name: Mapped[Optional[str]] = mapped_column(String(120))
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    approved_by: Mapped[Optional[str]] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="draft", comment="draft | approved | retired")
    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ConsultationReference(Base):
    """Search aid only (bank / insurer / document type), each row with its source and verification date."""
    __tablename__ = "consultation_references"

    reference_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, index=True)
    bank_name: Mapped[str] = mapped_column(String(500), nullable=False)
    insurer_name: Mapped[str] = mapped_column(String(500), nullable=False)
    document_type: Mapped[str] = mapped_column(String(500), nullable=False)
    information_source: Mapped[str] = mapped_column(String(500), nullable=False)
    verified_at: Mapped[date] = mapped_column(Date, nullable=False)
    added_by: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class ConsultationSettings(Base):
    """What the client has not told us yet: all empty until staff fill it in. Also the style go-live approval."""
    __tablename__ = "consultation_settings"

    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), primary_key=True)
    handoff_destination: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    handoff_channel: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    handoff_email: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    client_channel: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    voice_sample_url: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    voice_consent_note: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    style_source_note: Mapped[str] = mapped_column(String(500), nullable=False, default="", server_default="")
    style_approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    style_approved_by: Mapped[Optional[str]] = mapped_column(String(255))


class ConsultationLesson(Base):
    """One handoff and the person's answer: a candidate lesson. Only a staff review turns it into a (draft) reply."""
    __tablename__ = "consultation_lessons"

    lesson_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False, index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("conversations.conversation_id", ondelete="CASCADE"), nullable=False)
    package: Mapped[dict] = mapped_column(JSONB, nullable=False)
    human_reply: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending", comment="pending | approved | rejected")
    reviewed_by: Mapped[Optional[str]] = mapped_column(String(255))
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reply_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("approved_replies.reply_id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class HandoffDelivery(Base):
    """One staff notification for a handoff (WhatsApp / Telegram / email), retried until sent, acknowledged when a person answers, reminded once. Tenant RLS."""
    __tablename__ = "handoff_deliveries"

    delivery_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False)
    conversation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("conversations.conversation_id", ondelete="CASCADE"), nullable=False)
    channel: Mapped[str] = mapped_column(String(12), nullable=False)
    destination: Mapped[str] = mapped_column(String(254), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    status: Mapped[str] = mapped_column(String(10), nullable=False, default="pending", server_default="pending", comment="pending | sent | failed | acked")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_error: Mapped[Optional[str]] = mapped_column(String(60))
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reminder_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class InboundEvent(Base):
    """Durable inbox: a customer message is committed here before the webhook answers 200 (services/inbox.py). Tenant RLS."""
    __tablename__ = "inbound_events"
    __table_args__ = (UniqueConstraint("channel", "connection_key", "provider_message_id", name="uq_inbound_events_provider"),
                      Index("ix_inbound_events_status", "status", "updated_at"))

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("tenants.tenant_id", ondelete="CASCADE"), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    connection_key: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_message_id: Mapped[str] = mapped_column(String(256), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[Optional[dict]] = mapped_column(JSONB)
    state: Mapped[Optional[dict]] = mapped_column(JSONB)
    sender_ref: Mapped[Optional[str]] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(12), nullable=False, default="received", server_default="received", comment="received | processing | done | dead")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    last_error: Mapped[Optional[str]] = mapped_column(String(80))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
