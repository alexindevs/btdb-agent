"""Load 15 fake members with needs and offers. Safe to run repeatedly.

Run:  uv run python -m scripts.seed

Needs a migrated database (uv run alembic upgrade head). Creates any seed
member not already present (matched by email), and adds any need or offer listed
here that an existing seed member lacks. Nothing is edited or removed; use
scripts.unseed for that.
Needs TEST_INBOX in .env; each member gets a plus-address of it.
"""

from sqlalchemy import inspect, select

from app.config import settings
from app.db import SessionLocal, engine
from app.models import Member, MemberLink, Need, Offer

# slug -> member. A pair is (the member with the need, the member with the offer).
# scripts.run_matching flags them, to check by eye that the matcher finds them.
PLANTED_PAIRS = [
    ("tola", "chidi"),  # founder without a team  <->  engineering manager
    ("amaka", "segun"),  # first-time fundraiser   <->  angel investor
    ("ifeoma", "bola"),  # designer moving to PM   <->  head of product
]

MEMBERS = [
    # ---- planted pair 1: no team  <->  manages a team --------------------
    {
        "slug": "tola",
        "name": "Tola Adebayo",
        "headline": "Founder, pre-seed logistics startup in Yaba",
        "bio": "Ex-operations lead at a freight company. Has spent a year talking to "
        "market traders in Lagos about stock and delivery pain. Not technical.",
        "needs": [
            "A technical cofounder or engineering lead to build the first version "
            "of a stock-and-delivery app for market traders. I have the customers "
            "but nobody to build it.",
            "A recruiter or talent person to help me find and assess my first engineers.",
            "Someone to incorporate my company and draft a pilot agreement for traders.",
        ],
        "offers": [
            "Deep knowledge of Lagos freight and last-mile logistics, and intros "
            "to traders who would pilot a product."
        ],
    },
    {
        "slug": "chidi",
        "name": "Chidi Okafor",
        "headline": "Engineering Director at a Series B payments company",
        "bio": "Manages a team of eight backend and mobile engineers. Ten years of "
        "experience. Bored of pure management and misses building things.",
        "needs": ["A weekend project with a real customer problem, not another tutorial."],
        "offers": [
            "Can lead a small engineering effort on the side and help a founder "
            "ship an MVP. Happy to scope the build and recruit two or three "
            "engineers from my network."
        ],
    },
    # ---- planted pair 2: raising first round  <->  angel investor --------
    {
        "slug": "amaka",
        "name": "Amaka Eze",
        "headline": "Founder, healthtech startup (clinic booking)",
        "bio": "Doctor turned founder. Product is live in four clinics in Lagos. "
        "Has never raised money.",
        "needs": [
            "Introductions to seed-stage investors who back African healthtech, "
            "and someone to review my pitch deck before I start raising.",
            "A platform to tell our founding story so that more clinics trust us.",
        ],
        "offers": ["Insight into how Nigerian clinics actually run and adopt software."],
    },
    {
        "slug": "segun",
        "name": "Segun Balogun",
        "headline": "Angel investor, ex-VC at a Lagos seed fund",
        "bio": "Writes small first cheques into early-stage software companies. "
        "Spent four years at a VC fund before going independent.",
        "needs": ["More early deal flow in health and fintech from outside the usual circles."],
        "offers": [
            "Intros to seed investors, pitch deck reviews, and cheques of "
            "$10-50k. I only back software companies, nothing physical."
        ],
    },
    # ---- planted pair 3: designer wants PM  <->  head of product ---------
    {
        "slug": "ifeoma",
        "name": "Ifeoma Nwosu",
        "headline": "Senior product designer",
        "bio": "Six years in UX design at agencies and one startup. Wants to move "
        "into product management and is not sure how.",
        "needs": [
            "A mentor who has made the move from design into product management "
            "and can tell me what the first year is really like."
        ],
        "offers": ["Design critique and user research help for early-stage teams."],
    },
    {
        "slug": "bola",
        "name": "Bola Ajayi",
        "headline": "Head of Product at a pan-African e-commerce platform",
        "bio": "Started as a visual designer, became a PM, now leads a team of "
        "six product managers.",
        "needs": ["Fresh perspectives on checkout design for low-bandwidth users."],
        "offers": [
            "Mentoring for designers who want to move into product. I made that "
            "switch myself and have coached three people through it."
        ],
    },
    {
        "slug": "zainab",
        "name": "Zainab Lawal",
        "headline": "Talent partner for early-stage startups",
        "bio": "Has recruited engineers and first hires for startups in Lagos for seven years.",
        "needs": ["Early-stage founders who are about to make their first technical hires."],
        "offers": [
            "Help finding, assessing and hiring first engineers, including "
            "writing the role and running interviews."
        ],
    },
    # ---- AI: a founder and an investor ----------------------------------
    {
        "slug": "nkem",
        "name": "Nkem Obi",
        "headline": "Founder, AI startup building voice tools for Nigerian languages",
        "bio": "Former linguist and data scientist. Has a working prototype that "
        "transcribes customer calls in Yoruba, Hausa and Pidgin.",
        "needs": [
            "An engineer to build the web app around our speech model, as a hire or on contract.",
            "Investors who understand AI products and can back a pre-seed round.",
        ],
        "offers": [
            "Practical advice on building AI products: choosing models, keeping costs "
            "down and testing whether the output is good enough."
        ],
    },
    {
        "slug": "tunde",
        "name": "Tunde Adeleke",
        "headline": "Investor in early-stage AI startups",
        "bio": "Sold a data company and now invests in African founders building with AI.",
        "needs": ["AI founders with a working product and a few real users to invest in."],
        "offers": [
            "Pre-seed cheques of $25-100k for AI software startups, and honest feedback "
            "on what AI investors look for before they commit."
        ],
    },
    # ---- decoys: look related, are not a real fit ------------------------
    {
        "slug": "femi",
        "name": "Femi Oyelaran",
        "headline": "Hiring manager at a bank",
        "bio": "Runs a 12-person tech team at a commercial bank. Under pressure to "
        "fill roles this quarter.",
        "needs": ["A senior backend engineer to hire full-time, starting within two months."],
        "offers": ["Honest advice on how large Nigerian banks buy technology."],
    },
    {
        "slug": "emeka",
        "name": "Emeka Uche",
        "headline": "Owner, bakery chain (3 branches)",
        "bio": "Runs three bakeries in Lagos and wants to open two more.",
        "needs": ["Funding to open two new bakery branches, ideally from an investor."],
        "offers": ["Supply chain tips for food businesses in Lagos."],
    },
    {
        "slug": "yetunde",
        "name": "Yetunde Bakare",
        "headline": "Financial analyst",
        "bio": "Works in corporate finance and is studying for her ACCA exams.",
        "needs": ["An accountant who can mentor me through the ACCA professional papers."],
        "offers": ["Excel and financial modelling workshops for small teams."],
    },
    {
        "slug": "hauwa",
        "name": "Hauwa Sani",
        "headline": "Community manager, remote",
        "bio": "Runs communities for a global SaaS company from Lagos.",
        "needs": ["A quiet co-working space in Yaba or Surulere with reliable power."],
        "offers": ["Recommendations for Lagos event venues and caterers."],
    },
    {
        "slug": "dayo",
        "name": "Dayo Martins",
        "headline": "Host, Lagos tech and creator-economy podcast",
        "bio": "Hosts a weekly podcast about the Lagos tech scene.",
        "needs": ["Guests for the podcast, especially founders at an early stage."],
        "offers": ["Audio editing and a platform to tell a founder's story."],
    },
    {
        "slug": "rotimi",
        "name": "Rotimi Cole",
        "headline": "Corporate lawyer",
        "bio": "Commercial lawyer who incorporates companies and drafts contracts.",
        "needs": ["An accountability partner for early-morning runs."],
        "offers": ["Help with company incorporation and basic contracts in Nigeria."],
    },
]


# Invented work, on example.com so no link can point at a real person.
# All seed members have agreed to share these.
PROJECTS = {
    "tola": "Trader interview notes", "chidi": "Offline-first field app", "amaka": "Clinic booking product",
    "segun": "Portfolio companies", "ifeoma": "Design case studies", "bola": "Talks on product",
    "femi": "Team hiring page", "emeka": "Bakery story", "yetunde": "Financial model templates",
    "hauwa": "Community playbook", "dayo": "Podcast episodes", "rotimi": "Founder contract guides",
    "zainab": "Hiring guides", "nkem": "Speech demo", "tunde": "AI portfolio",
}


# The members are invented, and so are these.
PRONOUNS = {
    "tola": "she/her", "chidi": "he/him", "amaka": "she/her", "segun": "he/him", "ifeoma": "she/her",
    "bola": "she/her", "femi": "he/him", "emeka": "he/him", "yetunde": "she/her", "hauwa": "she/her",
    "dayo": "he/him", "rotimi": "he/him", "zainab": "she/her",
    "nkem": "she/her", "tunde": "he/him",
}


def seed_links(slug: str) -> list[tuple[str, str]]:
    return [
        ("LinkedIn", f"https://example.com/in/{slug}"),
        (PROJECTS[slug], f"https://example.com/{slug}/work"),
    ]


def inbox_address(slug: str) -> str:
    """you@gmail.com + 'tola' -> you+tola@gmail.com"""
    if not settings.test_inbox:
        raise SystemExit("Set TEST_INBOX in .env first (an inbox you control).")
    local, _, domain = settings.test_inbox.partition("@")
    return f"{local}+{slug}@{domain}"


def seed_emails() -> list[str]:
    """Every email the seed would create. scripts.unseed deletes by these."""
    return [inbox_address(data["slug"]) for data in MEMBERS]


def main() -> None:
    seed_emails()  # fail fast if TEST_INBOX is missing, before touching the DB
    if not inspect(engine).has_table("members"):
        raise SystemExit("No tables yet. Run: uv run alembic upgrade head")

    created = skipped = topped_up = 0
    with SessionLocal() as session:
        existing = {m.email: m for m in session.scalars(select(Member))}
        for data in MEMBERS:
            email = inbox_address(data["slug"])
            if member := existing.get(email):
                for items, model, key in ((member.needs, Need, "needs"), (member.offers, Offer, "offers")):
                    have = {i.description for i in items}
                    new = [model(description=d) for d in data[key] if d not in have]
                    items.extend(new)
                    topped_up += len(new)
                skipped += 1
                continue
            session.add(
                Member(
                    name=data["name"],
                    email=email,
                    headline=data["headline"],
                    bio=data["bio"],
                    needs=[Need(description=d) for d in data["needs"]],
                    offers=[Offer(description=d) for d in data["offers"]],
                )
            )
            created += 1
        session.flush()
        linked = 0
        everyone = {m.email: m for m in session.scalars(select(Member))}
        for data in MEMBERS:
            member = everyone[inbox_address(data["slug"])]
            member.pronouns = member.pronouns or PRONOUNS[data["slug"]]
            have = {link.url for link in member.links}
            new = [
                MemberLink(label=label, url=url, shareable=True)
                for label, url in seed_links(data["slug"])
                if url not in have
            ]
            member.links.extend(new)
            linked += len(new)
        session.commit()

    print(f"Added {linked} links.")
    print(f"Created {created}, skipped {skipped} already present, added {topped_up} needs or offers to them.")


if __name__ == "__main__":
    main()
