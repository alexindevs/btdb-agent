"""The digest: what goes in, what is recorded, who gets introduced. No model, no Gmail."""

from datetime import UTC, datetime, timedelta

import pytest

from app import digest, intros, meetings
from app.agent import clean_text
from app.gmail import EmailMsg, Sent
from app.knowledge import add_entry, own_entries
from app.models import Match, Member, MemberLink, MemberNote, Need, Offer


class World:
    def __init__(self, monkeypatch):
        self.sent, self.replies_sent, self.inbox, self.readings = [], [], {}, []
        monkeypatch.setattr(digest, "send_new", self.send_new)
        monkeypatch.setattr(meetings, "send_new", self.send_new)
        self.invites = []
        monkeypatch.setattr(meetings, "create_invite", self.create_invite)
        monkeypatch.setattr(meetings, "send_reply", lambda thread_id, body: self.replies_sent.append((thread_id, body)))
        monkeypatch.setattr(digest, "send_reply", lambda thread_id, body: self.replies_sent.append((thread_id, body)))
        monkeypatch.setattr(digest, "get_thread", lambda thread_id: self.inbox.get(thread_id, []))
        monkeypatch.setattr(digest, "compose", lambda member, matches, resources: "BODY")
        monkeypatch.setattr(digest, "read_reply", self.read_reply)
        monkeypatch.setattr(intros, "complete_text", lambda messages, **kwargs: "PITCH")

    def create_invite(self, match):
        self.invites.append((match.meeting_start, match.meeting_mode))
        return "https://meet.example/abc" if match.meeting_mode == "online" else None

    def send_new(self, to, subject, body):
        self.sent.append((to, subject, body))
        return Sent(f"m{len(self.sent)}", f"t{len(self.sent)}")

    def read_reply(self, member, items, text, notes=None, asked=""):
        self.asked = asked
        return self.readings.pop(0)

    def reply(self, d, reading, message_id="r1"):
        self.inbox.setdefault(d.gmail_thread_id, []).append(
            EmailMsg(id=message_id, thread_id=d.gmail_thread_id, rfc_id="r", sender="m@x.com",
                     subject="s", sent_at=None, text="hi", from_me=False)
        )
        self.readings.append(reading)


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


def person(session, name):
    m = Member(name=f"{name} X", email=f"{name}@x.com", headline="h", bio="b")
    m.needs, m.offers = [Need(description="need")], [Offer(description="offer")]
    session.add(m)
    session.flush()
    return m


def match(session, a, b, score=90, status="approved"):
    m = Match(member_a_id=a.id, member_b_id=b.id, need_id=a.needs[0].id, offer_id=b.offers[0].id,
              score=score, reason="r", status=status)
    session.add(m)
    session.commit()
    return m


def reading(*answers, **extra):
    items = [digest.ItemAnswer(number=n, answer=a) for n, a in answers]
    return digest.DigestReply(items=items, **extra)


def digests_by_name(session, world):
    return {d.member.name.split()[0]: d for d in digest.send_digests(session)}


def test_one_email_per_member_with_the_best_three(session, world):
    tola = person(session, "tola")
    for name, score in (("b", 95), ("c", 90), ("d", 85), ("e", 81)):
        match(session, tola, person(session, name), score)
    sent = digests_by_name(session, world)
    assert [i.title for i in sent["tola"].items] == ["b X", "c X", "d X"]
    assert set(sent) == {"tola", "b", "c", "d"}  # the fourth pair waits, for both sides
    assert digest.send_digests(session) == []  # open digests block a second email


def test_nothing_good_means_no_email(session, world):
    person(session, "a")
    session.commit()
    assert digest.send_digests(session) == [] and world.sent == []


def test_answers_are_per_item_and_silence_is_not_a_no(session, world):
    tola = person(session, "tola")
    first = match(session, tola, person(session, "b"), 95)
    second = match(session, tola, person(session, "c"), 90)
    sent = digests_by_name(session, world)
    world.reply(sent["tola"], reading((1, "yes"), (9, "yes"), progress=["tola shipped a pilot"],
                                      wanted_resources=["legal templates"]))
    digest.process_digest_replies(session)
    assert [i.response for i in sent["tola"].items] == ["yes", None]
    assert (first.a_answer, second.a_answer) == ("yes", None)
    assert (first.status, second.status) == ("asked", "asked")
    assert session.query(MemberNote).count() == 2
    assert {e.visibility for e in own_entries(tola.id)} == {"private"}
    assert not sent["tola"].closed


def both_say_yes(session, world):
    tola, bee = person(session, "tola"), person(session, "b")
    m = match(session, tola, bee)
    sent = digests_by_name(session, world)
    world.reply(sent["tola"], reading((1, "yes")))
    world.reply(sent["b"], reading((1, "yes")))
    assert "tola X + b X: scheduling" in digest.process_digest_replies(session)
    return m, sent


def meeting(**answer):
    return reading(meetings=[meetings.MeetingAnswer(number=1, **answer)])


def test_no_addresses_until_a_time_and_place_are_agreed(session, world):
    m, sent = both_say_yes(session, world)
    assert len(world.sent) == 2 and m.status == "scheduling" and m.waiting_on == "a"

    world.reply(sent["tola"], meeting(time="Tue 3pm", start="2026-12-22T15:00"), "r2")
    digest.process_digest_replies(session)
    # The times go on at once; the format is asked alongside and online is assumed.
    assert m.waiting_on == "b" and "suggests Tue 3pm, online" in world.replies_sent[-1][1]
    assert "online or in person" in world.replies_sent[-2][1]
    world.reply(sent["tola"], meeting(mode="online"), "r3")
    digest.process_digest_replies(session)
    assert m.waiting_on == "b" and m.meeting_mode == "online" and "noted" in world.replies_sent[-1][1]

    world.reply(sent["b"], meeting(time="Thu 5pm", start="2026-12-24T17:00"), "r2")  # a counter-proposal
    digest.process_digest_replies(session)
    assert m.waiting_on == "a" and len(world.sent) == 2
    world.reply(sent["tola"], meeting(accepts=True), "r4")
    digest.process_digest_replies(session)
    to, _, body = world.sent[-1]
    assert m.status == "sent" and to == ["tola@x.com", "b@x.com"] and "Thu 5pm, online" in body


def test_one_reminder_then_it_expires(session, world):
    m, _ = both_say_yes(session, world)
    later = lambda hours: datetime.now(UTC) + timedelta(hours=hours)
    assert "tola X + b X: reminded" in digest.process_digest_replies(session, now=later(30))
    assert digest.process_digest_replies(session, now=later(40)) == []
    assert "tola X + b X: expired" in digest.process_digest_replies(session, now=later(100))
    assert m.status == "expired"


def test_cancelling_tells_the_other_gently(session, world):
    m, sent = both_say_yes(session, world)
    world.reply(sent["tola"], meeting(cancel=True), "r2")
    digest.process_digest_replies(session)
    assert m.status == "declined" and "isn't ready" in world.replies_sent[-1][1]


def test_a_no_offers_someone_else_preferring_a_person_who_said_yes(session, world):
    tola, bee = person(session, "tola"), person(session, "b")
    first = match(session, tola, bee, 95)
    sent = digests_by_name(session, world)
    higher = match(session, tola, person(session, "c"), 94)
    keen_member = person(session, "d")
    keen = match(session, tola, keen_member, 85)
    keen.status, keen.b_answer = "asked", "yes"
    session.commit()
    world.reply(sent["tola"], reading((1, "yes")))
    world.reply(sent["b"], reading((1, "no")))
    digest.process_digest_replies(session)

    assert first.status == "declined"
    assert [i.title for i in sent["tola"].items] == ["b X", "d X"]
    assert not sent["tola"].closed and higher.status == "approved"
    body = world.replies_sent[-1][1]
    assert "isn't ready" in body and "d X" in body and "d@x.com" not in body


def test_a_finished_digest_is_still_read(session, world):
    match(session, person(session, "tola"), person(session, "b"))
    sent = digests_by_name(session, world)
    world.reply(sent["tola"], reading((1, "no")))
    digest.process_digest_replies(session)
    assert sent["tola"].closed
    world.reply(sent["tola"], reading(needs=["An HR person"]), "r2")
    digest.process_digest_replies(session)
    assert session.query(Need).filter_by(description="An HR person").count() == 1


def test_only_links_the_member_agreed_to_are_sent(session, monkeypatch):
    tola, bee = person(session, "tola"), person(session, "b")
    bee.links = [MemberLink(label="LinkedIn", url="https://example.com/yes", shareable=True),
                 MemberLink(label="Private", url="https://example.com/no", shareable=False)]
    m = match(session, tola, bee)
    monkeypatch.setattr(digest, "complete_text", lambda messages, **kwargs: "Meet b X?")
    body = digest.compose(tola, [m], [])
    assert "https://example.com/yes" in body and "https://example.com/no" not in body


def test_a_bare_yes_is_clarified_once(session, world):
    tola = person(session, "tola")
    match(session, tola, person(session, "b"), 95)
    match(session, tola, person(session, "c"), 90)
    sent = digests_by_name(session, world)
    for message_id in ("r1", "r2"):
        world.reply(sent["tola"], reading(unclear_which=True), message_id)
        digest.process_digest_replies(session)
    assert [body for _, body in world.replies_sent] == [digest.CLARIFY]


def test_stop_opts_out_and_turns_down_open_intros(session, world):
    tola = person(session, "tola")
    m = match(session, tola, person(session, "b"))
    sent = digests_by_name(session, world)
    world.reply(sent["tola"], reading(stop=True))
    digest.process_digest_replies(session)
    assert tola.opted_out and m.status == "declined" and world.replies_sent == []


def test_unanswered_asks_expire(session, world):
    m = match(session, person(session, "tola"), person(session, "b"))
    sent = digests_by_name(session, world)
    digest.process_digest_replies(session, now=datetime.now(UTC) + timedelta(hours=100))
    assert m.status == "expired" and all(d.closed for d in sent.values())


def test_a_side_that_was_missed_is_asked_later(session, world):
    tola, bee = person(session, "tola"), person(session, "b")
    m = match(session, tola, bee)
    assert len(digest.send_digests(session, only=tola)) == 1
    assert [d.member_id for d in digest.send_digests(session)] == [bee.id]
    assert session.get(Match, m.id).status == "asked"


def test_the_intro_loop_leaves_digest_asks_alone(session, world):
    match(session, person(session, "tola"), person(session, "b"))
    digest.send_digests(session)
    assert intros.process_intro_replies(session) == []


def test_only_public_facts_describe_another_member(session):
    tola, bee = person(session, "tola"), person(session, "b")
    m = match(session, tola, bee)
    add_entry("s", "b is broke.", "admin_note", "private", "conversation", "2026-12-02", bee.id)
    add_entry("p", "b posted about shipping.", "linkedin_post", "public", "linkedin", "2026-12-01", bee.id)
    facts = digest._facts(tola, [m], [])
    assert "shipping" in facts and "broke" not in facts


def test_a_draft_that_breaks_a_rule_is_held_back(session, monkeypatch):
    tola = person(session, "tola")
    m = match(session, tola, person(session, "b"))
    monkeypatch.setattr(digest, "complete_text", lambda messages, **kwargs: "Meet b X? Write him at b@x.com")
    with pytest.raises(ValueError):
        digest.compose(tola, [m], [])


def test_bullets_survive_cleanup():
    assert clean_text("Here are some\nthings:\n* one\nwrapped\n- two") == "Here are some things:\n- one wrapped\n- two"


def test_bullets_must_match_the_resources_one_to_one():
    good = "Here:\n- one\nThoughts?"
    assert digest._problems(good, [], 1) == []
    assert digest._problems("Here:\n- one\n- invented\nThoughts?", [], 1)
    assert digest._problems("Thoughts?", [], 1)


def test_needs_and_offers_in_a_reply_are_saved_for_matching(session, world):
    tola = person(session, "tola")
    match(session, tola, person(session, "b"))
    sent = digests_by_name(session, world)
    world.reply(sent["tola"], reading(needs=["An HR person", "need"], offers=["Trader intros"]))
    digest.process_digest_replies(session)
    session.expire_all()
    assert [n.description for n in tola.needs] == ["need", "An HR person"]  # no repeat
    assert [o.description for o in tola.offers] == ["offer", "Trader intros"]


def test_a_met_need_closes_and_stops_being_matched(session, world):
    tola, bee, cee = person(session, "tola"), person(session, "b"), person(session, "c")
    match(session, tola, bee, 95)
    sent = digests_by_name(session, world)
    later = match(session, tola, cee, 90)
    theirs, not_theirs = tola.needs[0].id, bee.needs[0].id
    world.reply(sent["tola"], reading(closed_needs=[theirs, not_theirs]))
    digest.process_digest_replies(session)
    session.expire_all()
    assert tola.needs[0].status == "closed" and bee.needs[0].status == "open"
    assert later.id not in [m.id for ms in digest.pick_intros(session).values() for m in ms]


def test_a_bare_yes_to_several_times_asks_which(session, world):
    m, sent = both_say_yes(session, world)
    world.reply(sent["tola"], meeting(time="Tue 3pm or Thu 5pm", mode="online"), "r2")
    digest.process_digest_replies(session)
    world.reply(sent["b"], meeting(accepts=True), "r2")
    digest.process_digest_replies(session)
    assert m.status == "scheduling" and "Which exact day" in world.replies_sent[-1][1]
    world.reply(sent["b"], meeting(accepts=True, time="Thu 5pm", start="2026-12-24T17:00"), "r3")
    digest.process_digest_replies(session)
    assert m.status == "sent" and m.meeting_time == "Thu 5pm"


def later(days):
    return datetime.now(UTC) + timedelta(days=days)


def test_a_settled_digest_reopens_within_three_days_and_not_after(session, world):
    match(session, person(session, "tola"), person(session, "b"))
    sent = digests_by_name(session, world)
    world.reply(sent["tola"], reading((1, "no")))
    digest.process_digest_replies(session)
    first_settled = sent["tola"].settled_at
    assert first_settled is not None

    world.reply(sent["tola"], reading(needs=["An HR person"]), "r2")
    digest.process_digest_replies(session, now=later(2))
    assert sent["tola"].settled_at > first_settled  # the window restarted

    world.reply(sent["tola"], reading(needs=["A lawyer"]), "r3")
    digest.process_digest_replies(session, now=later(6))
    assert session.query(Need).filter_by(description="A lawyer").count() == 0


def test_a_digest_still_being_arranged_is_not_settled(session, world):
    m, sent = both_say_yes(session, world)
    assert m.status == "scheduling" and sent["tola"].settled_at is None


def test_questions_get_an_answer_with_shared_links_and_no_private_facts(session, world, monkeypatch):
    tola, bee = person(session, "tola"), person(session, "b")
    bee.links = [MemberLink(label="Portfolio", url="https://example.com/work", shareable=True)]
    match(session, tola, bee)
    add_entry("s", "b is broke.", "admin_note", "private", "conversation", "2026-12-02", bee.id)
    sent = digests_by_name(session, world)
    asked = []

    def writer(messages, **kwargs):
        asked.append(messages[-1]["content"])
        return "Here is what I have."

    monkeypatch.setattr(digest, "complete_text", writer)
    world.reply(sent["tola"], reading((1, "yes"), questions=["portfolio?"], asked_about=[1]))
    digest.process_digest_replies(session)
    body = world.replies_sent[-1][1]
    assert body.startswith("Here is what I have.") and "https://example.com/work" in body
    assert "noted your yes" in body and "broke" not in asked[0]


def test_a_sentence_with_a_link_is_dropped_not_the_whole_answer(session, world, monkeypatch):
    tola = person(session, "tola")
    match(session, tola, person(session, "b"))
    sent = digests_by_name(session, world)
    monkeypatch.setattr(digest, "complete_text", lambda messages, **k: "He is a lawyer. See http://x. He drafts contracts.")
    text, _ = digest.answer_questions(session, sent["tola"], ["who?"], [1])
    assert text == "He is a lawyer. He drafts contracts."


def test_the_writer_is_told_pronouns_or_that_none_are_known(session):
    tola, bee = person(session, "tola"), person(session, "b")
    m = match(session, tola, bee)
    bee.pronouns = "she/her"
    assert "b X (she/her)" in digest._facts(tola, [m], [])
    bee.pronouns = None
    assert "pronouns unknown" in digest._facts(tola, [m], [])


def test_links_go_where_the_model_puts_the_tag(session, world, monkeypatch):
    tola, bee = person(session, "tola"), person(session, "b")
    bee.links = [MemberLink(label="Portfolio", url="https://example.com/work", shareable=True)]
    match(session, tola, bee)
    sent = digests_by_name(session, world)
    monkeypatch.setattr(digest, "complete_text", lambda messages, **k: "Portfolio: {1} {9}")
    text, below = digest.answer_questions(session, sent["tola"], ["portfolio?"], [1])
    assert text.strip() == "Portfolio: https://example.com/work" and below == ""


def test_the_reader_is_shown_the_question_it_is_answering(session, world):
    match(session, person(session, "tola"), person(session, "b"))
    sent = digests_by_name(session, world)
    ours = f"b is a lawyer. Would you like to meet b?\n\nMore about b:\nLinkedIn: x\n\n{intros.SIGNATURE}"
    world.inbox[sent["tola"].gmail_thread_id] = [
        EmailMsg(id="a1", thread_id="t", rfc_id="r", sender="s", subject="s", sent_at=None, text=ours, from_me=True)
    ]
    world.reply(sent["tola"], reading((1, "yes")))
    digest.process_digest_replies(session)
    assert world.asked == "b is a lawyer. Would you like to meet b?"


def one_yes_with_times(session, world, **times):
    tola, bee = person(session, "tola"), person(session, "b")
    m = match(session, tola, bee)
    sent = digests_by_name(session, world)
    world.reply(sent["tola"], reading((1, "yes"), meetings=[meetings.MeetingAnswer(number=1, **times)]))
    digest.process_digest_replies(session)
    return m, sent


def test_times_given_early_are_kept_and_sent_on_when_the_other_says_yes(session, world):
    m, sent = one_yes_with_times(session, world, time="any day 10-5", mode="online")
    assert m.status == "asked" and m.meeting_time == "any day 10-5"
    assert "Noted, I have your times" in world.replies_sent[-1][1]

    world.reply(sent["b"], reading((1, "yes")))
    digest.process_digest_replies(session)
    assert m.status == "scheduling" and m.waiting_on == "b"
    assert "suggests any day 10-5, online" in world.replies_sent[-1][1]
    world.reply(sent["b"], meeting(accepts=True, time="Tue 11am", start="2026-12-22T11:00"), "r2")
    digest.process_digest_replies(session)
    assert m.status == "sent" and m.meeting_time == "Tue 11am"


def test_early_times_without_a_mode_go_on_anyway_and_ask_for_it(session, world):
    m, sent = one_yes_with_times(session, world, time="any day 10-5")
    assert "online or in person" in world.replies_sent[-1][1]
    world.reply(sent["b"], reading((1, "yes")))
    digest.process_digest_replies(session)
    assert m.waiting_on == "b" and "suggests any day 10-5" in world.replies_sent[-1][1]
    assert "online or in person" in world.replies_sent[-2][1]


def test_times_offered_out_of_turn_are_used(session, world):
    m, sent = both_say_yes(session, world)
    world.reply(sent["b"], meeting(time="Fri 2pm", mode="online"), "r2")
    digest.process_digest_replies(session)
    assert m.waiting_on == "a" and "suggests Fri 2pm" in world.replies_sent[-1][1]


def test_agreeing_creates_one_invite_and_the_email_carries_the_link(session, world):
    m, sent = both_say_yes(session, world)
    world.reply(sent["tola"], meeting(time="Tue 3pm", start="2026-12-22T15:00", mode="online"), "r2")
    digest.process_digest_replies(session)
    assert world.invites == []
    world.reply(sent["b"], meeting(accepts=True), "r2")
    digest.process_digest_replies(session)
    assert world.invites == [("2026-12-22T15:00", "online")]
    assert "Google Meet: https://meet.example/abc" in world.sent[-1][2]


def test_a_failed_invite_still_introduces_them(session, world, monkeypatch):
    def broken(match):
        raise RuntimeError("calendar API not enabled")

    monkeypatch.setattr(meetings, "create_invite", broken)
    m, sent = both_say_yes(session, world)
    world.reply(sent["tola"], meeting(time="Tue 3pm", start="2026-12-22T15:00", mode="online"), "r2")
    digest.process_digest_replies(session)
    world.reply(sent["b"], meeting(accepts=True), "r2")
    digest.process_digest_replies(session)
    assert m.status == "sent" and "calendar invite" not in world.sent[-1][2]


def test_nothing_expires_while_a_reply_is_still_unhandled(session, world, monkeypatch):
    m = match(session, person(session, "tola"), person(session, "b"))
    sent = digests_by_name(session, world)
    world.reply(sent["tola"], reading((1, "yes")))

    def limited(*args, **kwargs):
        raise RuntimeError("every model is rate limited")

    monkeypatch.setattr(digest, "read_reply", limited)
    monkeypatch.setattr(digest, "_holding", lambda d: None)
    digest.process_digest_replies(session, now=datetime.now(UTC) + timedelta(hours=100))
    assert m.status == "asked"
