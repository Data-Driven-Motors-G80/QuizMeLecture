from study_agent.documents import LectureIndex, tokenize

from .fakes import LECTURE


def test_tokenize_drops_stopwords_and_stems_plurals():
    assert tokenize("The lenses of the eyes") == ["lens", "eye"]
    assert "20" in tokenize("Visual acuity of 20/20")
    assert "1.50" in tokenize("a +1.50 D add")


def test_search_ranks_the_page_that_mentions_the_terms():
    hits = LECTURE.search("concave lens myopia")
    assert hits[0][0].source_id == "page-2"


def test_search_with_no_matching_terms_returns_nothing():
    assert LECTURE.search("glaucoma intraocular pressure") == []
    assert LECTURE.search("the of and") == []


def test_get_is_case_insensitive_and_tolerates_spaces():
    assert LECTURE.get(" PAGE-3 ").label == "Page 3"
    assert LECTURE.get("page-99") is None


def test_support_is_high_for_text_on_the_cited_page():
    score, missing, conflicting = LECTURE.support("Corrected with a concave (minus) lens", ["page-2"])
    assert score == 1.0 and missing == [] and conflicting == []


def test_support_is_low_when_the_wrong_page_is_cited():
    score, missing, _ = LECTURE.support("Corrected with a concave (minus) lens", ["page-3"])
    assert score < 0.6
    assert "concave" in missing


def test_support_flags_a_swapped_fact_even_when_most_words_match():
    # Regression: this scored 0.6 on coverage alone and was accepted.
    score, _, conflicting = LECTURE.support("Myopia is corrected with a convex (plus) lens.", ["page-2"])
    assert score >= 0.5
    assert "convex" in conflicting


def test_support_treats_words_the_lecture_never_uses_as_paraphrase():
    _, missing, conflicting = LECTURE.support("Distance vision is blurry in myopia", ["page-2"])
    assert missing == ["blurry"] and conflicting == []


def test_outline_lists_every_source_with_its_first_line():
    outline = LECTURE.outline()
    assert "page-2: Myopia" in outline
    assert outline.count("\n") == len(LECTURE) - 1


def test_from_extracted_handles_pdf_and_pptx_shapes_and_skips_blank_pages():
    pdf = LectureIndex.from_extracted(
        {"file_name": "a.pdf", "pages": [{"page_number": 1, "combined": "Cornea"}, {"page_number": 2, "text": None}]}
    )
    assert [c.source_id for c in pdf.chunks] == ["page-1"]

    pptx = LectureIndex.from_extracted(
        {"file_name": "b.pptx", "slides": [{"slide_number": 4, "text": "Tear film", "notes": "Three layers"}]}
    )
    assert pptx.get("slide-4").text == "Tear film\nSpeaker notes: Three layers"
