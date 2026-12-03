"""Seed a SocialX demo workspace through the public API.

Run against a FRESH database only (the first registered user becomes the admin):

    cd backend
    $env:DATABASE_URL = "sqlite:///./demo.db"; python main.py      # terminal 1
    python seed_demo.py --api http://localhost:8000/api/dms          # terminal 2

Demo logins use the password printed at the end of the run.
"""

import argparse
import random
import sys
from datetime import datetime, timedelta, timezone

import httpx

PASSWORD = "Demo@12345!"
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

    def call(method, path, token=None, expect=(200, 201, 204), **kwargs):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = client.request(method, path, headers=headers, **kwargs)
        if response.status_code not in expect:
            raise SystemExit(f"{method} {path} -> {response.status_code}: {response.text[:300]}")
        return response.json() if response.content else None

    tokens, ids = {}, {}
    for username, email, first, last, role in USERS:
        data = call("POST", "/auth/register", json={
            "username": username, "email": email, "password": PASSWORD,
            "first_name": first, "last_name": last,
        })
        tokens[username], ids[username] = data["access_token"], data["id"]
    admin = tokens["rahul"]
    for username, _email, _f, _l, role in USERS[1:]:
        if role != "agent":
            call("PUT", f"/users/{ids[username]}", admin, json={"role": role})
    for username in ("priya", "karan", "arjun"):
        call("POST", "/workspace/heartbeat", tokens[username])
    call("PUT", f"/workspace/users/{ids['priya']}/profile", admin,
         json={"brands": ["Acme Home"], "channels": ["X", "Instagram", "Facebook"], "max_open_tickets": 15})
    call("PUT", f"/workspace/users/{ids['karan']}/profile", admin,
         json={"brands": ["Acme Home", "Acme Kids"], "channels": ["Reviews", "LinkedIn"], "max_open_tickets": 20})

    for entity in [
        {"entity_type": "brand", "name": "Acme Home", "include_terms": ["Acme Home", "@AcmeHome", "acmehome.in", "Acme sofa"], "exclude_terms": ["Acme Corp (US)", "acme cartoon"]},
        {"entity_type": "leadership", "name": "Vikram Shah · CEO", "include_terms": ["Vikram Shah", "@vikram.acme", "Acme CEO"], "exclude_terms": ["cricketer", "Ranji"]},
        {"entity_type": "leadership", "name": "Nisha Iyer · CMO", "include_terms": ["Nisha Iyer", "@nisha_iyer"], "exclude_terms": ["singer"]},
        {"entity_type": "hashtag", "name": "Campaign tags", "include_terms": ["#AcmeAtHome", "#AcmeFestive"], "exclude_terms": ["#home"]},
        {"entity_type": "competitor", "name": "UrbanNest", "include_terms": ["UrbanNest"], "exclude_terms": ["urban nest bird"]},
        {"entity_type": "competitor", "name": "CasaLiving", "include_terms": ["CasaLiving"], "exclude_terms": []},
    ]:
        call("POST", "/listening/entities", admin, json=entity)

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    counter = {"n": 0}

    def capture(platform, uid, name, content, kind="comment", minutes_ago=30, avatar=None):
        counter["n"] += 1
        return call("POST", "/interactions", admin, json={
            "platform": platform, "platform_interaction_id": f"demo-{counter['n']}", "platform_user_id": uid,
            "customer_name": name, "interaction_type": kind, "content": content, "avatar_url": avatar,
            "captured_at": (now - timedelta(minutes=minutes_ago)).isoformat(),
        })["id"]

    rohan = capture("facebook", "rohan.mehta", "Rohan Mehta",
                    "Ordered the 3-seater sofa on 12 Nov, promised in 5 days. Still nothing, and support keeps closing my ticket. @AcmeHome is this how you treat customers? Order #408-77213",
                    minutes_ago=48)
    capture("instagram", "rohanmehta.21", "Rohan Mehta",
            "भाई दो हफ़्ते हो गए। और डिलीवरी वाले ने ₹500 कैश अलग से माँगे। CEO Vikram Shah को टैग कर रहा हूँ @vikram.acme @AcmeHome order #408-77213",
            kind="mention", minutes_ago=135)
    capture("facebook", "anita.rao", "Anita Rao", "Staff were rude and the billing counter was closed for 30 minutes. 1 star. @AcmeHome Koramangala store",
            kind="review", minutes_ago=22)
    capture("instagram", "decorwithmeera", "Meera · @decorwithmeera", "Loving my new @AcmeHome lamp! Vikram Shah's note in the box was such a nice touch ❤ #AcmeAtHome",
            kind="mention", minutes_ago=100)
    capture("linkedin", "sneha.kapoor", "Sneha Kapoor", "Great vision on sustainability, Vikram Shah. Would love to see recycled packaging soon @AcmeHome",
            minutes_ago=200)
    capture("facebook", "imran.k", "Buyer · Imran", "Does the 6-seater set come with assembly in Lucknow?", kind="message", minutes_ago=170)
    capture("twitter", "troll_acc_77", "Troll Account", "You people are idiot, useless people @AcmeHome", minutes_ago=60)
    capture("twitter", "ranji_fan", "Cricket Fan", "Vikram Shah hits a century in the Ranji match cricketer!", kind="mention", minutes_ago=80)
    capture("instagram", "bot_99", "Promo Bot", "#home #decor #interior #acme #sale #giveaway follow for follow", kind="mention", minutes_ago=75)
    capture("twitter", "toonfan", "Toon Fan", "ACME rockets in the new acme cartoon reboot lol", kind="mention", minutes_ago=90)
    capture("twitter", "nest_lover", "Kavya N", "UrbanNest sofa delivery was great, loved it!", kind="mention", minutes_ago=300)
    capture("twitter", "casa_fan", "Dev Patel", "CasaLiving delivery delayed again, terrible service", kind="mention", minutes_ago=420)

    random.seed(7)
    openers = [
        ("@AcmeHome delivery is delayed again, still nothing", "twitter"), ("Loving my @AcmeHome coffee table, great quality", "twitter"),
        ("@AcmeHome the sofa arrived damaged, very disappointed", "instagram"), ("Thank you @AcmeHome, quick delivery and helpful staff", "facebook"),
        ("Is @AcmeHome running a discount this week?", "facebook"), ("@AcmeHome refund still pending, no response from support", "twitter"),
        ("Beautiful lamp from @AcmeHome, highly recommend #AcmeAtHome", "instagram"), ("Waiting on @AcmeHome order, delivery delay is unacceptable", "twitter"),
    ]
    for index in range(26):
        text, platform = random.choice(openers)
        capture(platform, f"hist_{index}", f"Customer {index + 1}", text, kind="mention",
                minutes_ago=random.randint(600, 60 * 24 * 6))

    capture("instagram", "rohan_m_alt", "Rohan M", "same order #408-77213 still not delivered", kind="mention", minutes_ago=300)

    detail = call("GET", f"/inbox/interactions/{rohan}", admin)
    for duplicate in detail["duplicates"]:
        call("POST", "/inbox/duplicates/merge", admin, json={
            "primary_customer_id": detail["customer"]["id"], "secondary_customer_id": duplicate["customer_id"]})
    customer_id = detail["customer"]["id"]
    for kind, title, extra in [
        ("contact", "city", {"detail": "Pune"}),
        ("order", "Oslo 3-seater sofa, teal", {"amount": "₹42,900", "status": "Dispatched (was due 17 Nov)", "detail": "AH-SOF-OSL3-TL · Amazon · #408-77213"}),
        ("order", "Nordic floor lamp", {"amount": "₹3,499", "status": "Delivered", "detail": "Baner store"}),
        ("commitment", "Delivery by 17 Nov", {"status": "Breached", "detail": "Order confirmation · Amazon"}),
        ("commitment", "Callback within 24 h", {"status": "Missed", "detail": "Ravi K. on call · 21 Nov"}),
        ("commitment", "Refund ₹1,200 delivery fee", {"status": "Pending", "detail": "Care desk email · due 1 Dec"}),
    ]:
        call("POST", f"/inbox/customers/{customer_id}/records", admin, json={"kind": kind, "title": title, **extra})

    queue = call("GET", "/inbox/queue?limit=200", admin)["data"]
    by_name = {row["customer"]["name"]: row["id"] for row in queue}
    call("POST", f"/inbox/interactions/{rohan}/assign", admin, json={"user_id": ids["priya"]})
    ticket = call("GET", f"/inbox/interactions/{rohan}", admin)["ticket"]
    call("POST", f"/inbox/interactions/{rohan}/notes", tokens["arjun"], json={
        "content": "Logistics confirmed dispatch today. Offer delivery slot + ₹500 voucher. Don't discuss cash demand publicly; move to DM."})

    # Priya drafts a reply that mentions a voucher -> needs supervisor approval.
    draft = call("POST", "/responses", tokens["priya"], json={
        "ticket_id": ticket["id"], "responding_to_interaction_id": rohan, "draft_source": "template",
        "content": "Rohan, we're really sorry — your sofa has been dispatched today. Please send us a DM to lock a delivery slot and share a ₹500 voucher for the trouble."})
    call("POST", f"/responses/{draft['id']}/submit", tokens["priya"])

    anita = by_name.get("Anita Rao")
    if anita:
        call("POST", f"/inbox/interactions/{anita}/assign", admin, json={"user_id": ids["karan"]})
        anita_ticket = call("GET", f"/inbox/interactions/{anita}", admin)["ticket"]
        second = call("POST", "/responses", tokens["karan"], json={
            "ticket_id": anita_ticket["id"], "responding_to_interaction_id": anita,
            "content": "Anita, we apologise for the wait. We're offering a goodwill discount on your next visit and have raised this with the store manager."})
        call("POST", f"/responses/{second['id']}/submit", tokens["karan"])

    print("Seeded demo workspace.")
    print(f"  Logins (password {PASSWORD}):")
    for username, email, _f, _l, role in USERS:
        print(f"    {role:12} {email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
