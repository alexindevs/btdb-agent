"""Load synthetic knowledge base entries. Safe to run repeatedly.

Run:  uv run python -m scripts.seed_knowledge      (after scripts.seed)

Everything here is invented for the demo. Entries about members are linked to
them by id. Outside names (speakers) match no member.
"""

from pathlib import Path

from sqlalchemy import select

from app.db import SessionLocal
from app.knowledge import add_entry
from app.models import Member
from scripts.seed import MEMBERS, inbox_address

# (id, member slug or None, kind, visibility, source, date, text)
ENTRIES = [
    # ---- what members said or posted (public) ------------------------------
    ("q-ifeoma", "ifeoma", "meetup_question", "public", "meetup", "2026-12-05",
     "Ifeoma Nwosu asked how AI will change product management, and whether designers moving into product should learn to build with it."),
    ("q-tola", "tola", "meetup_question", "public", "meetup", "2026-12-05",
     "Tola Adebayo asked how to get market traders to trust a new app when most of them run their stock from notebooks and WhatsApp."),
    ("q-amaka", "amaka", "meetup_question", "public", "meetup", "2026-12-05",
     "Amaka Eze asked how clinics can be persuaded to pay for software."),
    ("q-bola", "bola", "meetup_question", "public", "meetup", "2026-11-07",
     "Bola Ajayi described moving from visual design into product, and said the hardest part was learning to say no."),
    ("li-chidi", "chidi", "linkedin_post", "public", "linkedin", "2026-11-28",
     "Chidi Okafor wrote about shipping an offline-first mobile app for field agents working with patchy networks."),
    ("li-femi", "femi", "linkedin_post", "public", "linkedin", "2026-12-12",
     "Femi Oyelaran posted that the bank is hiring a senior backend engineer."),
    ("li-segun", "segun", "linkedin_post", "public", "linkedin", "2026-12-02",
     "Segun Balogun wrote that the best first pitch decks show what customers already do today, not only the product."),
    ("li-dayo", "dayo", "linkedin_post", "public", "linkedin", "2026-12-10",
     "Dayo Martins announced a new podcast season about first-time founders."),
    ("q-chidi", "chidi", "meetup_question", "public", "meetup", "2026-11-07",
     "Chidi Okafor asked how a small side team can ship something real without burning out."),
    ("li-bola", "bola", "linkedin_post", "public", "linkedin", "2026-12-14",
     "Bola Ajayi posted that half of checkout drop-offs they studied happened on slow mobile connections."),
    ("q-segun", "segun", "meetup_question", "public", "meetup", "2026-11-07",
     "Segun Balogun said on a panel that founders should talk to twenty customers before talking to one investor."),
    ("li-zainab", "zainab", "linkedin_post", "public", "linkedin", "2026-12-09",
     "Zainab Lawal wrote that a first engineering hire should be judged on what they have finished, not where they worked."),
    ("li-rotimi", "rotimi", "linkedin_post", "public", "linkedin", "2026-11-30",
     "Rotimi Cole wrote a thread on the three contracts founders forget before their first pilot."),
    ("q-femi", "femi", "meetup_question", "public", "meetup", "2026-12-05",
     "Femi Oyelaran asked what makes engineers stay at a large company."),
    ("li-emeka", "emeka", "linkedin_post", "public", "linkedin", "2026-12-03",
     "Emeka Uche announced that the bakery's third branch turned one year old."),
    ("q-yetunde", "yetunde", "meetup_question", "public", "meetup", "2026-12-05",
     "Yetunde Bakare asked whether small teams really need financial models before they have revenue."),
    ("li-hauwa", "hauwa", "linkedin_post", "public", "linkedin", "2026-12-11",
     "Hauwa Sani shared lessons from running an online community across five time zones."),
    ("q-rotimi", "rotimi", "meetup_question", "public", "meetup", "2026-11-07",
     "Rotimi Cole asked who else in the community runs early in the morning around Yaba."),
    # ---- private notes: only ever for the member they are about ------------
    ("p-tola", "tola", "admin_note", "private", "conversation", "2026-12-06",
     "Tola Adebayo said savings will cover about six more months, so finding a technical cofounder is urgent."),
    ("p-ifeoma", "ifeoma", "admin_note", "private", "conversation", "2026-12-06",
     "Ifeoma Nwosu said a promotion to lead designer fell through, which prompted the move towards product."),
    ("p-amaka", "amaka", "admin_note", "private", "conversation", "2026-12-06",
     "Amaka Eze is unsure how much equity to give away in a first round."),
    # ---- resources and research --------------------------------------------
    ("r-informal", None, "resource", "public", "library", "2026-11-07",
     "Talk notes: Selling to informal traders. Kelechi Anozie on earning trust through market associations and pricing in daily amounts."),
    ("r-seed", None, "resource", "public", "library", "2026-10-03",
     "Guide: Preparing for a first seed round. What goes in a pitch deck, how long raising takes, and common term sheet traps."),
    ("r-pm", None, "resource", "public", "library", "2026-10-03",
     "Reading list: Moving from design to product management. Prioritisation, writing a product brief and working with engineers."),
    ("r-mvp", None, "resource", "public", "library", "2026-11-07",
     "Talk notes: Shipping a first version with a small team. Halima Yusuf on cutting scope and testing with five real users."),
    ("r-hiring", None, "resource", "public", "library", "2026-09-05",
     "Talk notes: Hiring engineers in Lagos. Where to look, fair take-home tests and keeping people."),
    ("r-company", None, "resource", "public", "library", "2026-09-05",
     "Checklist: Incorporating a company in Nigeria and the first contracts to sign."),
    ("r-space", None, "resource", "public", "library", "2026-12-01",
     "List: Co-working spaces in Yaba and Surulere with reliable power."),
    ("r-firsthire", None, "resource", "public", "library", "2026-12-02",
     "Guide: Making your first technical hire. Writing the role, a fair trial task and what to offer early on."),
    ("r-pilot", None, "resource", "public", "library", "2026-11-20",
     "Template: A simple pilot agreement. Scope, data ownership, pricing after the pilot and how either side can stop."),
    ("r-cofounder", None, "resource", "public", "library", "2026-10-15",
     "Talk notes: Finding a technical cofounder. Ngozi Ibe on trial projects, equity splits and warning signs."),
    ("r-clinics", None, "resource", "public", "library", "2026-10-15",
     "Talk notes: Selling software to clinics. Dr. Musa Danjuma on who signs off, pilots and monthly pricing."),
    ("r-story", None, "resource", "public", "library", "2026-09-20",
     "Guide: Telling your founding story. How to prepare for a podcast or press interview."),
    ("r-lowband", None, "resource", "public", "library", "2026-11-12",
     "Checklist: Designing checkout for slow connections. Page weight, saving progress and retrying payments."),
    ("r-funding", None, "resource", "public", "library", "2026-10-30",
     "Guide: Funding a physical business. Loans, grants and supplier credit for food and retail owners."),
    ("r-acca", None, "resource", "public", "library", "2026-09-28",
     "Study plan: Passing the ACCA professional papers while working full time."),
    ("r-running", None, "resource", "public", "library", "2026-12-04",
     "List: Early-morning running groups around Yaba and Ikoyi."),
    ("r-podcast", None, "resource", "public", "library", "2026-11-25",
     "Guide: Booking podcast guests. Where to find early founders and how to ask them."),
    ("x-checkout", None, "research", "public", "research", "2026-12-07",
     "Shoppers on slow connections abandon checkouts most often at the payment confirmation step."),
    ("r-mentor", None, "resource", "public", "library", "2026-11-18",
     "Guide: Finding mentors and asking well. Who to ask, how to ask for a small thing and keeping it going."),
    ("r-solo", None, "resource", "public", "library", "2026-12-02",
     "Guide: From side project to startup. Testing demand, building less and knowing when to go full time."),
    ("q-nkem", "nkem", "meetup_question", "public", "meetup", "2026-12-05",
     "Nkem Obi asked how founders keep the cost of running AI models low enough for Nigerian customers."),
    ("li-nkem", "nkem", "linkedin_post", "public", "linkedin", "2026-12-13",
     "Nkem Obi posted that her speech model now handles code-switching between Yoruba and English in recorded calls."),
    ("li-tunde", "tunde", "linkedin_post", "public", "linkedin", "2026-12-09",
     "Tunde Adeleke wrote that he backs AI founders who can show a customer using the product every week, not a demo."),
    ("r-aiproduct", None, "resource", "public", "library", "2026-11-22",
     "Guide: Building an AI product on a small budget. Choosing a model, testing output and controlling cost."),
    ("r-aifunding", None, "resource", "public", "library", "2026-12-04",
     "Guide: Raising money for an AI startup. What investors ask about data, costs and what stops others copying you."),
    ("x-clinics", None, "research", "public", "research", "2026-12-01",
     "Small private clinics tend to buy software when it saves front-desk time they can see."),
    ("x-traders", None, "research", "public", "research", "2026-12-08",
     "Small traders often lose sales because restock deliveries arrive late or unpredictably."),
]


DOCUMENTS = Path(__file__).resolve().parent.parent / "knowledge" / "documents"


def sections(path: Path) -> list[str]:
    """One searchable piece per "## " section, each carrying the document's title.

    Small pieces mean an answer gets the relevant part, not the whole file.
    """
    head, *parts = path.read_text(encoding="utf-8").split("\n## ")
    title = head.splitlines()[0].lstrip("# ")
    return [f"{title}, on {heading.strip().lower()}: {body.strip()}" for heading, _, body in (p.partition("\n") for p in parts)]


def load_documents() -> int:
    """The full text behind each library entry, dated like its summary."""
    dates = {entry[0]: entry[5] for entry in ENTRIES}
    count = 0
    for path in sorted(DOCUMENTS.glob("*.md")):
        for n, text in enumerate(sections(path), 1):
            # kind "document": used to answer questions, never suggested on its own.
            add_entry(f"{path.stem}#{n}", text, "document", "public", "library", dates[path.stem])
            count += 1
    return count


def main() -> None:
    names = {m["slug"]: m["name"] for m in MEMBERS}
    with SessionLocal() as session:
        ids = dict(session.execute(select(Member.email, Member.id)).all())
    added = 0
    for entry_id, slug, kind, visibility, source, date, text in ENTRIES:
        member_id = None
        if slug:
            member_id = ids.get(inbox_address(slug))
            if member_id is None:
                raise SystemExit(f"{names[slug]} isn't in the database. Run scripts.seed first.")
        add_entry(entry_id, text, kind, visibility, source, date, member_id)
        added += 1
    print(f"Loaded {added} knowledge entries and {load_documents()} document sections.")


if __name__ == "__main__":
    main()
