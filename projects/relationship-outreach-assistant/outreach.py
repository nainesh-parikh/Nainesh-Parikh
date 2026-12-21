"""Local relationship-first outreach tracker. No network access or automatic sending."""
import argparse
import datetime as dt
import json
import sqlite3
from pathlib import Path

DEFAULT_DB = Path.home() / ".relationship_outreach" / "outreach.sqlite3"


def connect(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS contacts (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL, organization TEXT NOT NULL,
        angle TEXT NOT NULL, channel TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'draft'
            CHECK(status IN ('draft','sent','replied','referral','closed')),
        created_at TEXT NOT NULL, next_followup TEXT,
        UNIQUE(name, organization)
    )""")
    return conn


def draft(name, organization, angle):
    name, organization, angle = (value.strip() for value in (name, organization, angle))
    if not all((name, organization, angle)):
        raise ValueError("Name, organization, and a genuine conversation angle are required.")
    return (
        f"Hi {name.split()[0]},\n\n"
        f"I'm Nainesh, a former Flex business systems analyst currently studying MSc Business Analytics at UCC. "
        f"I came across your work at {organization} and was interested in {angle}. "
        "I'd love to hear your perspective on how this area is evolving in Ireland.\n\n"
        "Thanks for your time, and great to connect.\nNainesh"
    )


def add_contact(conn, name, organization, angle, channel, today=None):
    today = today or dt.date.today()
    message = draft(name, organization, angle)
    with conn:
        conn.execute(
            "INSERT INTO contacts (name, organization, angle, channel, created_at) VALUES (?, ?, ?, ?, ?)",
            (name.strip(), organization.strip(), angle.strip(), channel, today.isoformat()),
        )
    return message


def update_status(conn, contact_id, status, today=None):
    today = today or dt.date.today()
    current = conn.execute("SELECT status FROM contacts WHERE id = ?", (contact_id,)).fetchone()
    if current is None:
        raise ValueError("Contact ID not found.")
    transitions = {"draft": {"sent", "closed"}, "sent": {"replied", "closed"},
                   "replied": {"referral", "closed"}, "referral": {"closed"}, "closed": set()}
    if status not in transitions[current["status"]]:
        raise ValueError(f"Cannot move from {current['status']} to {status}.")
    followup = (today + dt.timedelta(days=7)).isoformat() if status == "sent" else None
    with conn:
        conn.execute("UPDATE contacts SET status = ?, next_followup = ? WHERE id = ?",
                     (status, followup, contact_id))


def list_contacts(conn, due_only=False, today=None):
    today = today or dt.date.today()
    where = "WHERE status = 'sent' AND next_followup <= ?" if due_only else ""
    params = (today.isoformat(),) if due_only else ()
    return [dict(row) for row in conn.execute(
        f"SELECT * FROM contacts {where} ORDER BY created_at DESC, id DESC", params)]


def self_test():
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        conn = connect(Path(tmp) / "test.sqlite3")
        day = dt.date(2026, 12, 21)
        message = add_contact(conn, "Alex Example", "Example Systems", "ERP data quality", "email", day)
        assert "Hi Alex" in message and "ERP data quality" in message
        assert list_contacts(conn)[0]["status"] == "draft"
        try:
            add_contact(conn, "Alex Example", "Example Systems", "ERP data quality", "email", day)
        except sqlite3.IntegrityError:
            pass
        else:
            raise AssertionError("Duplicate was accepted")
        update_status(conn, 1, "sent", day)
        assert not list_contacts(conn, True, day + dt.timedelta(days=6))
        assert len(list_contacts(conn, True, day + dt.timedelta(days=7))) == 1
        try:
            update_status(conn, 1, "referral", day)
        except ValueError:
            pass
        else:
            raise AssertionError("Referral allowed before a reply")
        update_status(conn, 1, "replied", day)
        update_status(conn, 1, "referral", day)
        assert list_contacts(conn)[0]["status"] == "referral"
        assert not list_contacts(conn, True, day + dt.timedelta(days=9))
        conn.close()
    print("All six workflow checks passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="Record a contact and print a draft; nothing is sent.")
    add.add_argument("--name", required=True)
    add.add_argument("--organization", required=True)
    add.add_argument("--angle", required=True)
    add.add_argument("--channel", choices=("email", "linkedin"), default="linkedin")
    status = sub.add_parser("status", help="Manually record a confirmed outcome.")
    status.add_argument("id", type=int)
    status.add_argument("status", choices=("sent", "replied", "referral", "closed"))
    listing = sub.add_parser("list")
    listing.add_argument("--due", action="store_true")
    sub.add_parser("self-test")
    args = parser.parse_args()
    if args.command == "self-test":
        self_test()
        return
    conn = connect(args.db)
    try:
        if args.command == "add":
            print(add_contact(conn, args.name, args.organization, args.angle, args.channel))
        elif args.command == "status":
            update_status(conn, args.id, args.status)
            print("Status recorded.")
        else:
            print(json.dumps(list_contacts(conn, args.due), indent=2))
    except (ValueError, sqlite3.IntegrityError) as error:
        parser.exit(2, f"Error: {error}\n")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
