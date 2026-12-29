"""For every test of the suite: no database statement on a personal table without its person, and no way to the live database."""
import pytest

import recorded


@pytest.fixture(autouse=True)
def every_statement_names_its_person():
    recorded.clear()
    yield
    broken = recorded.broken()
    if broken:
        pytest.fail("statements on personal tables that do not name one person:\n" + "\n".join(f"- {s}" for s in dict.fromkeys(map(str, broken))))


@pytest.fixture(autouse=True)
def the_live_database_is_out_of_reach(monkeypatch):
    """backend/.env may hold the real key. A test that forgets to put a database in place must fail, not reach it."""
    import supabase

    def refuse(*_args, **_kw):
        raise AssertionError("a test asked for the real database")

    monkeypatch.setattr(supabase, "create_client", refuse)


def pytest_terminal_summary(terminalreporter):
    n = recorded.totals
    terminalreporter.write_line(f"database statements recorded: {n['personal']} on personal tables ({n['broken']} without one person), {n['system']} on the others")
