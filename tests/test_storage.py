import sqlite3

from app.storage import StatsRepository


def test_legacy_tables_survive_startup(tmp_path):
    path = tmp_path / "audio_bot.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE transactions (id INTEGER PRIMARY KEY, reference TEXT)")
    old.execute("INSERT INTO transactions (reference) VALUES ('must-remain')")
    old.execute("CREATE TABLE users (user_id INTEGER PRIMARY KEY, username TEXT)")
    old.execute("INSERT INTO users (user_id, username) VALUES (42, 'legacy')")
    old.commit()
    old.close()

    db = StatsRepository(path)
    db.initialize()
    db.initialize()
    db.ensure_user(42, "name", "Name")
    db.record_conversion(42, "name", "Name", "voice")
    db.record_conversion(42, "name", "Name", "video_note")
    db.record_conversion(42, "name", "Name", "audio")
    assert db.user_stats(42)["total_conversions"] == 3
    assert db.user_stats(42)["total_voice"] == 1
    assert db.user_stats(42)["total_video"] == 1
    assert db.user_stats(42)["total_audio"] == 1
    assert db.global_stats()["users"] == 1
    assert db.conn.execute("SELECT reference FROM transactions").fetchone()[0] == "must-remain"
    db.delete_user(42)
    assert db.user_stats(42) == {}
    assert db.conn.execute("SELECT reference FROM transactions").fetchone()[0] == "must-remain"
    db.close()


def test_database_creation(tmp_path):
    path = tmp_path / "nested" / "audio.db"
    db = StatsRepository(path)
    db.initialize()
    db.ensure_user(99, None, "new")
    assert db.user_stats(99)["first_name"] == "new"
    db.close()


def test_manual_access_and_owner_binding(tmp_path):
    db = StatsRepository(tmp_path / "access.db")
    db.initialize()
    db.ensure_user(101, "ExampleUser", "Example")
    db.ensure_user(202, "SecondUser", "Second")

    matches = db.users_by_username("@exampleuser")
    assert len(matches) == 1
    assert matches[0]["user_id"] == 101

    db.grant_access(101, granted_by=999)
    assert db.has_access(101)
    assert db.access_user_ids() == [101]
    assert db.access_count() == 1
    assert db.access_list()[0]["username"] == "ExampleUser"

    assert db.revoke_access(101)
    assert not db.has_access(101)
    assert not db.revoke_access(101)

    assert db.bind_owner_admin(999) == 999
    assert db.bind_owner_admin(123) == 999
    assert db.owner_admin_id() == 999

    db.grant_access(202, granted_by=999)
    db.delete_user(202)
    assert not db.has_access(202)
    db.close()
