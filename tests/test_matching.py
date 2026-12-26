"""Loop 2 behaviour with a fake model. Free and instant.

Run:  uv run pytest
"""

import pytest
from sqlalchemy.exc import IntegrityError

from app import matching
from app.matching import Candidate, Ranking, ScoredPair
from app.models import Match, Member, Need, Offer


def make(session, name, needs=(), offers=(), opted_out=False, closed_needs=()):
    m = Member(name=name, email=f"{name}@x.com", headline="h", bio="b", opted_out=opted_out)
    m.needs = [Need(description=d) for d in needs] + [Need(description=d, status="closed") for d in closed_needs]
    m.offers = [Offer(description=d) for d in offers]
    session.add(m)
    session.commit()
    return m


def cand(member_id, need_id, offer_id, score=80):
    return Candidate(member_id=member_id, need_id=need_id, offer_id=offer_id, score=score, reason="because")


def test_pool_leaves_out_opted_out_empty_and_closed_only(session):
    a = make(session, "a", needs=["x"])
    make(session, "opted_out", offers=["y"], opted_out=True)
    make(session, "empty")
    make(session, "closed_only", closed_needs=["z"])
    pool = matching.build_pool(session)
    assert set(pool.members) == {a.id}
    assert len(pool.needs) == 1 and pool.offers == {}


def test_rank_member_drops_invented_and_backwards_candidates(session, monkeypatch):
    a = make(session, "a", needs=["a needs"])
    b = make(session, "b", offers=["b offers"], needs=["b needs"])
    pool = matching.build_pool(session)
    a_need, b_offer, b_need = a.needs[0], b.offers[0], b.needs[0]

    ranking = Ranking(candidates=[
        cand(b.id, a_need.id, b_offer.id),     # valid
        cand(999, a_need.id, b_offer.id),      # no such member
        cand(a.id, b_need.id, b_offer.id),     # own id, and neither side is theirs
        cand(b.id, b_need.id, b_offer.id),     # need and offer both belong to b
        cand(b.id, 12345, b_offer.id),         # no such need
    ])
    monkeypatch.setattr(matching, "complete", lambda *args, **kwargs: ranking)
    result = matching.rank_member(a, pool)
    assert [(c.member_id, c.need_id, c.offer_id) for c in result] == [(b.id, a_need.id, b_offer.id)]


def test_pair_seen_from_both_sides_keeps_the_higher_score(session, monkeypatch):
    a = make(session, "a", needs=["a needs"], offers=["a offers"])
    b = make(session, "b", needs=["b needs"], offers=["b offers"])
    seen = {
        a.id: [cand(b.id, a.needs[0].id, b.offers[0].id, score=80)],
        b.id: [cand(a.id, b.needs[0].id, a.offers[0].id, score=90)],
    }
    monkeypatch.setattr(matching, "rank_member", lambda me, pool: seen[me.id])
    ranked = matching.rank_all(session)
    assert len(ranked) == 1
    assert (ranked[0].member_a_id, ranked[0].member_b_id, ranked[0].score) == (a.id, b.id, 90)


def test_a_failing_member_is_skipped_not_fatal(session, monkeypatch):
    a = make(session, "a", needs=["a needs"])
    b = make(session, "b", offers=["b offers"], needs=["b needs"])

    def fake(me, pool):
        if me.id == a.id:
            raise RuntimeError("model down")
        return [cand(a.id, a.needs[0].id, b.offers[0].id, score=85)]

    monkeypatch.setattr(matching, "rank_member", fake)
    assert [p.score for p in matching.rank_all(session)] == [85]


def _pairs(session):
    a = make(session, "a", needs=["n1"], offers=["o1"])
    b = make(session, "b", needs=["n2"], offers=["o2"])
    c = make(session, "c", needs=["n3"], offers=["o3"])
    d = make(session, "d", needs=["n4"], offers=["o4"])
    mk = lambda x, y, score: ScoredPair(min(x.id, y.id), max(x.id, y.id), x.needs[0].id, y.offers[0].id, score, "why")
    return mk(a, b, 90), mk(a, c, 70), mk(a, d, 69)


def test_only_pairs_at_or_above_the_threshold_are_saved(session):
    ranked = list(_pairs(session))
    created = matching.persist_matches(session, ranked, threshold=70, auto_approve=True)
    assert sorted(m.score for m in created) == [70, 90]
    assert session.query(Match).count() == 2


@pytest.mark.parametrize("auto, expected", [(True, "approved"), (False, "pending")])
def test_auto_approve_sets_the_starting_status(session, auto, expected):
    created = matching.persist_matches(session, list(_pairs(session)), threshold=70, auto_approve=auto)
    assert {m.status for m in created} == {expected}


def test_second_run_creates_nothing_and_rejected_pairs_stay_rejected(session):
    ranked = list(_pairs(session))
    assert len(matching.persist_matches(session, ranked, threshold=70, auto_approve=True)) == 2
    assert matching.persist_matches(session, ranked, threshold=70, auto_approve=True) == []

    first = session.query(Match).first()
    first.status = "rejected"
    session.commit()
    assert matching.persist_matches(session, ranked, threshold=70, auto_approve=True) == []
    assert session.get(Match, first.id).status == "rejected"


def test_a_pair_must_be_stored_lower_id_first(session):
    a = make(session, "a", needs=["n"])
    b = make(session, "b", offers=["o"])
    session.add(Match(member_a_id=b.id, member_b_id=a.id, need_id=a.needs[0].id, offer_id=b.offers[0].id, score=80, reason="r"))
    with pytest.raises(IntegrityError):
        session.commit()


def test_own_id_in_member_id_is_recovered_from_the_need_and_offer(session, monkeypatch):
    me = Member(name="Me", email="me@x.com", headline="h", bio="b", needs=[Need(description="n")])
    other = Member(name="Other", email="o@x.com", headline="h", bio="b", offers=[Offer(description="o")])
    session.add_all([me, other])
    session.commit()
    wrong = matching.Candidate(member_id=me.id, need_id=me.needs[0].id, offer_id=other.offers[0].id, score=90, reason="r")
    monkeypatch.setattr(matching, "complete", lambda *a, **k: matching.Ranking(candidates=[wrong]))
    assert [c.member_id for c in matching.rank_member(me, matching.build_pool(session))] == [other.id]


@pytest.fixture
def declined(session):
    """A declined pair, and a ranking of the same pair on a different need."""
    a = make(session, "a", needs=["old need", "new need"], offers=["a offers"])
    b = make(session, "b", offers=["old offer"], needs=["b needs"])
    old = Match(member_a_id=a.id, member_b_id=b.id, need_id=a.needs[0].id, offer_id=b.offers[0].id,
                score=90, reason="then", status="declined", a_answer=None, b_answer="no")
    session.add(old)
    session.commit()
    again = ScoredPair(a.id, b.id, a.needs[1].id, b.offers[0].id, 85, "now")
    return old, a, b, again


def test_a_no_can_come_back_later_for_a_different_need(session, declined, monkeypatch):
    old, a, b, again = declined
    monkeypatch.setattr(matching.settings, "rematch_after_days", 0)
    created = matching.persist_matches(session, [again], threshold=70, auto_approve=True)
    assert created == [old] and session.query(Match).count() == 1
    assert (old.status, old.need_id, old.score, old.reason, old.b_answer) == ("approved", a.needs[1].id, 85, "now", None)


def test_a_no_does_not_come_back_for_the_same_need_or_too_soon_or_if_ruled_out(session, declined, monkeypatch):
    old, a, b, again = declined
    monkeypatch.setattr(matching.settings, "rematch_after_days", 0)
    same = ScoredPair(a.id, b.id, a.needs[0].id, b.offers[0].id, 95, "same")
    assert matching.persist_matches(session, [same], threshold=70, auto_approve=True) == []

    monkeypatch.setattr(matching.settings, "rematch_after_days", 30)
    assert matching.persist_matches(session, [again], threshold=70, auto_approve=True) == []

    monkeypatch.setattr(matching.settings, "rematch_after_days", 0)
    old.never_again = True
    session.commit()
    assert matching.persist_matches(session, [again], threshold=70, auto_approve=True) == []
    assert old.status == "declined"
