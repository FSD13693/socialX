"""Seed a SocialX demo workspace through the public API (open-access mode).

    cd backend
    $env:DATABASE_URL = "sqlite:///./demo.db"; python main.py      # terminal 1
    python seed_demo.py --api http://localhost:8000/api/dms          # terminal 2
"""

import argparse
import sys
from datetime import datetime, timedelta, timezone

import httpx

USERS = [
    ("rahul", "rahul.v@acmehome.test", "Rahul", "Verma", "admin"),
    ("arjun", "arjun.n@acmehome.test", "Arjun", "Nair", "team_leader"),
    ("divya", "divya.m@acmehome.test", "Divya", "Menon", "manager"),
    ("priya", "priya.s@acmehome.test", "Priya", "Sharma", "agent"),
    ("karan", "karan.j@acmehome.test", "Karan", "Joshi", "agent"),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8000/api/dms")
    api = parser.parse_args().api.rstrip("/")
    client = httpx.Client(base_url=api, timeout=30)

    def headers_for(email: str, role: str, username: str) -> dict[str, str]:
        return {
            "X-Open-User-Email": email,
            "X-Open-User-Role": role,
            "X-Open-Username": username,
        }

    def call(method, path, hdrs=None, expect=(200, 201, 204), **kwargs):
        response = client.request(method, path, headers=hdrs or {}, **kwargs)
        if response.status_code not in expect:
            raise SystemExit(
                f"{method} {path} -> {response.status_code}: {response.text[:300]}"
            )
        return response.json() if response.content else None

    ids = {}
    user_headers = {}
    for username, email, first, last, role in USERS:
        hdrs = headers_for(email, role, username)
        data = call("GET", "/users/me", hdrs)
        # Ensure name fields are set for nicer UI.
        call(
            "PUT",
            f"/users/{data['id']}",
            headers_for("rahul.v@acmehome.test", "admin", "rahul")
            if username != "rahul"
            else hdrs,
            json={"first_name": first, "last_name": last, "role": role},
            expect=(200, 201, 204, 400),
        )
        ids[username] = data["id"]
        user_headers[username] = hdrs

    admin = user_headers["rahul"]
    # Re-fetch rahul after possible role put
    call("GET", "/users/me", admin)
    for username in ("priya", "karan", "arjun"):
        call("POST", "/workspace/heartbeat", user_headers[username])
    call(
        "PUT",
        f"/workspace/users/{ids['priya']}/profile",
        admin,
        json={
            "brands": ["Acme Home"],
            "channels": ["X", "Instagram", "Facebook"],
            "max_open_tickets": 15,
        },
    )
    call(
        "PUT",
        f"/workspace/users/{ids['karan']}/profile",
        admin,
        json={
            "brands": ["Acme Home", "Acme Kids"],
            "channels": ["Reviews", "LinkedIn"],
            "max_open_tickets": 20,
        },
    )

    for entity in [
        {
            "entity_type": "brand",
            "name": "Acme Home",
            "include_terms": ["Acme Home", "@AcmeHome", "acmehome.in", "Acme sofa"],
            "exclude_terms": ["Acme Corp (US)", "acme cartoon"],
        },
        {
            "entity_type": "leadership",
            "name": "Vikram Shah · CEO",
            "include_terms": ["Vikram Shah", "@vikram.acme", "Acme CEO"],
            "exclude_terms": ["cricketer", "Ranji"],
        },
        {
            "entity_type": "leadership",
            "name": "Nisha Iyer · CMO",
            "include_terms": ["Nisha Iyer", "@nisha_iyer"],
            "exclude_terms": ["singer"],
        },
        {
            "entity_type": "hashtag",
            "name": "Campaign tags",
            "include_terms": ["#AcmeAtHome", "#AcmeFestive"],
            "exclude_terms": ["#home"],
        },
        {
            "entity_type": "competitor",
            "name": "UrbanNest",
            "include_terms": ["UrbanNest"],
            "exclude_terms": ["urban nest bird"],
        },
        {
            "entity_type": "competitor",
            "name": "CasaLiving",
            "include_terms": ["CasaLiving"],
            "exclude_terms": [],
        },
    ]:
        call("POST", "/listening/entities", admin, json=entity)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    counter = {"n": 0}

    def capture(platform, uid, name, content, kind="comment", minutes_ago=30, avatar=None):
        counter["n"] += 1
        return call(
            "POST",
            "/interactions",
            admin,
            json={
                "platform": platform,
                "platform_interaction_id": f"demo-{counter['n']}",
                "platform_user_id": uid,
                "customer_name": name,
                "interaction_type": kind,
                "content": content,
                "avatar_url": avatar,
                "captured_at": (now - timedelta(minutes=minutes_ago)).isoformat(),
            },
        )["id"]

    # Keep remaining seed content from original file by importing lightly via exec of leftover?
    # Inline a short set so seed still works without depending on deleted auth.
    samples = [
        ("facebook", "u1", "Rohan Mehta", "Sofa still not delivered. Order #408-77213 @AcmeHome", 40),
        ("instagram", "u2", "Anita Rao", "Loved the new collection but delivery was late", 25),
        ("facebook", "u3", "Sneha Kapoor", "Please refund my voucher #9912", 15),
    ]
    by_name = {}
    for platform, uid, name, content, ago in samples:
        by_name[name] = capture(platform, uid, name, content, minutes_ago=ago)

    rohan = by_name.get("Rohan Mehta")
    if rohan:
        call("POST", f"/inbox/interactions/{rohan}/assign", admin, json={"user_id": ids["priya"]})
        ticket = call("GET", f"/inbox/interactions/{rohan}", admin)["ticket"]
        draft = call(
            "POST",
            "/responses",
            user_headers["priya"],
            json={
                "ticket_id": ticket["id"],
                "responding_to_interaction_id": rohan,
                "content": (
                    "Rohan, we're really sorry — your sofa has been dispatched today. "
                    "Please send us a DM to lock a delivery slot."
                ),
            },
        )
        call("POST", f"/responses/{draft['id']}/submit", user_headers["priya"])

    anita = by_name.get("Anita Rao")
    if anita:
        call("POST", f"/inbox/interactions/{anita}/assign", admin, json={"user_id": ids["karan"]})
        anita_ticket = call("GET", f"/inbox/interactions/{anita}", admin)["ticket"]
        second = call(
            "POST",
            "/responses",
            user_headers["karan"],
            json={
                "ticket_id": anita_ticket["id"],
                "responding_to_interaction_id": anita,
                "content": (
                    "Anita, we apologise for the wait. We're offering a goodwill discount "
                    "on your next visit."
                ),
            },
        )
        call("POST", f"/responses/{second['id']}/submit", user_headers["karan"])

    print("Seeded demo workspace (open-access).")
    print("  Open http://localhost:7080/inbox.html — no login required.")
    for username, email, _f, _l, role in USERS:
        print(f"    {role:12} {email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
