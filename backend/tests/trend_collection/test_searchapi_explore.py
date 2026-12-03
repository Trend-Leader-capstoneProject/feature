"""Synthetic-only Explore contract regression; no provider requests."""

import pytest

from app.trend_collection.searchapi_explore import (
    CATEGORIES,
    GROUPS,
    ExploreError,
    classify_topic,
    evidence_order,
    parameters,
    parse_related_topics,
    select_for_review,
)


def row(key, title, kind, score=100, *, rising=False, position=1):
    return {
        "id": f"/m/{key}", "title": title, "type": kind,
        "position": position,
        "value": f"+{score:,}%" if rising else str(score),
        "extracted_value": score,
    }


def payload(root="IT_DIGITAL", *, top=None, rising=None):
    return {
        "search_metadata": {"status": "Success"},
        "search_parameters": parameters(root),
        "related_topics": {
            "top": [] if top is None else top,
            "rising": [] if rising is None else rising,
        },
    }


@pytest.mark.parametrize("root", CATEGORIES)
def test_fixed_parameters(root):
    assert parameters(root) == {
        "engine": "google_trends", "data_type": "RELATED_TOPICS",
        "geo": "KR", "cat": str(CATEGORIES[root]), "time": "now 7-d",
    }
    assert sum(group.count(root) for group in GROUPS) == 1


@pytest.mark.parametrize("field,value", [
    ("geo", "US"), ("cat", 41), ("time", "now 1-d"),
    ("data_type", "RELATED_QUERIES"), ("q", "arbitrary"), ("gprop", "news"),
])
def test_parameter_binding(field, value):
    data = payload()
    data["search_parameters"][field] = value
    with pytest.raises(ExploreError, match="EXPLORE_PARAMETERS_MISMATCH"):
        parse_related_topics(data, root="IT_DIGITAL")


def test_missing_group_is_not_empty_result():
    data = payload()
    del data["related_topics"]["top"]
    with pytest.raises(ExploreError, match="EXPLORE_GROUP_INVALID"):
        parse_related_topics(data, root="IT_DIGITAL")


def test_invalid_rows_and_cross_group_identity():
    top = row("device", "Demo Phone", "Smartphone")
    rising = row("device", "Demo Phone", "Smartphone", 6500, rising=True)
    rising["value"] = "Breakout"
    bad = row("bad", "Invalid", "Smartphone")
    bad["extracted_value"] = True
    report = parse_related_topics(
        payload(top=[top, bad], rising=[rising]), root="IT_DIGITAL",
    )
    assert report.invalid_rows == 1
    assert report.top[0].identity == report.rising[0].identity
    assert not report.conflicting_ids
    assert select_for_review(
        report, independently_eligible_ids=frozenset({"/m/device"}),
    ) == report.rising


def test_same_title_different_identity_and_type_collision_blocked():
    a = row("a", "Demo Phone", "Smartphone")
    b = row("b", "demo phone", "Smartphone", position=2)
    c = row("a", "Demo Phone", "Video game", 100, rising=True)
    report = parse_related_topics(
        payload(top=[a, b], rising=[c]), root="IT_DIGITAL",
    )
    assert report.conflicting_ids == {"/m/a", "/m/b"}
    assert not select_for_review(
        report, independently_eligible_ids=frozenset({"/m/a", "/m/b"}),
    )


def test_proposals_not_automatic_game_eligibility():
    game = row("game1", "Demo Quest", "Video game")
    report = parse_related_topics(payload("GAME", top=[game]), root="GAME")
    topic = report.top[0]
    assert classify_topic(topic, root="GAME").reason == "NEEDS_GAME_EVIDENCE"
    assert classify_topic(topic, root="IT_DIGITAL").reason == "CATEGORY_CONFLICT"
    assert not select_for_review(report, independently_eligible_ids=frozenset())


@pytest.mark.parametrize("root,title,kind,category", [
    ("FOOD", "Kimchi-buchimgae", "Pancake", ("FOOD", "한식")),
    ("IT_DIGITAL", "Demo Phone", "Smartphone", ("IT_DIGITAL", "모바일·스마트폰")),
    ("FASHION", "Winter Coat", "Topic", ("FASHION", "의류")),
    ("BEAUTY", "Perfume", "Topic", ("BEAUTY", "향수")),
    ("ENTERTAINMENT", "Demo Film", "2026 film", ("ENTERTAINMENT", "영화")),
])
def test_category_proposals(root, title, kind, category):
    report = parse_related_topics(
        payload(root, top=[row("sample", title, kind)]), root=root,
    )
    assert classify_topic(report.top[0], root=root).category == category


@pytest.mark.parametrize("rising_count", [0, 1, 2, 3, 4, 5, 8])
def test_selection_cap_and_rising_priority(rising_count):
    top = [row(f"t{i}", f"Phone T{i}", "Smartphone", position=i + 1)
           for i in range(8)]
    rising = [row(f"r{i}", f"Phone R{i}", "Smartphone", 100, rising=True,
                  position=i + 1) for i in range(rising_count)]
    report = parse_related_topics(payload(top=top, rising=rising), root="IT_DIGITAL")
    selected = select_for_review(
        report, independently_eligible_ids=frozenset(
            t.topic_id for t in report.top + report.rising
        ),
    )
    assert len(selected) == 5
    assert sum(t.group == "top" for t in selected) == max(0, 5 - rising_count)
    assert selected[:min(rising_count, 5)] == report.rising[:5]


@pytest.mark.parametrize("invalid", [[], {}, True, None])
def test_malformed_rising_label_is_counted_not_raised(invalid):
    item = row("invalid", "Demo Phone", "Smartphone", 150, rising=True)
    item["value"] = invalid
    report = parse_related_topics(payload(rising=[item]), root="IT_DIGITAL")
    assert report.invalid_rows == 1
    assert not report.rising


def test_documented_optional_position_and_values_alias():
    item = row("sample", "Demo Phone", "Smartphone")
    del item["position"]
    item["values"] = item.pop("value")
    report = parse_related_topics(payload(top=[item]), root="IT_DIGITAL")
    assert report.top[0].position == 1


def test_series_is_not_an_individual_game():
    report = parse_related_topics(
        payload("GAME", top=[row("series", "Fixture Series", "Video game series")]),
        root="GAME",
    )
    decision = classify_topic(report.top[0], root="GAME")
    assert decision.category is None
    assert decision.reason == "GAME_SERIES_EXCLUDED"
    assert not select_for_review(
        report, independently_eligible_ids=frozenset({"/m/series"}),
    )


def test_review_priority_preserves_group_and_display_rank():
    report = parse_related_topics(payload(
        rising=[
            row("broad", "Semiconductor", "Topic", 100, rising=True),
            row("firm", "Fixture Firm", "Software company", 100,
                rising=True, position=2),
            row("phone", "Fixture Phone", "Smartphone", 100,
                rising=True, position=3),
        ],
        top=[row("top", "Fixture Tablet", "Computer")],
    ), root="IT_DIGITAL")
    assert [t.topic_id for t in evidence_order(report)] == [
        "/m/firm", "/m/phone", "/m/broad", "/m/top",
    ]
    ids = frozenset(t.topic_id for t in report.rising + report.top)
    assert select_for_review(report, independently_eligible_ids=ids) == (
        report.rising + report.top
    )


@pytest.mark.parametrize("kind", ["Web site", "Website", "Web portal"])
def test_site_type_is_only_a_portal_proposal(kind):
    report = parse_related_topics(
        payload(top=[row("portal", "Fixture Portal", kind)]), root="IT_DIGITAL",
    )
    decision = classify_topic(report.top[0], root="IT_DIGITAL")
    assert decision.reason == "NEEDS_PORTAL_EVIDENCE"
    assert decision.category == ("IT_DIGITAL", "플랫폼·서비스")
    assert classify_topic(report.top[0], root="BEAUTY").category is None
    assert not select_for_review(report, independently_eligible_ids=frozenset())


def test_r15_selection_membership_uses_priority_but_keeps_provider_rank():
    rising = [
        row("broad", "Semiconductor", "Topic", rising=True, position=1),
        *[
            row(f"phone{i}", f"Fixture Phone {i}", "Smartphone",
                rising=True, position=i + 1)
            for i in range(1, 5)
        ],
        row("firm", "Fixture Firm", "Software company",
            rising=True, position=6),
    ]
    top = [row("topfirm", "Fixture Top Firm", "Software company")]
    report = parse_related_topics(
        payload(top=top, rising=rising), root="IT_DIGITAL",
    )
    selected = select_for_review(
        report, independently_eligible_ids=frozenset(
            item.topic_id for item in report.rising + report.top
        ),
    )
    assert selected == report.rising[1:]
    assert [item.position for item in selected] == [2, 3, 4, 5, 6]


def test_r15_broad_fallback_and_no_unverified_promotion():
    report = parse_related_topics(payload(
        rising=[row("broad", "Semiconductor", "Topic", rising=True)],
        top=[row("firm", "Fixture Firm", "Software company")],
    ), root="IT_DIGITAL")
    assert select_for_review(
        report, independently_eligible_ids=frozenset({"/m/broad"}),
    ) == report.rising
