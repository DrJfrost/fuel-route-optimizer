from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.db import OperationalError, connections

pytestmark = pytest.mark.django_db


def test_returns_once_database_is_reachable():
    out = StringIO()
    call_command("wait_for_db", stdout=out)
    assert "Database is available." in out.getvalue()


def test_retries_until_the_database_comes_up(monkeypatch):
    attempts = iter([OperationalError("connection refused\nis the server running?"), None])

    def ensure_connection():
        if (error := next(attempts)) is not None:
            raise error

    monkeypatch.setattr(connections["default"], "ensure_connection", ensure_connection)
    out = StringIO()
    call_command("wait_for_db", interval=0, stdout=out)
    assert "Waiting for the database: connection refused" in out.getvalue()
    assert "Database is available." in out.getvalue()


def test_gives_up_after_timeout(monkeypatch):
    def refuse():
        raise OperationalError("connection refused")

    monkeypatch.setattr(connections["default"], "ensure_connection", refuse)
    with pytest.raises(CommandError, match="still unavailable after 0s"):
        call_command("wait_for_db", timeout=0, interval=0, stdout=StringIO())


def test_configuration_errors_are_not_retried(monkeypatch):
    def misconfigured():
        raise ValueError("bad DATABASE_URL")

    monkeypatch.setattr(connections["default"], "ensure_connection", misconfigured)
    with pytest.raises(ValueError, match="bad DATABASE_URL"):
        call_command("wait_for_db", timeout=60, stdout=StringIO())
