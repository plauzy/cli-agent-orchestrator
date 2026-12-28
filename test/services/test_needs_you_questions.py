"""Worker questions in the ``needs_you_record`` table (issue #1768, step 3).

A terminal that starts waiting for an answer opens a ``worker_question`` row, and the first
recorded status that shows it stopped waiting closes it. All backends record their status changes
through ``database.record_launch_status_event``, so most tests drive that function.
"""

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from cli_agent_orchestrator import constants
from cli_agent_orchestrator.clients import database
from cli_agent_orchestrator.models.terminal import TerminalStatus
from cli_agent_orchestrator.services import (
    event_store,
    needs_you_record,
    settings_service,
    status_monitor,
    terminal_service,
)
from cli_agent_orchestrator.utils.sqlite_connection import closing_transaction

TID = "aaaa1111"
OTHER = "bbbb2222"
WAITING = "waiting_user_answer"
T0 = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)


def _at(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


class _Store:
    def __init__(self, path: Path, settings_file: Path) -> None:
        self.path = path
        self.settings_file = settings_file

    def journal(self, enabled: bool) -> None:
        self.settings_file.write_text(json.dumps({"events": {"enabled": enabled}}))

    def sql(self, statement: str, *args: Any) -> List[tuple]:
        with closing_transaction(sqlite3.connect(str(self.path))) as conn:
            return conn.execute(statement, args).fetchall()

    def rows(self) -> List[tuple]:
        return self.sql(
            "SELECT subject_id, raised_at, closed_at, outcome, closed_via, closed_by "
            "FROM needs_you_record WHERE kind = 'worker_question' ORDER BY id"
        )

    def events(self) -> List[Dict[str, Any]]:
        return [
            {"event": kind, "subject": subject, "item": item, **json.loads(payload)}
            for kind, subject, item, payload in self.sql(
                "SELECT kind, subject_id, correlation_id, payload FROM cao_events "
                "WHERE kind LIKE 'needs_you.%' ORDER BY seq"
            )
        ]


@pytest.fixture
def store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> _Store:
    path = tmp_path / "cao.db"
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    request.addfinalizer(engine.dispose)
    monkeypatch.setattr(constants, "DATABASE_FILE", path)
    monkeypatch.setattr(database, "DATABASE_FILE", path, raising=False)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(event_store, "DATABASE_FILE", path, raising=False)
    settings_file = tmp_path / "settings.json"
    monkeypatch.setattr(settings_service, "SETTINGS_FILE", settings_file)
    monkeypatch.delenv("CAO_EVENTS_ENABLED", raising=False)
    # Sends noted by another test must not label this one's answers.
    monkeypatch.setattr(needs_you_record, "_sends", {}, raising=False)
    handle = _Store(path, settings_file)
    handle.journal(True)
    database.init_db()
    for terminal_id in (TID, OTHER):
        database.create_terminal(terminal_id, "cao-demo", f"w-{terminal_id}", "kiro_cli")
    return handle


def _status(status: str, seconds: int, terminal_id: str = TID) -> None:
    database.record_launch_status_event(terminal_id, status, _at(seconds))


def _drain() -> None:
    status_monitor._status_event_executor().submit(lambda: None).result(timeout=10)


def _iso(seconds: int) -> str:
    return _at(seconds).isoformat()


# --- open and close ---------------------------------------------------------


def test_a_question_opens_one_row_and_an_answer_in_the_terminal_closes_it(store: _Store) -> None:
    _status("processing", 0)
    assert store.rows() == []
    _status(WAITING, 10)
    assert store.rows() == [(TID, _iso(10), None, None, None, None)]
    _status("processing", 70)
    assert store.rows() == [(TID, _iso(10), _iso(70), "answered", "terminal", None)]


@pytest.mark.parametrize("after", ["processing", "idle", "completed"])
def test_every_status_that_shows_the_wait_ended_closes_the_row(store: _Store, after: str) -> None:
    _status(WAITING, 10)
    _status(after, 20)
    assert [row[2:5] for row in store.rows()] == [(_iso(20), "answered", "terminal")]


def test_an_error_ends_the_question_without_counting_as_an_answer(store: _Store) -> None:
    _status(WAITING, 10)
    _status("error", 20)
    assert [row[2:5] for row in store.rows()] == [(_iso(20), "ended", "error")]


def test_unknown_proves_nothing_so_the_question_stays_open(store: _Store) -> None:
    """A restart can read ``unknown`` first; the pane may still show the same prompt."""
    _status(WAITING, 10)
    _status("unknown", 20)
    _status(WAITING, 30)
    assert store.rows() == [(TID, _iso(10), None, None, None, None)]


def test_a_repeated_waiting_reading_keeps_the_first_raise_time(store: _Store) -> None:
    _status(WAITING, 10)
    _status(WAITING, 500)
    assert store.rows() == [(TID, _iso(10), None, None, None, None)]
    assert len(store.events()) == 1


def test_a_second_question_gets_its_own_row(store: _Store) -> None:
    _status(WAITING, 10)
    _status("processing", 20)
    _status(WAITING, 30)
    assert [row[1:4] for row in store.rows()] == [
        (_iso(10), _iso(20), "answered"),
        (_iso(30), None, None),
    ]


def test_terminals_do_not_close_each_others_questions(store: _Store) -> None:
    _status(WAITING, 10)
    _status(WAITING, 11, OTHER)
    _status("processing", 20, OTHER)
    assert [(row[0], row[3]) for row in store.rows()] == [(TID, None), (OTHER, "answered")]


def test_the_row_names_the_current_launch(store: _Store) -> None:
    launch_id = database.create_launch_record(TID, "cao-demo", "kiro_cli", None, None, None, None)
    _status(WAITING, 10)
    assert store.sql("SELECT launch_id FROM needs_you_record") == [(launch_id,)]


def test_an_ended_launch_is_not_the_current_one(store: _Store) -> None:
    database.create_launch_record(TID, "cao-demo", "kiro_cli", None, None, None, None)
    database.finalize_launch_records([TID], "deleted")
    _status(WAITING, 10)
    assert store.sql("SELECT launch_id FROM needs_you_record") == [(None,)]


# --- how the answer came in -------------------------------------------------


def test_input_sent_through_cao_during_the_wait_is_recorded_as_an_answer(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    _status(WAITING, 10)
    monkeypatch.setattr(needs_you_record, "_now", lambda: _at(15))
    with needs_you_record.sending(TID):
        # The agent can react before the send returns, so the note must already be there.
        _status("processing", 16)
    assert [row[2:5] for row in store.rows()] == [(_iso(16), "answered", "answer")]


def test_input_sent_before_the_question_is_not_its_answer(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(needs_you_record, "_now", lambda: _at(5))
    with needs_you_record.sending(TID):
        pass
    _status(WAITING, 10)
    _status("processing", 20)
    assert store.rows()[0][4] == "terminal"


def test_a_failed_send_is_not_an_answer(store: _Store, monkeypatch: pytest.MonkeyPatch) -> None:
    _status(WAITING, 10)
    monkeypatch.setattr(needs_you_record, "_now", lambda: _at(15))
    with pytest.raises(RuntimeError):
        with needs_you_record.sending(TID):
            raise RuntimeError("tmux is gone")
    _status("processing", 20)
    assert store.rows()[0][4] == "terminal"


def test_a_failed_send_keeps_the_note_of_an_earlier_good_one(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    _status(WAITING, 10)
    monkeypatch.setattr(needs_you_record, "_now", lambda: _at(15))
    with needs_you_record.sending(TID):
        pass
    with pytest.raises(RuntimeError):
        with needs_you_record.sending(TID):
            raise RuntimeError("tmux is gone")
    _status("processing", 20)
    assert store.rows()[0][4] == "answer"


@pytest.mark.parametrize(
    "key, via",
    [("Enter", "answer"), ("y", "answer"), ("Escape", "answer"), ("Down", "terminal")]
    + [(key, "terminal") for key in ("Up", "Left", "Right", "Tab", "BTab", "C-u", "C-c", "C-d")],
)
def test_a_key_sent_by_cao_answers_unless_it_moves_the_cursor_or_interrupts(
    store: _Store, monkeypatch: pytest.MonkeyPatch, key: str, via: str
) -> None:
    backend = MagicMock()
    monkeypatch.setattr(terminal_service, "get_backend", lambda: backend)
    monkeypatch.setattr(terminal_service, "status_monitor", MagicMock())
    monkeypatch.setattr(terminal_service, "terminal_input_refusal", lambda *a, **k: None)
    _status(WAITING, 10)
    assert terminal_service.send_special_key(TID, key) is True
    backend.send_special_key.assert_called_once()
    database.record_launch_status_event(TID, "processing")
    assert store.rows()[0][4] == via


def test_text_pasted_by_cao_is_an_answer(store: _Store, monkeypatch: pytest.MonkeyPatch) -> None:
    """MCP ``answer_user_prompt`` and AG-UI paste through ``dispatch_input``, not ``/answer``."""
    seen: List[str] = []

    def send_keys(*args: Any, **kwargs: Any) -> None:
        # The agent moves on while the paste is still being submitted.
        database.record_launch_status_event(TID, "processing")
        seen.append("sent")

    backend = MagicMock()
    backend.send_keys.side_effect = send_keys
    backend.supports_event_inbox.return_value = True
    monkeypatch.setattr(terminal_service, "get_backend", lambda: backend)
    monkeypatch.setattr(terminal_service, "status_monitor", MagicMock())
    monkeypatch.setattr(terminal_service, "terminal_input_refusal", lambda *a, **k: None)
    monkeypatch.setattr(terminal_service.provider_manager, "get_provider", lambda *a, **k: None)
    _status(WAITING, 10)
    terminal_service.dispatch_input(TID, "yes")
    assert seen == ["sent"]
    assert store.rows()[0][3:5] == ("answered", "answer")


def test_a_send_that_marks_the_agent_working_first_is_still_an_answer(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Vibe is marked PROCESSING, and the row closed, before any key is sent."""
    monitor = status_monitor.StatusMonitor()
    provider = MagicMock(
        assume_processing_on_dispatch=True, paste_enter_count=1, paste_submit_delay=0
    )
    backend = MagicMock()
    backend.supports_event_inbox.return_value = False
    monkeypatch.setattr(terminal_service, "get_backend", lambda: backend)
    monkeypatch.setattr(status_monitor, "get_backend", lambda: backend, raising=False)
    monkeypatch.setattr(terminal_service, "status_monitor", monitor)
    monkeypatch.setattr(terminal_service, "terminal_input_refusal", lambda *a, **k: None)
    monkeypatch.setattr(terminal_service, "_refuse_if_provider_gone", lambda *a, **k: None)
    monkeypatch.setattr(terminal_service.provider_manager, "get_provider", lambda *a, **k: provider)
    monitor._apply_detection(TID, TerminalStatus.WAITING_USER_ANSWER)
    _drain()
    closed_before_send: List[Any] = []
    backend.send_keys.side_effect = lambda *a, **k: closed_before_send.append(store.rows()[0][3])
    terminal_service.dispatch_input(TID, "yes")
    _drain()
    assert closed_before_send == ["answered"]
    assert store.rows()[0][3:5] == ("answered", "answer")


def test_a_failed_paste_is_not_an_answer(store: _Store, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = MagicMock()
    backend.send_keys.side_effect = RuntimeError("tmux is gone")
    monkeypatch.setattr(terminal_service, "get_backend", lambda: backend)
    monkeypatch.setattr(terminal_service, "status_monitor", MagicMock())
    monkeypatch.setattr(terminal_service, "terminal_input_refusal", lambda *a, **k: None)
    monkeypatch.setattr(terminal_service.provider_manager, "get_provider", lambda *a, **k: None)
    _status(WAITING, 10)
    with pytest.raises(RuntimeError):
        terminal_service.dispatch_input(TID, "yes")
    database.record_launch_status_event(TID, "processing")
    assert store.rows()[0][4] == "terminal"


def test_a_failed_send_does_not_erase_a_send_that_overlapped_it(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    _status(WAITING, 10)
    monkeypatch.setattr(needs_you_record, "_now", lambda: _at(15))
    with pytest.raises(RuntimeError):
        with needs_you_record.sending(TID):
            with needs_you_record.sending(TID):
                pass
            raise RuntimeError("tmux is gone")
    _status("processing", 20)
    assert store.rows()[0][4] == "answer"


def test_a_send_after_the_wait_ended_is_not_its_answer(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The status row can be written late, after CAO already sent the next message."""
    _status(WAITING, 10)
    monkeypatch.setattr(needs_you_record, "_now", lambda: _at(21))
    with needs_you_record.sending(TID):
        pass
    _status("processing", 20)
    assert store.rows()[0][4] == "terminal"


def test_only_a_few_sends_are_remembered_and_a_delete_forgets_them(store: _Store) -> None:
    for _ in range(50):
        with needs_you_record.sending(TID):
            pass
    assert len(needs_you_record._sends[TID]) == needs_you_record.SENDS_KEPT
    database.delete_terminal(TID, end_reason="deleted")
    assert TID not in needs_you_record._sends


# --- teardown ---------------------------------------------------------------


@pytest.mark.parametrize("how", ["one", "ids", "session"])
def test_deleting_the_terminal_ends_its_open_question(store: _Store, how: str) -> None:
    _status(WAITING, 10)
    if how == "one":
        database.delete_terminal(TID, end_reason="deleted")
    elif how == "ids":
        database.delete_terminals_by_ids([TID], end_reason="deleted")
    else:
        database.delete_terminals_by_session("cao-demo", end_reason="deleted")
    (row,) = store.rows()
    assert row[2] is not None and row[3:5] == ("ended", "delete")


def test_a_late_status_write_cannot_reopen_a_deleted_terminal(store: _Store) -> None:
    """tmux writes status rows from a queue, so one can land after the delete."""
    database.delete_terminal(TID, end_reason="deleted")
    _status(WAITING, 10)
    assert store.rows() == []


def test_startup_ends_questions_whose_terminal_is_gone_and_keeps_the_rest(store: _Store) -> None:
    _status(WAITING, 10)
    _status(WAITING, 11, OTHER)
    store.sql("DELETE FROM terminals WHERE id = ?", TID)  # the server died before closing the row
    database.init_db()
    database.init_db()
    assert [(row[0], row[3], row[4]) for row in store.rows()] == [
        (TID, "ended", "delete"),
        (OTHER, None, None),
    ]
    assert [event["event"] for event in store.events()].count("needs_you.closed") == 1


# --- journal and failures ---------------------------------------------------


def test_each_open_and_close_adds_one_event_without_content(store: _Store) -> None:
    _status(WAITING, 10)
    _status("processing", 20)
    assert store.events() == [
        {
            "event": "needs_you.opened",
            "kind": "worker_question",
            "subject": "1",
            "item": TID,
            "item_id": TID,
            "raised_at": _iso(10),
            "source": "status",
        },
        {
            "event": "needs_you.closed",
            "kind": "worker_question",
            "subject": "1",
            "item": TID,
            "item_id": TID,
            "closed_at": _iso(20),
            "outcome": "answered",
            "closed_via": "terminal",
        },
    ]


def test_with_events_off_the_rows_are_the_same_and_no_event_is_written(store: _Store) -> None:
    store.journal(False)
    _status(WAITING, 10)
    _status("processing", 20)
    assert store.rows() == [(TID, _iso(10), _iso(20), "answered", "terminal", None)]
    assert store.events() == []


@pytest.mark.parametrize("blocked", ["needs_you.opened", "needs_you.closed"])
def test_a_failed_event_undoes_the_row_change_and_keeps_the_status_row(
    store: _Store, blocked: str
) -> None:
    if blocked == "needs_you.closed":
        _status(WAITING, 10)
    before = store.rows()
    store.sql(
        "CREATE TRIGGER block BEFORE INSERT ON cao_events WHEN NEW.kind = '" + blocked + "' "
        "BEGIN SELECT RAISE(ABORT, 'unwritable'); END"
    )
    status = WAITING if blocked == "needs_you.opened" else "processing"
    _status(status, 20)
    assert store.rows() == before
    newest = "SELECT status FROM launch_status_events ORDER BY id DESC LIMIT 1"
    assert store.sql(newest) == [(status,)]
    # The next reading that shows the wait is over closes the row that was left open.
    store.sql("DROP TRIGGER block")
    if blocked == "needs_you.closed":
        _status("idle", 30)
        assert store.rows()[0][2:4] == (_iso(30), "answered")


def test_a_fault_is_logged_by_type_only(store: _Store, caplog: pytest.LogCaptureFixture) -> None:
    store.sql(
        "CREATE TRIGGER block BEFORE INSERT ON needs_you_record "
        "BEGIN SELECT RAISE(ABORT, 'private detail'); END"
    )
    _status(WAITING, 10)
    assert "Could not update needs_you_record for a status: IntegrityError" in caplog.text
    assert "private detail" not in caplog.text


def test_a_status_row_that_failed_to_write_skips_the_question(
    store: _Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under a held lock the status write has already waited out the timeout once."""
    store.sql(
        "CREATE TRIGGER block BEFORE INSERT ON launch_status_events "
        "BEGIN SELECT RAISE(ABORT, 'locked'); END"
    )
    _status(WAITING, 10)
    assert store.rows() == []


def test_a_failed_close_never_fails_the_delete(store: _Store) -> None:
    _status(WAITING, 10)
    store.sql(
        "CREATE TRIGGER block BEFORE UPDATE ON needs_you_record "
        "BEGIN SELECT RAISE(ABORT, 'unwritable'); END"
    )
    assert database.delete_terminal(TID, end_reason="deleted") is True
    assert store.rows()[0][2] is None


def test_plan_rows_are_left_alone(store: _Store) -> None:
    """A plan row with the same subject text must not be closed by a terminal's status."""
    store.sql(
        "INSERT INTO needs_you_record (kind, subject_id, raised_at) VALUES (?, ?, ?)",
        "plan_approval",
        TID,
        _iso(1),
    )
    _status(WAITING, 10)
    _status("processing", 20)
    database.delete_terminal(TID, end_reason="deleted")
    open_rows = store.sql("SELECT kind FROM needs_you_record WHERE closed_at IS NULL")
    assert open_rows == [("plan_approval",)]
