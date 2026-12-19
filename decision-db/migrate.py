"""Local-only migration. Run from decision-db. No credentials in SQL or argv."""

from pathlib import Path

from local import connect, roles

root = Path(__file__).parent / "migrations"
with connect(roles[0]) as db, db.transaction():
    db.execute("SELECT pg_advisory_xact_lock(7600201)")
    if db.execute("SELECT to_regclass('decision.decision_run')").fetchone()[0] is None:
        db.execute((root / "001_decision.sql").read_text())
    db.execute((root / "local_grants.sql").read_text())
    db.execute((root / "002_business.sql").read_text())
    db.execute((root / "003_rejected_write.sql").read_text())
    print("003_rejected_write ready")
