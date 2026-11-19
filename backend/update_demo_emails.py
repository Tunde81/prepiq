
import sys
sys.path.insert(0, '/app')

import random
import app.models.user  # noqa
import app.features.health_index_models  # noqa
import app.features.simulator_models  # noqa
import app.features.phishing_models  # noqa

from app.core.database import SessionLocal
from app.models.user import User

FREE_DOMAINS = [
    'gmail.com', 'gmail.com', 'gmail.com',  # weighted higher
    'hotmail.co.uk', 'hotmail.com',
    'outlook.com', 'outlook.co.uk',
    'yahoo.co.uk', 'yahoo.com',
    'icloud.com',
    'live.co.uk', 'live.com',
    'btinternet.com',
    'sky.com',
    'virginmedia.com',
]

EMAIL_FORMATS = [
    lambda f, l, n: f"{f.lower()}.{l.lower()}@{n}",
    lambda f, l, n: f"{f.lower()}{l.lower()}@{n}",
    lambda f, l, n: f"{f.lower()}.{l.lower()}{random.randint(1,99)}@{n}",
    lambda f, l, n: f"{f.lower()}{random.randint(1,99)}@{n}",
    lambda f, l, n: f"{l.lower()}.{f.lower()}@{n}",
    lambda f, l, n: f"{f.lower()[0]}{l.lower()}@{n}",
    lambda f, l, n: f"{f.lower()[0]}.{l.lower()}@{n}",
    lambda f, l, n: f"{f.lower()}{l.lower()}{random.randint(10,99)}@{n}",
]

def seed_realistic_emails():
    db = SessionLocal()
    try:
        demo_users = db.query(User).filter(
            User.email.like('%prepiq-demo%')
        ).all()

        print(f"Found {len(demo_users)} demo users to update")

        used_emails = set()
        # Get all existing emails to avoid conflicts
        all_emails = {u.email for u in db.query(User).all()}
        used_emails.update(all_emails)

        updated = 0
        for user in demo_users:
            if not user.full_name:
                continue
            parts = user.full_name.strip().split()
            if len(parts) < 2:
                continue
            first, last = parts[0], parts[-1]
            domain = random.choice(FREE_DOMAINS)

            # Try different formats until we find unique email
            attempts = 0
            new_email = None
            while attempts < 20:
                fmt = random.choice(EMAIL_FORMATS)
                candidate = fmt(first, last, domain)
                if candidate not in used_emails:
                    new_email = candidate
                    used_emails.add(candidate)
                    break
                attempts += 1

            if new_email:
                user.email = new_email
                updated += 1

        db.commit()
        print(f"Updated {updated} email addresses")
        print("Sample emails:")
        samples = db.query(User).filter(
            User.email.notlike('%fa3tech%'),
            User.email.notlike('%prepiq-demo%')
        ).limit(10).all()
        for u in samples:
            if u.id > 3:
                print(f"  {u.full_name}: {u.email}")

    except Exception as e:
        db.rollback()
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        db.close()

if __name__ == "__main__":
    seed_realistic_emails()
