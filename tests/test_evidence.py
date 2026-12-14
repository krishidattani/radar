from radar.evidence import Source, check_quote, clean_markdown, gate, normalize

README = Source("S1", "README", "https://github.com/acme/arm", (
    "Acme Arm is a  six-axis robot arm\nthat costs under $2,000 to build.\n"
    "We were previously at Boston Dynamics."), "2026-10-07T00:00:00+00:00")
BIO = Source("S2", "GitHub profile", "https://github.com/jane", "Jane Doe\nPhD student at CMU, robot learning",
             "2026-10-07T00:00:00+00:00")
SRCS = {"S1": README, "S2": BIO}


def test_real_quote_accepted():
    res = gate([{"field": "what", "text": "Builds a cheap arm.", "quote": "six-axis robot arm that costs under $2,000",
                 "source_id": "S1"}], SRCS)
    assert len(res.kept) == 1 and not res.dropped
    assert res.kept[0]["source_url"] == "https://github.com/acme/arm"


def test_whitespace_and_typography_normalized():
    q = "Acme Arm is a six-axis   robot arm"
    assert check_quote(q, README) is None
    assert normalize("it’s “fast”") == "it's \"fast\""


def test_fabricated_quote_rejected():
    res = gate([{"field": "founder", "text": "Ex-Tesla team.", "quote": "We were previously at Tesla Autopilot",
                 "source_id": "S1"}], SRCS)
    assert not res.kept and res.dropped[0]["reason"] == "quote not found in cited source"


def test_paraphrase_rejected():
    assert check_quote("a six axis robotic arm that costs under $2,000", README) is not None


def test_real_quote_from_wrong_source_rejected():
    # The quote exists, but in the bio, not in the README the claim cites.
    res = gate([{"field": "founder", "text": "PhD at CMU.", "quote": "PhD student at CMU, robot learning",
                 "source_id": "S1"}], SRCS)
    assert not res.kept and res.dropped[0]["reason"] == "quote not found in cited source"


def test_unknown_source_rejected():
    res = gate([{"field": "what", "text": "x", "quote": "Acme Arm is a six-axis robot arm", "source_id": "S9"}], SRCS)
    assert res.dropped[0]["reason"] == "unknown source id"


def test_too_short_quote_rejected():
    assert "shorter" in check_quote("robot arm", README)


def test_case_is_preserved():
    assert check_quote("ACME ARM IS A SIX-AXIS ROBOT ARM", README) is not None


def test_markdown_cleaned_for_quoting():
    md = "# Title\n\n[![badge](x.svg)](y)\n\nWe build **fast** [solvers](http://x) for chips.\n```\ncode\n```"
    t = clean_markdown(md)
    assert "We build fast solvers for chips." in t and "badge" not in t and "code" not in t


def test_claim_adding_a_name_the_source_never_mentions_is_rejected():
    from radar.evidence import gate, Source
    src = Source(id="hn1", kind="hn", url="https://news.ycombinator.com/item?id=1", label="Hacker News",
                 fetched_at="2026-10-07",
                 text="Brandon first encountered this while training embodied AI models for two-arm industrial cleaning robots.")
    claim = {"field": "founder", "source_id": "hn1",
             "text": "One founder worked at Jane Street, the other trained models for industrial cleaning robots.",
             "quote": "training embodied AI models for two-arm industrial cleaning robots"}
    res = gate([claim], {"hn1": src})
    assert not res.kept and "jane" in res.dropped[0]["reason"]


def test_product_name_from_cited_repo_is_allowed():
    from radar.evidence import gate, Source
    src = Source(id="r1", kind="readme", url="https://github.com/Hebbian-Robotics/hflow", label="README",
                 fetched_at="2026-10-07", text="an open source SDK for scalable multimodal data pipelines in robotics")
    claim = {"field": "build", "source_id": "r1", "text": "They build HFlow, an open source SDK for robotics data.",
             "quote": "an open source SDK for scalable multimodal data pipelines"}
    assert gate([claim], {"r1": src}).kept


# Harmless variants: the same characters with different separators or typography.
def _src(text, sid="S1"):
    return Source(sid, "README", "https://github.com/acme/x", text, "2026-10-07T00:00:00+00:00")


def test_phd_matches_ph_d_in_claim_and_quote():
    s = _src("Jane Doe, Ph.D. candidate at ETH Zurich working on legged robots.")
    res = gate([{"field": "founder", "text": "Jane is a PhD candidate at ETH Zurich.",
                 "quote": "Jane Doe, PhD candidate at ETH Zurich", "source_id": "S1"}], {"S1": s})
    assert res.kept, res.dropped
    # What is published is the page's own wording, not the model's copy.
    assert res.kept[0]["quote"] == "Jane Doe, Ph.D. candidate at ETH Zurich"


def test_multiplication_sign_matches_x():
    s = _src("A 4×2 array of ToF sensors on a 30×30 mm board.")
    res = gate([{"field": "what", "text": "A 4x2 sensor array on a 30x30 mm board.",
                 "quote": "A 4x2 array of ToF sensors", "source_id": "S1"}], {"S1": s})
    assert res.kept, res.dropped


def test_hyphenated_part_numbers_match():
    s = _src("Runs on an ESP-32 S3 with a LoRa radio and an e-paper screen.")
    res = gate([{"field": "what", "text": "Runs on an ESP32 with LoRa.",
                 "quote": "Runs on an ESP32 S3 with a LoRa radio", "source_id": "S1"}], {"S1": s})
    assert res.kept, res.dropped


def test_spaced_compound_and_thousands_separator_match():
    s = _src("An AI driven planner for CPU only machines, priced at $2000 per seat.")
    res = gate([{"field": "what", "text": "An AI-driven, CPU-only planner at $2,000 a seat.",
                 "quote": "AI driven planner for CPU only machines", "source_id": "S1"}], {"S1": s})
    assert res.kept, res.dropped


def test_ligatures_and_full_width_forms_fold():
    assert normalize("eﬃcient ＦＰＧＡ") == "efficient FPGA"


def test_decimal_point_is_not_a_separator():
    s = _src("Trained on 20T tokens with a team of ten people in six weeks.")
    res = gate([{"field": "why_now", "text": "Trained on 2.0T tokens.",
                 "quote": "Trained on 20T tokens with a team", "source_id": "S1"}], {"S1": s})
    assert not res.kept and "2.0" in res.dropped[0]["reason"]
    assert check_quote("Trained on 2.0T tokens with a team", s) is not None


def test_different_part_number_still_rejected():
    s = _src("Runs on an ESP-32 S3 with a LoRa radio and an e-paper screen.")
    res = gate([{"field": "what", "text": "Runs on an ESP8266.",
                 "quote": "Runs on an ESP-32 S3 with a LoRa radio", "source_id": "S1"}], {"S1": s})
    assert not res.kept and "esp8266" in res.dropped[0]["reason"]


def test_different_dimensions_still_rejected():
    s = _src("A 4×2 array of ToF sensors on a 30×30 mm board.")
    res = gate([{"field": "what", "text": "A 4x4 sensor array.",
                 "quote": "A 4x2 array of ToF sensors", "source_id": "S1"}], {"S1": s})
    assert not res.kept


def test_lone_number_cannot_be_assembled_from_neighbouring_words():
    s = _src("We tested 1 0 configurations across three weeks of field trials.")
    res = gate([{"field": "why_now", "text": "They tested 10 configurations.",
                 "quote": "configurations across three weeks of field trials", "source_id": "S1"}], {"S1": s})
    assert not res.kept


def test_loose_matching_does_not_ignore_case_or_words():
    s = _src("Jane Doe, Ph.D. candidate at ETH Zurich working on legged robots.")
    assert check_quote("jane doe, phd candidate at eth zurich", s) is not None
    assert check_quote("Jane Doe, PhD student at ETH Zurich", s) is not None


def test_stage_label_needs_a_verified_quote():
    from radar.agent import check_stage
    s = _src("Acme closed a $40M Series B in March and now has 120 employees across three sites.")
    ok = check_stage({"stage": "later_stage", "stage_quote": "closed a $40M Series B in March and now has",
                      "stage_source_id": "S1"}, {"S1": s})
    made_up = check_stage({"stage": "later_stage", "stage_quote": "raised a $40M Series B led by Sequoia",
                           "stage_source_id": "S1"}, {"S1": s})
    wrong_src = check_stage({"stage": "later_stage", "stage_quote": "closed a $40M Series B in March and now has",
                             "stage_source_id": "S2"}, {"S1": s})
    assert ok["verified"] and ok["source_url"] == s.url
    assert not made_up["verified"] and not wrong_src["verified"]
    assert not check_stage({"stage": "unclear", "stage_quote": "", "stage_source_id": ""}, {"S1": s})["verified"]


def test_markdown_blockquotes_and_escapes_are_cleaned():
    md = "> Jaegul Choo 1, Hojoon Lee 2\n>\n> 1 KAIST AI, 2 Holiday Robotics\n\n(\\* equal contribution)"
    t = clean_markdown(md)
    assert ">" not in t and "\\*" not in t and "(* equal contribution)" in t


def test_stray_backslash_line_break_in_a_bio_is_a_separator():
    s = _src("PhD ML@gatech \\\\\r\n\r\nECE Ohio State '18")
    assert check_quote("PhD ML@gatech \\ ECE Ohio State '18", s) is None
