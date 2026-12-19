"""Database models using SQLAlchemy 2.0."""

import enum
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base


def utc_now():
    """Get current time as timezone-aware UTC."""
    return datetime.now(UTC)


Base = declarative_base()


class ReadableIdCounter(Base):
    """Transactional reservations for CityCycle readable IDs."""

    __tablename__ = "readable_id_counters"
    prefix = Column(String(10), primary_key=True)
    last_value = Column(BigInteger, nullable=False)


class IncidentStatusEnum(str, enum.Enum):
    """Incident status enumeration."""

    RECEIVED = "received"
    TRIAGED = "triaged"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


class SeverityEnum(str, enum.Enum):
    """Severity enumeration."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class WorkOrderStatusEnum(str, enum.Enum):
    """Work order status enumeration."""

    OPEN = "open"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    DONE = "done"


class Profile(Base):
    """Citizen or staff profile."""

    __tablename__ = "profiles"

    id = Column(String(50), primary_key=True)  # FTC-1042, etc. or UUID for staff
    phone = Column(String(20), unique=True, nullable=True)  # +20...
    name = Column(String(255), nullable=True)
    role = Column(String(20), default="citizen")  # citizen, staff, admin
    governorate = Column(String(100), nullable=True)
    district = Column(String(100), nullable=True)
    prefs = Column(JSON, default={})
    created_at = Column(DateTime, default=utc_now)


class Department(Base):
    """Department managing incidents/work orders."""

    __tablename__ = "departments"

    id = Column(String(100), primary_key=True)
    name_ar = Column(String(255), nullable=False)
    external_hotline = Column(String(20), nullable=True)
    district = Column(String(100), nullable=True)


class Category(Base):
    """Incident category."""

    __tablename__ = "categories"

    id = Column(String(50), primary_key=True)  # pothole, open_manhole, etc.
    label_ar = Column(String(255), nullable=False)
    danger = Column(Boolean, default=False)
    default_severity = Column(String(20), default="low")
    department_id = Column(String(100), ForeignKey("departments.id"), nullable=True)
    target_days = Column(Integer, default=5)
    estimated_cost_egp = Column(Integer, default=1000)


class Incident(Base):
    """Incident (citizen report, aggregated)."""

    __tablename__ = "incidents"

    id = Column(String(50), primary_key=True)  # INC-501, etc.
    category_id = Column(String(50), ForeignKey("categories.id"), nullable=False)
    title = Column(String(500), nullable=False)
    severity = Column(Enum(SeverityEnum), default=SeverityEnum.MEDIUM)
    status = Column(Enum(IncidentStatusEnum), default=IncidentStatusEnum.RECEIVED)
    department_id = Column(String(100), ForeignKey("departments.id"), nullable=True)
    estimated_cost_egp = Column(Integer, default=1000)
    priority_score = Column(Integer, default=0)
    priority_factors = Column(JSON, default=[])  # List of {key, label, points, max}
    followers_count = Column(Integer, default=0)
    # Location: lat/lng as floats
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    address = Column(String(500), nullable=False)
    landmark = Column(String(255), nullable=True)
    sensitive_place = Column(String(255), nullable=True)
    area_underserved = Column(Boolean, default=False)
    work_order_id = Column(String(50), nullable=True)
    eta = Column(String(255), nullable=True)
    last_reviewed_by = Column(String(255), nullable=True)  # I1: staff who confirmed triage
    last_reviewed_at = Column(DateTime, nullable=True)  # I1: when triage was confirmed
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)

    # Indexes for common queries
    __table_args__ = (
        Index("idx_incident_status_category", "status", "category_id"),
        Index("idx_incident_lat_lng", "lat", "lng"),
        Index("idx_incident_created_at", "created_at"),
    )


class Report(Base):
    """Citizen report linked to an incident."""

    __tablename__ = "reports"

    id = Column(String(50), primary_key=True)  # FTC-1042, etc.
    reporter_id = Column(String(50), ForeignKey("profiles.id"), nullable=False)
    incident_id = Column(String(50), ForeignKey("incidents.id"), nullable=False)
    category_id = Column(String(50), ForeignKey("categories.id"), nullable=False)
    description = Column(Text, nullable=True)
    photo_paths = Column(JSON, default=[])  # List of strings (S3 paths)
    voice_note_path = Column(String(500), nullable=True)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    address = Column(String(500), nullable=False)
    landmark = Column(String(255), nullable=True)
    anonymous = Column(Boolean, default=False)
    blur_faces = Column(Boolean, default=False)
    severity_suggested = Column(String(20), nullable=True)
    source = Column(String(20), default="app")  # I1: "app" or "web"
    created_at = Column(DateTime, default=utc_now)


class IncidentFollower(Base):
    """Track who follows an incident."""

    __tablename__ = "incident_followers"

    incident_id = Column(String(50), ForeignKey("incidents.id"), primary_key=True)
    user_id = Column(String(50), ForeignKey("profiles.id"), primary_key=True)
    created_at = Column(DateTime, default=utc_now)


class ServiceRequest(Base):
    """Service request (bulky waste, tree maintenance, etc.)."""

    __tablename__ = "service_requests"

    id = Column(String(50), primary_key=True)  # SRV-2001, etc.
    citizen_id = Column(String(50), ForeignKey("profiles.id"), nullable=False)
    service_type = Column(String(50), nullable=False)  # bulky_waste, tree_maintenance
    details = Column(JSON, nullable=False)  # {items, day, slot, payment, note}
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    address = Column(String(500), nullable=False)
    landmark = Column(String(255), nullable=True)
    status = Column(Enum(IncidentStatusEnum), default=IncidentStatusEnum.RECEIVED)
    paid = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utc_now)


class WorkOrder(Base):
    """Work order assigned to a department/team."""

    __tablename__ = "work_orders"

    id = Column(String(50), primary_key=True)  # WO-318, etc.
    incident_id = Column(String(50), ForeignKey("incidents.id"), nullable=True)
    service_request_id = Column(String(50), ForeignKey("service_requests.id"), nullable=True)
    department_id = Column(String(100), ForeignKey("departments.id"), nullable=False)
    team = Column(String(255), nullable=True)
    team_size = Column(Integer, nullable=True)
    supervisor = Column(String(255), nullable=True)
    status = Column(Enum(WorkOrderStatusEnum), default=WorkOrderStatusEnum.OPEN)
    due_at = Column(DateTime, nullable=True)
    estimated_cost_egp = Column(Integer, nullable=True)
    tasks = Column(JSON, default=[])  # List of {label, done}
    created_at = Column(DateTime, default=utc_now)
    updated_at = Column(DateTime, default=utc_now, onupdate=utc_now)
    resolved_at = Column(DateTime, nullable=True)


class ActivityLog(Base):
    """Log of status changes and actions."""

    __tablename__ = "activity_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    entity_type = Column(String(50), nullable=False)  # incident, service_request, work_order
    entity_id = Column(String(50), nullable=False)
    status = Column(String(50), nullable=True)
    note = Column(Text, nullable=True)
    actor = Column(String(255), nullable=False)
    kind = Column(String(50), default="status_change")
    at = Column(DateTime, default=datetime.utcnow)

    __table_args__ = (
        Index("idx_activity_entity", "entity_type", "entity_id"),
        Index("idx_activity_at", "at"),
    )


class StaffAccount(Base):
    """Staff login credentials."""

    __tablename__ = "staff_accounts"

    profile_id = Column(String(50), ForeignKey("profiles.id"), primary_key=True)
    email = Column(String(255), unique=True, nullable=False)
    password_hash = Column(String(255), nullable=False)
    department_id = Column(String(100), ForeignKey("departments.id"), nullable=True)


class AISuggestion(Base):
    """AI suggestions and transcriptions."""

    __tablename__ = "ai_suggestions"

    id = Column(String(50), primary_key=True)
    report_id = Column(String(50), ForeignKey("reports.id"), nullable=True)
    kind = Column(String(50), nullable=False)  # triage, transcript, insight
    payload = Column(JSON, nullable=False)
    model = Column(String(100), nullable=True)
    latency_ms = Column(Integer, nullable=True)
    accepted = Column(Boolean, nullable=True)
    created_at = Column(DateTime, default=utc_now)


class BudgetPlan(Base):
    """Saved budget plan."""

    __tablename__ = "budget_plans"

    id = Column(String(50), primary_key=True)
    budget_egp = Column(Integer, nullable=False)
    selected = Column(JSON, nullable=False)  # List of incident IDs
    skipped = Column(JSON, nullable=False)
    total_cost = Column(Integer, nullable=False)
    remaining = Column(Integer, nullable=False)
    created_at = Column(DateTime, default=utc_now)


class SmartBin(Base):
    """Registered bin device and its latest acknowledged telemetry."""

    __tablename__ = "smart_bins"

    id = Column(String(64), primary_key=True)
    name = Column(String(255), nullable=False)
    district = Column(String(100), nullable=False, default="القاهرة")
    department_id = Column(String(100), ForeignKey("departments.id"), nullable=True)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    device_key_hash = Column(String(64), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    is_simulated = Column(Boolean, nullable=False, default=False)
    full_pct = Column(Float, nullable=False, default=80)
    heat_c = Column(Float, nullable=False, default=60)
    interval_min = Column(Integer, nullable=False, default=30)
    last_seq = Column(BigInteger, nullable=False, default=0)
    fill_pct = Column(Float, nullable=True)
    temp_c = Column(Float, nullable=True)
    battery_v = Column(Float, nullable=True)
    is_full = Column(Boolean, nullable=False, default=False)
    is_hot = Column(Boolean, nullable=False, default=False)
    last_seen_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)


class BinReading(Base):
    """Immutable telemetry reading, unique per device sequence."""

    __tablename__ = "bin_readings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    bin_id = Column(String(64), ForeignKey("smart_bins.id"), nullable=False)
    seq = Column(BigInteger, nullable=False)
    recorded_at = Column(DateTime, nullable=False)
    received_at = Column(DateTime, nullable=False, default=utc_now)
    fill_pct = Column(Float, nullable=False)
    distance_cm = Column(Float, nullable=True)
    temp_c = Column(Float, nullable=True)
    battery_v = Column(Float, nullable=True)
    rssi = Column(Integer, nullable=True)
    firmware = Column(String(40), nullable=True)
    device_at = Column(DateTime, nullable=True)
    clock_unsynced = Column(Boolean, nullable=True, default=None)
    is_full = Column(Boolean, nullable=False, default=False)
    is_hot = Column(Boolean, nullable=False, default=False)

    __table_args__ = (
        UniqueConstraint("bin_id", "seq", name="uq_bin_reading_sequence"),
        Index("idx_bin_reading_received", "bin_id", "received_at"),
    )


# --------------------------------------------------------------------------- CityCycle (recycling)
class MaterialPriceRow(Base):
    """District price list. A NULL price means the district has not set one yet."""

    __tablename__ = "material_prices"

    district = Column(String(100), primary_key=True)
    material_id = Column(String(30), primary_key=True)
    price_egp_per_kg = Column(Float, nullable=True)
    updated_at = Column(DateTime, nullable=False, default=utc_now)


class Collector(Base):
    """A citizen's collector profile. Verification is staff-controlled; one profile per user."""

    __tablename__ = "collectors"

    id = Column(String(50), primary_key=True)  # COL-1
    profile_id = Column(String(50), ForeignKey("profiles.id"), nullable=False, unique=True)
    name = Column(String(255), nullable=False)
    district = Column(String(100), nullable=False)
    status = Column(String(20), nullable=False, default="pending")  # pending, verified, suspended
    materials = Column(JSON, nullable=False, default=[])
    vehicle = Column(String(255), nullable=True)
    review_note = Column(Text, nullable=True)
    joined_at = Column(DateTime, nullable=False, default=utc_now)


class RecyclingPickup(Base):
    """A household's request to have recyclables collected (id RCY-3001)."""

    __tablename__ = "recycling_pickups"

    id = Column(String(50), primary_key=True)
    citizen_id = Column(String(50), ForeignKey("profiles.id"), nullable=False)
    items = Column(JSON, nullable=False)  # [{materialId, estimatedKg}]
    photo_paths = Column(JSON, default=[])
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    address = Column(String(500), nullable=False)
    landmark = Column(String(255), nullable=True)
    district = Column(String(100), nullable=False)
    day = Column(String(10), nullable=False)
    slot = Column(String(20), nullable=False)
    mode = Column(String(10), nullable=False)  # free, paid
    note = Column(Text, nullable=True)
    estimated_value_egp = Column(Float, nullable=True)
    status = Column(String(20), nullable=False, default="requested")
    collector_id = Column(String(50), ForeignKey("collectors.id"), nullable=True)
    accepted_at = Column(DateTime, nullable=True)
    paid_to_household_egp = Column(Float, nullable=True)
    collector_finished_at = Column(DateTime, nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index("idx_pickup_citizen", "citizen_id", "created_at"),
        Index("idx_pickup_status", "status", "created_at"),
        Index("idx_pickup_collector", "collector_id"),
    )


class Weighing(Base):
    """Weighings are the source of truth for kg and EGP; unique per (pickup, app clientId)."""

    __tablename__ = "recycling_weighings"

    id = Column(String(50), primary_key=True)  # WGH-1
    pickup_id = Column(String(50), ForeignKey("recycling_pickups.id"), nullable=False)
    collector_id = Column(String(50), ForeignKey("collectors.id"), nullable=False)
    material_id = Column(String(30), nullable=False)
    kg = Column(Float, nullable=False)
    source = Column(String(20), nullable=False)
    scale_id = Column(String(100), nullable=True)
    price_egp_per_kg = Column(Float, nullable=True)
    value_egp = Column(Float, nullable=True)
    client_id = Column(String(100), nullable=False)
    at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        UniqueConstraint("pickup_id", "client_id", name="uq_weighing_client"),
        Index("idx_weighing_pickup", "pickup_id"),
        Index("idx_weighing_collector_at", "collector_id", "at"),
    )


class BinReport(Base):
    """A citizen's "this bin is full" report and the FixFirst incident it created or joined."""

    __tablename__ = "bin_reports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    bin_id = Column(String(64), ForeignKey("smart_bins.id"), nullable=False)
    incident_id = Column(String(50), ForeignKey("incidents.id"), nullable=False)
    reporter_id = Column(String(50), ForeignKey("profiles.id"), nullable=False)
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (Index("idx_bin_report_bin", "bin_id", "created_at"),)


class HubWeighing(Base):
    """Weighing sent by a hub scale (device auth), unique per hub sequence."""

    __tablename__ = "hub_weighings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    hub_id = Column(String(64), ForeignKey("smart_bins.id"), nullable=False)
    seq = Column(BigInteger, nullable=False)
    recorded_at = Column(DateTime, nullable=False)
    received_at = Column(DateTime, nullable=False, default=utc_now)
    material_id = Column(String(30), nullable=False)
    kg = Column(Float, nullable=False)
    pickup_id = Column(String(50), ForeignKey("recycling_pickups.id"), nullable=True)

    __table_args__ = (UniqueConstraint("hub_id", "seq", name="uq_hub_weighing_sequence"),)


class IdempotencyKey(Base):
    """``Idempotency-Key`` header values already used by a user for a create endpoint."""

    __tablename__ = "idempotency_keys"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(50), nullable=False)
    scope = Column(String(30), nullable=False)  # report, recycling_pickup
    key = Column(String(100), nullable=False)
    resource_id = Column(String(50), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (UniqueConstraint("user_id", "scope", "key", name="uq_idempotency_user_scope_key"),)


class OTPChallenge(Base):
    """A provider-accepted OTP generation; raw phone and code are never stored here."""

    __tablename__ = "otp_challenges"
    id = Column(String(36), primary_key=True)
    phone_hash = Column(String(64), nullable=False, index=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    expires_at = Column(DateTime, nullable=False)
    consumed_at = Column(DateTime, nullable=True)


class OTPThrottle(Base):
    """Per normalized-phone rate windows for OTP starts and checks."""

    __tablename__ = "otp_throttles"
    phone_hash = Column(String(64), primary_key=True)
    window_started_at = Column(DateTime, nullable=False)
    starts = Column(Integer, nullable=False, default=0)
    checks = Column(Integer, nullable=False, default=0)


class Notification(Base):
    """Generic, caller-scoped update for an incident or pickup status transition."""

    __tablename__ = "notifications"
    id = Column(String(36), primary_key=True)
    recipient_id = Column(String(50), ForeignKey("profiles.id"), nullable=False, index=True)
    kind = Column(String(30), nullable=False)
    title = Column(String(255), nullable=False)
    body = Column(Text, nullable=False)
    data = Column(JSON, nullable=False)
    event_key = Column(String(255), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    read_at = Column(DateTime, nullable=True)

    __table_args__ = (UniqueConstraint("event_key", "recipient_id", name="uq_notification_event_recipient"),)


class PushToken(Base):
    """A private Expo device token explicitly registered by its current owner."""

    __tablename__ = "push_tokens"
    id = Column(String(36), primary_key=True)
    user_id = Column(String(50), ForeignKey("profiles.id"), nullable=False, index=True)
    token = Column(String(256), nullable=False, unique=True)
    platform = Column(String(10), nullable=False)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class PushDelivery(Base):
    """Retryable provider delivery state; ticket acceptance is not device delivery."""

    __tablename__ = "push_deliveries"
    id = Column(String(36), primary_key=True)
    notification_id = Column(String(36), ForeignKey("notifications.id"), nullable=False)
    push_token_id = Column(String(36), ForeignKey("push_tokens.id"), nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    ticket_id = Column(String(100), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    receipt_attempts = Column(Integer, nullable=False, default=0)
    next_attempt_at = Column(DateTime, nullable=False, default=utc_now)
    lease_until = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("notification_id", "push_token_id", name="uq_push_delivery_notification_token"),
        Index("idx_push_delivery_pending", "status", "next_attempt_at"),
    )


# --- CityBrain multi-agent planning (see docs/agent-status.md) ---------------------------------


class AgentRun(Base):
    """One bounded CityBrain run (collection plan, scenario, advisory or explanation)."""

    __tablename__ = "agent_runs"

    id = Column(String(40), primary_key=True)  # RUN-<hex>
    actor_id = Column(String(50), nullable=False)
    kind = Column(String(20), nullable=False)  # collection, scenario, advisory, findings, clarification
    intent = Column(String(40), nullable=False)
    status = Column(String(20), nullable=False)  # running, needs_input, ready, degraded, failed
    source = Column(String(10), nullable=False)  # model, mixed, fallback
    reason_code = Column(String(60), nullable=True)
    district = Column(String(100), nullable=True)
    parent_run_id = Column(String(40), nullable=True)
    idempotency_key = Column(String(100), nullable=True)
    request_hash = Column(String(64), nullable=False)
    request = Column(JSON, nullable=False)  # canonical, confirmed request (no personal data)
    result = Column(JSON, nullable=True)  # public response body
    trace = Column(JSON, nullable=False, default=list)  # redacted handoffs, no chain-of-thought
    usage = Column(JSON, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    completed_at = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("actor_id", "idempotency_key", name="uq_agent_run_actor_key"),
        Index("idx_agent_run_created", "created_at"),
    )


class AgentTask(Base):
    """A specialist task inside a run; at most one accepted terminal result."""

    __tablename__ = "agent_tasks"

    id = Column(String(40), primary_key=True)
    run_id = Column(String(40), ForeignKey("agent_runs.id"), nullable=False)
    parent_task_id = Column(String(40), nullable=True)
    role = Column(String(20), nullable=False)  # citybrain, cityops, citycycle, fixfirst
    status = Column(String(20), nullable=False)  # pending, running, completed, needs_input, blocked, failed
    context_version = Column(Integer, nullable=False)
    provenance = Column(String(10), nullable=False)  # model, fallback
    failure_code = Column(String(60), nullable=True)
    result = Column(JSON, nullable=True)
    budget_used = Column(JSON, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    completed_at = Column(DateTime, nullable=True)

    __table_args__ = (Index("idx_agent_task_run", "run_id"),)


class AgentMessage(Base):
    """Structured inter-agent message (routing metadata is server-assigned)."""

    __tablename__ = "agent_messages"

    id = Column(String(40), primary_key=True)
    run_id = Column(String(40), ForeignKey("agent_runs.id"), nullable=False)
    task_id = Column(String(40), nullable=False)
    sender = Column(String(20), nullable=False)
    recipient = Column(String(20), nullable=False)
    message_type = Column(String(20), nullable=False)  # task, result, correction
    context_version = Column(Integer, nullable=False)
    snapshot_fingerprint = Column(String(64), nullable=True)
    evidence_refs = Column(JSON, nullable=False, default=list)
    body = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (Index("idx_agent_message_run", "run_id"),)


class AgentPlan(Base):
    """Immutable collection-plan revision; only status/approval fields change after insert."""

    __tablename__ = "agent_plans"

    id = Column(String(40), primary_key=True)  # PLN-<hex>
    run_id = Column(String(40), ForeignKey("agent_runs.id"), nullable=False)
    lineage_id = Column(String(40), nullable=False)  # first plan id of a replan chain
    revision = Column(Integer, nullable=False)
    parent_plan_id = Column(String(40), nullable=True)
    district = Column(String(100), nullable=False)
    service_date = Column(String(10), nullable=False)
    is_simulation = Column(Boolean, nullable=False, default=False)
    status = Column(String(20), nullable=False)  # draft, approved, rejected, superseded, simulation
    snapshot_fingerprint = Column(String(64), nullable=False)
    snapshot = Column(JSON, nullable=False)  # frozen candidate snapshot (ids, ages, grams, coordinates)
    body = Column(JSON, nullable=False)  # public plan (alternatives, comparison, summary)
    artifact_hashes = Column(JSON, nullable=False)  # {policy: sha256}
    selected_policy = Column(String(30), nullable=True)
    expires_at = Column(DateTime, nullable=False)
    decided_by = Column(String(50), nullable=True)
    decided_at = Column(DateTime, nullable=True)
    decision_key = Column(String(100), nullable=True)
    decision_comment = Column(String(500), nullable=True)
    version = Column(Integer, nullable=False, default=1)  # optimistic concurrency guard
    created_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        UniqueConstraint("lineage_id", "revision", name="uq_agent_plan_revision"),
        Index("idx_agent_plan_district", "district", "status"),
    )


class AgentEvent(Base):
    """Proactive operational event (first source: overdue work orders); one row per episode."""

    __tablename__ = "agent_events"

    id = Column(String(40), primary_key=True)
    event_key = Column(String(200), nullable=False, unique=True)  # source:type:entity:episode
    source = Column(String(40), nullable=False)
    event_type = Column(String(40), nullable=False)
    entity_id = Column(String(50), nullable=False)
    department_id = Column(String(100), nullable=True)
    district = Column(String(100), nullable=True)
    status = Column(String(20), nullable=False)  # open, dismissed, resolved
    synthetic = Column(Boolean, nullable=False, default=False)
    evidence = Column(JSON, nullable=False)
    advisory = Column(JSON, nullable=True)
    run_id = Column(String(40), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
    detected_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now)


class AssistantConversation(Base):
    """Citizen FixFirst conversation: short-term memory bound to its owner, with expiry."""

    __tablename__ = "assistant_conversations"

    id = Column(String(40), primary_key=True)
    owner_id = Column(String(50), ForeignKey("profiles.id"), nullable=False)
    draft_version = Column(Integer, nullable=False, default=0)
    state = Column(JSON, nullable=False)  # confirmed fields, draft, recent turns (bounded)
    submitted_report_id = Column(String(50), nullable=True)
    expires_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (Index("idx_assistant_conversation_owner", "owner_id"),)
