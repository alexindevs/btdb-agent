"""Load 12 fake members with needs and offers. Safe to run repeatedly.

Run:  uv run python -m scripts.seed

Needs a migrated database (uv run alembic upgrade head). Creates any seed
member not already present (matched by email). Existing rows are left alone. Remove them with scripts.unseed.
Needs TEST_INBOX in .env; each member gets a plus-address of it.
"""

from sqlalchemy import inspect, select

from app.config import settings
from app.db import SessionLocal, engine
from app.models import Member, Need, Offer

# slug -> member. A pair is (the member with the need, the member with the offer).
# Milestone 4 checks that the matcher ranks these three at the top.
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
            "but nobody to build it."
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
            "and someone to review my pitch deck before I start raising."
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

    created = skipped = 0
    with SessionLocal() as session:
        existing = set(session.scalars(select(Member.email)))
        for data in MEMBERS:
            email = inbox_address(data["slug"])
            if email in existing:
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
        session.commit()

    print(f"Created {created}, skipped {skipped} already present.")


if __name__ == "__main__":
    main()
