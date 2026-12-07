"""Checks that the database itself enforces the honesty rules."""
import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy import inspect, text

from app.db import init_db, make_engine


def test_database_additive_workspace_migration_preserves_existing_profile(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE user_profile (id INTEGER PRIMARY KEY, full_name VARCHAR(200) NOT NULL DEFAULT '')"))
        conn.execute(text("INSERT INTO user_profile (id, full_name) VALUES (1, 'Legacy profile')"))
    init_db(engine)
    assert "workspace_id" in {col["name"] for col in inspect(engine).get_columns("user_profile")}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT full_name FROM user_profile WHERE id=1")).scalar_one() == "Legacy profile"
    engine.dispose()

from app.models import (
    Company, Draft, Outreach, Person, PersonEmail, SendLog, UserEducation, UserProfile,
)


def make_company(session, **kw):
    c = Company(name=kw.pop("name", "Acme"), **kw)
    session.add(c)
    session.commit()
    return c


def test_verified_company_needs_source_url(session):
    session.add(Company(name="NoSource", data_status="verified", source_url=""))
    with pytest.raises(IntegrityError):
        session.commit()


def test_verified_company_with_source_is_ok(session):
    make_company(session, data_status="verified", source_url="https://example.com/about")


def test_sample_company_needs_no_source(session):
    make_company(session, data_status="sample")


def test_bad_data_status_rejected(session):
    session.add(Company(name="X", data_status="trusted-me-bro", source_url="https://a.b"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_verified_person_needs_source_url(session):
    c = make_company(session)
    session.add(Person(company_id=c.id, full_name="A B", data_status="verified", source_url=None))
    with pytest.raises(IntegrityError):
        session.commit()


def test_person_type_validated(session):
    c = make_company(session)
    session.add(Person(company_id=c.id, full_name="A B", person_type="ceo-of-everything"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_new_email_defaults_to_guessed_and_unverified(session):
    c = make_company(session)
    p = Person(company_id=c.id, full_name="A B")
    session.add(p)
    session.commit()
    e = PersonEmail(person_id=p.id, address="a@acme.com")
    session.add(e)
    session.commit()
    assert (e.origin, e.verification, e.confidence) == ("guessed", "unverified", 0)


def test_foreign_keys_are_enforced(session):
    session.add(Person(company_id=999, full_name="Ghost"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_deleting_company_cascades_to_people_and_emails(session):
    c = make_company(session)
    p = Person(company_id=c.id, full_name="A B", emails=[PersonEmail(address="a@acme.com")])
    session.add(p)
    session.commit()
    session.delete(c)
    session.commit()
    assert session.query(Person).count() == 0
    assert session.query(PersonEmail).count() == 0


def test_outreach_status_vocabulary(session):
    c = make_company(session)
    p = Person(company_id=c.id, full_name="A B")
    u = UserProfile(full_name="Me")
    session.add_all([p, u])
    session.commit()
    session.add(Outreach(profile_id=u.id, person_id=p.id, status="Ghosted"))
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()
    for status in ("Draft", "Sent", "Opened", "Replied", "Follow-up due", "Meeting booked", "No response"):
        o = Outreach(profile_id=u.id, person_id=p.id, status=status)
        session.add(o)
        session.commit()
        session.delete(o)
        session.commit()


def test_one_outreach_row_per_person(session):
    c = make_company(session)
    p = Person(company_id=c.id, full_name="A B")
    u = UserProfile(full_name="Me")
    session.add_all([p, u])
    session.commit()
    session.add_all([Outreach(profile_id=u.id, person_id=p.id), Outreach(profile_id=u.id, person_id=p.id)])
    with pytest.raises(IntegrityError):
        session.commit()


def test_send_log_survives_draft_deletion(session):
    c = make_company(session)
    p = Person(company_id=c.id, full_name="A B")
    u = UserProfile(full_name="Me")
    session.add_all([p, u])
    session.commit()
    d = Draft(profile_id=u.id, person_id=p.id, subject="Hi", body="Hello")
    session.add(d)
    session.commit()
    log = SendLog(draft_id=d.id, intended_recipient="a@acme.com",
                  actual_recipient="me@example.com", outcome="sent")
    session.add(log)
    session.commit()
    session.delete(d)
    session.commit()
    session.refresh(log)
    assert log.draft_id is None and log.actual_recipient == "me@example.com"


def test_profile_children_cascade(session):
    u = UserProfile(full_name="Me", education=[UserEducation(institution="IIT Delhi")])
    session.add(u)
    session.commit()
    session.delete(u)
    session.commit()
    assert session.query(UserEducation).count() == 0

