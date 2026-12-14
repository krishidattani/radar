from datetime import datetime, timedelta, timezone

from radar.score import CAPS, STAGE_FLOOR, rank, score


def iso(days_ago):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def entity(**kw):
    e = {"id": "gh:x", "keys": ["gh:x"], "name": "x", "domains": [], "gh_owners": ["x"], "repos": [], "papers": [],
         "hn": [], "hiring": [], "areas": {"Robotics": 3}}
    e.update(kw)
    return e


def repo(stars, age, owner_type="Organization", bio=""):
    return {"full_name": "x/arm", "owner": "x", "owner_type": owner_type, "stars": stars, "age_days": age,
            "star_velocity": round(stars / age, 2), "created_at": iso(age),
            "owner_profile": {"type": owner_type, "login": "x", "created_at": iso(age + 10), "source_url": "u",
                              "description": "", "bio": ""},
            "people": [{"login": "jane", "source_url": "https://github.com/jane", "name": "Jane", "bio": bio,
                        "company": ""}]}


def test_total_is_sum_of_capped_components():
    s = score(entity(repos=[repo(900, 10, bio="PhD, ex-OpenAI, co-founder")], domains=["acme.ai"]))
    assert s["total"] == round(sum(c["points"] for c in s["components"].values()), 1)
    for k, c in s["components"].items():
        if k == "stage":
            assert STAGE_FLOOR <= c["points"] <= 0
        else:
            assert 0 <= c["points"] <= CAPS[k]
    assert sum(CAPS.values()) == 100


def test_velocity_beats_raw_stars():
    fast = score(entity(repos=[repo(300, 3)]))["components"]["traction"]["points"]
    slow = score(entity(repos=[repo(900, 89)]))["components"]["traction"]["points"]
    assert fast > slow


def test_founder_signals_detected_and_explained():
    c = score(entity(repos=[repo(50, 10, bio="PhD at Stanford. Previously at SpaceX. Co-founder.")]))["components"]["founder"]
    labels = {s["label"] for s in c["signals"]}
    assert {"PhD", "founder", "ex-frontier lab", "top lab or school"} <= labels
    assert c["points"] == CAPS["founder"]
    assert "jane" in c["why"]


def test_corroboration_counts_distinct_sources():
    hn = [{"kind": "show_hn", "points": 120, "created_at": iso(5), "author": "a", "source_url": "u", "title": "Show HN: X"}]
    one = score(entity(repos=[repo(50, 10)]))["components"]["corroboration"]["points"]
    three = score(entity(repos=[repo(50, 10)], hn=hn, domains=["acme.ai"]))["components"]["corroboration"]["points"]
    assert one == 0 and three == 10


def test_personal_project_gets_no_formation_points():
    s = score(entity(repos=[repo(50, 10, owner_type="User")]))
    assert s["components"]["formation"]["points"] == 0


def test_rank_is_deterministic_and_area_capped():
    ents = [entity(id=f"gh:{i}", repos=[repo(20 * (i + 1), 10)]) for i in range(10)]
    a = [e["id"] for e in rank(ents, per_area_cap=3, n=10)]
    b = [e["id"] for e in rank(ents, per_area_cap=3, n=10)]
    assert a == b and len(a) == 3 and a[0] == "gh:9"


def hn_post(points, comments, kind="launch_hn", days=10):
    return {"kind": kind, "points": points, "comments": comments, "created_at": iso(days), "author": "a",
            "source_url": "https://news.ycombinator.com/item?id=1", "title": "Launch HN: Acme (YC S26)", "text": ""}


def test_strong_launch_without_a_repo_is_not_buried():
    # A front-page Launch HN with no repo should match a repo gaining about 40 stars a day.
    launch = score(entity(id="dom:acme.ai", hn=[hn_post(201, 66)], domains=["acme.ai"]))["components"]["traction"]
    repo_only = score(entity(repos=[repo(400, 10)]))["components"]["traction"]
    assert launch["points"] >= repo_only["points"] - 1
    assert "201 points" in launch["why"]


def test_small_show_hn_earns_little():
    small = score(entity(hn=[hn_post(16, 4, kind="show_hn")]))["components"]["traction"]["points"]
    big = score(entity(hn=[hn_post(201, 66)]))["components"]["traction"]["points"]
    assert small < big / 3


def test_both_channels_beat_one():
    one = score(entity(repos=[repo(400, 10)]))["components"]["traction"]["points"]
    two = score(entity(repos=[repo(400, 10)], hn=[hn_post(150, 40)]))["components"]["traction"]["points"]
    assert two > one and two <= CAPS["traction"]


def test_old_org_is_marked_down():
    r = repo(400, 10)
    r["owner_profile"]["created_at"] = iso(3 * 365)
    st = score(entity(repos=[r]))["components"]["stage"]
    assert st["points"] < 0 and "years old" in st["why"]


def test_named_funding_round_is_marked_down():
    e = entity(repos=[repo(400, 10)], domains=["acme.ai"],
               homepage_text="Acme raised a $40M Series B led by Big Fund to scale production.")
    st = score(e)["components"]["stage"]
    assert st["points"] == -25 and "Series B" in st["why"]


def test_seed_round_is_not_marked_down():
    e = entity(repos=[repo(400, 10)], homepage_text="We raised a $3M seed round to build the first arms.")
    assert score(e)["components"]["stage"]["points"] == 0


def test_personal_repo_with_no_company_sign_is_marked_down():
    st = score(entity(repos=[repo(400, 10, owner_type="User")]))["components"]["stage"]
    assert st["points"] < 0 and "personal repo" in st["why"]


def test_model_stage_label_counts_only_when_its_quote_was_verified():
    base = dict(repos=[repo(400, 10)], domains=["acme.ai"])
    lab = {"label": "later_stage", "quote": "Backed by leading investors since 2019", "source_id": "S4"}
    unverified = score(entity(**base, analysis={"stage": {**lab, "verified": False}}))
    verified = score(entity(**base, analysis={"stage": {**lab, "verified": True}}))
    assert unverified["components"]["stage"]["points"] == 0
    assert verified["components"]["stage"]["points"] == -25
    assert "S4" in verified["components"]["stage"]["why"]
    assert verified["total"] == round(unverified["total"] - 25, 1)


def test_stage_takes_the_strongest_flag_not_the_sum():
    r = repo(400, 10)
    r["owner_profile"]["created_at"] = iso(4 * 365)
    lab = {"label": "later_stage", "quote": "q q q q", "source_id": "S1", "verified": True}
    st = score(entity(repos=[r], analysis={"stage": lab}))["components"]["stage"]
    assert st["points"] == -25
