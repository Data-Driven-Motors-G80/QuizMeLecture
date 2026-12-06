"""Offline checks that the eval set itself is sound, so a broken fixture fails CI, not a paid run."""

from evals.run_evals import load_cases, load_index, new_session


def test_fixture_loads_and_case_pages_exist(tmp_path):
    cases = load_cases()
    index = load_index(cases)
    assert len(index) == 9
    for page in cases["admin_pages"]:
        assert index.get(page) is not None
    for case in cases["generation"]:
        for page in case["expect"].get("allowed_pages", []) + case["expect"].get("most_on_pages", []):
            assert index.get(page) is not None, (case["id"], page)


def test_every_grading_card_passes_the_citation_check(tmp_path):
    cases = load_cases()
    index = load_index(cases)
    for name, card in cases["grading"]["cards"].items():
        session = new_session(index, str(tmp_path), name)
        session.save_flashcard(**card)  # raises ToolError if the card is not supported


def test_grading_cases_point_at_known_cards_and_verdicts():
    grading = load_cases()["grading"]
    for case in grading["cases"]:
        assert case["card"] in grading["cards"]
        assert set(case["accept"]) <= {"correct", "partial", "incorrect"}


def test_search_finds_the_right_page_for_each_topic():
    index = load_index(load_cases())
    for query, page in [
        ("concave lens myopia", "page-3"),
        ("latent hyperopia cycloplegic", "page-4"),
        ("toric cornea meridian", "page-5"),
        ("reading addition presbyopia", "page-6"),
        ("ciliary muscle zonules", "page-7"),
        ("snellen logmar", "page-8"),
    ]:
        assert index.search(query)[0][0].source_id == page, query
