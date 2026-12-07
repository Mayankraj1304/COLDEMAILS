"""Data model for the cold-email tool.

Three groups of tables:
  1. The user's own background   (user_profile and its children)
  2. The startup pool            (companies, people, person_* children)
  3. The outreach workflow       (matches, drafts, outreach, send_log)

Honesty rules enforced by the database itself:
  * A company or person row may only be `verified` if it has a source_url.
    Anything else must be labelled `sample`.
  * An email address is stored with its origin (`found` on a public page, or
    `guessed` from a pattern) and a separate verification result. A new
    address starts as guessed + unverified until a check says otherwise.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Optional

from sqlalchemy import (
    JSON, Boolean, CheckConstraint, Date, DateTime, Float, ForeignKey, Integer,
    String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

# ---------------------------------------------------------------- vocabularies
DATA_STATUSES = ("verified", "sample")
PERSON_TYPES = ("founder", "early_employee", "hiring_manager")
EMAIL_ORIGINS = ("found", "guessed")
EMAIL_VERIFICATIONS = ("unverified", "valid", "invalid", "risky", "unknown")
OUTREACH_STATUSES = (
    "Draft", "Sent", "Opened", "Replied", "Follow-up due", "Meeting booked", "No response",
)
SEND_OUTCOMES = ("sent", "blocked", "failed")


def _in_list(column: str, values: tuple[str, ...]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ===================================================== 1. the user's background
class UserProfile(Base):
    __tablename__ = "user_profile"

    id: Mapped[int] = mapped_column(primary_key=True)
    workspace_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    full_name: Mapped[str] = mapped_column(String(200), default="")
    headline: Mapped[str] = mapped_column(String(300), default="")
    location: Mapped[str] = mapped_column(String(120), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    target_roles: Mapped[list] = mapped_column(JSON, default=list)      # e.g. ["Backend intern"]
    answers: Mapped[dict] = mapped_column(JSON, default=dict)           # short-question answers
    cv_filename: Mapped[str] = mapped_column(String(300), default="")
    cv_text: Mapped[str] = mapped_column(Text, default="")              # raw extracted text
    extraction_method: Mapped[str] = mapped_column(String(30), default="")  # llm | rules | manual
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)     # user pressed "confirm"
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    education: Mapped[list["UserEducation"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan")
    experience: Mapped[list["UserExperience"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan")
    skills: Mapped[list["UserSkill"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan")
    interests: Mapped[list["UserInterest"]] = relationship(
        back_populates="profile", cascade="all, delete-orphan")


class UserEducation(Base):
    __tablename__ = "user_education"

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("user_profile.id", ondelete="CASCADE"))
    institution: Mapped[str] = mapped_column(String(200))
    degree: Mapped[str] = mapped_column(String(200), default="")
    field: Mapped[str] = mapped_column(String(200), default="")
    start_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    end_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    profile: Mapped[UserProfile] = relationship(back_populates="education")


class UserExperience(Base):
    __tablename__ = "user_experience"

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("user_profile.id", ondelete="CASCADE"))
    company: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(200), default="")
    start_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    end_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    description: Mapped[str] = mapped_column(Text, default="")

    profile: Mapped[UserProfile] = relationship(back_populates="experience")


class UserSkill(Base):
    __tablename__ = "user_skills"
    __table_args__ = (UniqueConstraint("profile_id", "skill", name="uq_user_skill"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("user_profile.id", ondelete="CASCADE"))
    skill: Mapped[str] = mapped_column(String(120))

    profile: Mapped[UserProfile] = relationship(back_populates="skills")


class UserInterest(Base):
    __tablename__ = "user_interests"
    __table_args__ = (UniqueConstraint("profile_id", "interest", name="uq_user_interest"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("user_profile.id", ondelete="CASCADE"))
    interest: Mapped[str] = mapped_column(String(120))

    profile: Mapped[UserProfile] = relationship(back_populates="interests")


# ============================================== 2. the startup and founder pool
class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (
        CheckConstraint(_in_list("data_status", DATA_STATUSES), name="ck_company_data_status"),
        CheckConstraint(
            "data_status = 'sample' OR length(trim(coalesce(source_url, ''))) > 0",
            name="ck_company_source_required",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), unique=True)
    sector: Mapped[str] = mapped_column(String(120), default="")
    stage: Mapped[str] = mapped_column(String(60), default="")          # seed / series A / ...
    city: Mapped[str] = mapped_column(String(120), default="")
    website: Mapped[str] = mapped_column(String(300), default="")
    domain: Mapped[str] = mapped_column(String(200), default="")        # used for email patterns
    description: Mapped[str] = mapped_column(Text, default="")
    year_founded: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    source_url: Mapped[str] = mapped_column(String(500), default="")
    data_status: Mapped[str] = mapped_column(String(20), default="sample")
    notes: Mapped[str] = mapped_column(Text, default="")                # flags: what could not be verified

    people: Mapped[list["Person"]] = relationship(
        back_populates="company", cascade="all, delete-orphan")


class Person(Base):
    __tablename__ = "people"
    __table_args__ = (
        CheckConstraint(_in_list("data_status", DATA_STATUSES), name="ck_person_data_status"),
        CheckConstraint(_in_list("person_type", PERSON_TYPES), name="ck_person_type"),
        CheckConstraint(
            "data_status = 'sample' OR length(trim(coalesce(source_url, ''))) > 0",
            name="ck_person_source_required",
        ),
        UniqueConstraint("company_id", "full_name", name="uq_person_company_name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id", ondelete="CASCADE"))
    full_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(200), default="")
    person_type: Mapped[str] = mapped_column(String(30), default="founder")
    bio: Mapped[str] = mapped_column(Text, default="")
    linkedin_url: Mapped[str] = mapped_column(String(500), default="")  # stored as a link only, never scraped
    twitter_url: Mapped[str] = mapped_column(String(500), default="")
    github_url: Mapped[str] = mapped_column(String(500), default="")
    website_url: Mapped[str] = mapped_column(String(500), default="")
    source_url: Mapped[str] = mapped_column(String(500), default="")
    data_status: Mapped[str] = mapped_column(String(20), default="sample")
    notes: Mapped[str] = mapped_column(Text, default="")

    company: Mapped[Company] = relationship(back_populates="people")
    education: Mapped[list["PersonEducation"]] = relationship(
        back_populates="person", cascade="all, delete-orphan")
    experience: Mapped[list["PersonExperience"]] = relationship(
        back_populates="person", cascade="all, delete-orphan")
    emails: Mapped[list["PersonEmail"]] = relationship(
        back_populates="person", cascade="all, delete-orphan")


class PersonEducation(Base):
    __tablename__ = "person_education"

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    institution: Mapped[str] = mapped_column(String(200))
    degree: Mapped[str] = mapped_column(String(200), default="")
    field: Mapped[str] = mapped_column(String(200), default="")
    start_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    end_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    source_url: Mapped[str] = mapped_column(String(500), default="")

    person: Mapped[Person] = relationship(back_populates="education")


class PersonExperience(Base):
    __tablename__ = "person_experience"

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    company: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(200), default="")
    start_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    end_year: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    source_url: Mapped[str] = mapped_column(String(500), default="")

    person: Mapped[Person] = relationship(back_populates="experience")


class PersonEmail(Base):
    """A candidate email for a person. Never presented as real until checked."""
    __tablename__ = "person_emails"
    __table_args__ = (
        CheckConstraint(_in_list("origin", EMAIL_ORIGINS), name="ck_email_origin"),
        CheckConstraint(_in_list("verification", EMAIL_VERIFICATIONS), name="ck_email_verification"),
        UniqueConstraint("person_id", "address", name="uq_person_email"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    address: Mapped[str] = mapped_column(String(320))
    origin: Mapped[str] = mapped_column(String(20), default="guessed")
    origin_source: Mapped[str] = mapped_column(String(500), default="")  # page URL or pattern name
    verification: Mapped[str] = mapped_column(String(20), default="unverified")
    confidence: Mapped[int] = mapped_column(Integer, default=0)          # 0-100
    checks: Mapped[dict] = mapped_column(JSON, default=dict)             # syntax / mx / smtp details
    checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    person: Mapped[Person] = relationship(back_populates="emails")


# ================================================== 3. the outreach workflow
class Match(Base):
    """Ranking result for one (user, person) pair, with the signals behind it."""
    __tablename__ = "matches"
    __table_args__ = (UniqueConstraint("profile_id", "person_id", name="uq_match"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("user_profile.id", ondelete="CASCADE"))
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    total_score: Mapped[float] = mapped_column(Float, default=0.0)
    breakdown: Mapped[dict] = mapped_column(JSON, default=dict)   # {signal: {points, evidence}}
    reason: Mapped[str] = mapped_column(Text, default="")         # one-line "why relevant"
    reason_method: Mapped[str] = mapped_column(String(20), default="")  # llm | template
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Draft(Base):
    __tablename__ = "drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("user_profile.id", ondelete="CASCADE"))
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    subject: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    facts_used: Mapped[list] = mapped_column(JSON, default=list)  # shared facts shown to the user
    generation_method: Mapped[str] = mapped_column(String(20), default="")  # llm | template
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class Outreach(Base):
    __tablename__ = "outreach"
    __table_args__ = (
        CheckConstraint(_in_list("status", OUTREACH_STATUSES), name="ck_outreach_status"),
        UniqueConstraint("profile_id", "person_id", name="uq_outreach"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    profile_id: Mapped[int] = mapped_column(ForeignKey("user_profile.id", ondelete="CASCADE"))
    person_id: Mapped[int] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    draft_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("drafts.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="Draft")
    notes: Mapped[str] = mapped_column(Text, default="")
    follow_up_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    last_contacted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    history: Mapped[list["OutreachHistory"]] = relationship(
        back_populates="outreach", cascade="all, delete-orphan",
        order_by="OutreachHistory.changed_at")


class OutreachHistory(Base):
    __tablename__ = "outreach_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    outreach_id: Mapped[int] = mapped_column(ForeignKey("outreach.id", ondelete="CASCADE"))
    from_status: Mapped[str] = mapped_column(String(30), default="")
    to_status: Mapped[str] = mapped_column(String(30))
    note: Mapped[str] = mapped_column(Text, default="")
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    outreach: Mapped[Outreach] = relationship(back_populates="history")


class SendLog(Base):
    """Audit trail: one row for EVERY send attempt, including blocked ones.
    Deliberately not cascade-deleted with drafts (draft_id is set to NULL instead)."""
    __tablename__ = "send_log"
    __table_args__ = (CheckConstraint(_in_list("outcome", SEND_OUTCOMES), name="ck_send_outcome"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    draft_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("drafts.id", ondelete="SET NULL"), nullable=True)
    intended_recipient: Mapped[str] = mapped_column(String(320), default="")
    actual_recipient: Mapped[str] = mapped_column(String(320), default="")
    test_mode: Mapped[bool] = mapped_column(Boolean, default=True)
    outcome: Mapped[str] = mapped_column(String(20))
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

