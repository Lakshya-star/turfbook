import os
from collections.abc import Generator
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

import app.models  # noqa: F401
from app.config import settings
from app.database import Base, get_db
from app.main import app as fastapi_app
from app.models.user import User
from app.utils.security import create_access_token, hash_password


def _resolve_test_db_url() -> str:
    explicit = os.getenv("TEST_DATABASE_URL")
    if explicit:
        return explicit
    url = make_url(settings.sqlalchemy_database_url)
    return str(url.set(database="turfbook_test"))


TEST_DATABASE_URL = _resolve_test_db_url()
if not make_url(TEST_DATABASE_URL).database.endswith("_test"):
    raise RuntimeError(f"Refusing to run tests on non-test database: {TEST_DATABASE_URL}")

test_engine = create_engine(TEST_DATABASE_URL, pool_pre_ping=True)
TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture(scope="session", autouse=True)
def setup_test_database() -> Generator[None, None, None]:
    """Create all tables, constraints, and partial indexes once per pytest session."""
    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)
    yield
    Base.metadata.drop_all(bind=test_engine)


@pytest.fixture(autouse=True)
def clean_tables() -> Generator[None, None, None]:
    """Ensure every test starts with empty tables in PostgreSQL."""
    yield
    with test_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE refunds, payments, bookings, slots, venues, users "
                "RESTART IDENTITY CASCADE"
            )
        )


def override_get_db() -> Generator[Session, None, None]:
    db = TestSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    db = TestSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    fastapi_app.dependency_overrides[get_db] = override_get_db
    with TestClient(fastapi_app) as test_client:
        yield test_client
    fastapi_app.dependency_overrides.clear()


@pytest.fixture()
def make_user(db_session: Session):
    def _create(name: str, email: str, role: str = "user") -> tuple[User, dict[str, str]]:
        user = User(
            name=name,
            email=email,
            password_hash=hash_password("Password123"),
            role=role,
        )
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)
        token = create_access_token(user_id=user.id, role=user.role)
        return user, {"Authorization": f"Bearer {token}"}

    return _create


@pytest.fixture()
def admin_headers(make_user) -> dict[str, str]:
    _, headers = make_user("Admin", "admin@example.com", role="admin")
    return headers


@pytest.fixture()
def user_headers(make_user) -> dict[str, str]:
    _, headers = make_user("Player One", "player1@example.com", role="user")
    return headers


@pytest.fixture()
def second_user_headers(make_user) -> dict[str, str]:
    _, headers = make_user("Player Two", "player2@example.com", role="user")
    return headers


@pytest.fixture()
def sample_venue_and_slots(client: TestClient, admin_headers: dict[str, str]) -> dict:
    venue_res = client.post(
        "/venues",
        headers=admin_headers,
        json={
            "name": "Apex Turf",
            "sport": "Football",
            "city": "Bengaluru",
            "address": "100ft Road Indiranagar",
            "base_price": 1000,
            "open_time": "06:00",
            "close_time": "23:00",
        },
    )
    assert venue_res.status_code == 201
    venue = venue_res.json()

    future_day = (date.today() + timedelta(days=5)).isoformat()
    slots_res = client.post(
        f"/venues/{venue['id']}/slots/generate",
        headers=admin_headers,
        json={"start_date": future_day, "end_date": future_day},
    )
    assert slots_res.status_code == 201
    return {"venue": venue, "slots": slots_res.json()["slots"], "date": future_day}
