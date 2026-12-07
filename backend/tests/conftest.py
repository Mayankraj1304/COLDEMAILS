import pytest
from sqlalchemy.orm import Session

from app.db import Base, make_engine


@pytest.fixture()
def session():
    """A fresh in-memory database per test, with foreign keys enforced."""
    from app import models  # noqa: F401  (registers tables)

    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s
    engine.dispose()
