"""Create or promote an admin user safely from the command line.

Usage:
    .venv/bin/python -m app.utils.seed_admin --name "Admin" --email "admin@turfbook.com" --password "YourStrongPassword"
"""

import argparse

from sqlalchemy import select

from app.database import SessionLocal
from app.models.user import User
from app.utils.security import hash_password


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or promote a TurfBook admin user.")
    parser.add_argument("--name", default="TurfBook Admin", help="Admin display name")
    parser.add_argument("--email", required=True, help="Admin email address")
    parser.add_argument("--password", required=True, help="Admin password (8-72 chars)")
    args = parser.parse_args()

    if len(args.password) < 8 or len(args.password) > 72:
        raise SystemExit("Error: password must be between 8 and 72 characters.")

    email = args.email.strip().lower()

    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(
                name=args.name.strip(),
                email=email,
                password_hash=hash_password(args.password),
                role="admin",
            )
            db.add(user)
            db.commit()
            print(f"Created admin user: {email}")
        else:
            user.role = "admin"
            user.password_hash = hash_password(args.password)
            db.commit()
            print(f"Updated existing user to admin: {email}")


if __name__ == "__main__":
    main()
