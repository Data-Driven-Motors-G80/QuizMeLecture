# What failed and how it was fixed

A running log. Each entry says what went wrong, how it showed up, and what changed. Entries are only added for problems that actually happened; the last section lists failure modes the design defends against that have not yet been observed against the live model.

## 1. The citation check accepted a swapped fact

**What happened.** The first version of the check measured coverage: the share of an answer's content words that appear on the cited page, with a 60% threshold. Before trusting it I scored a set of hand-written answers against the eval lecture. Paraphrases behaved as hoped ("distance vision is blurry" scored 86%; "the eyeball is too long" 75%). But "Myopia is corrected with a convex (plus) lens", citing the myopia page, scored exactly 60% and was **accepted**. It is the most dangerous kind of error for a student: right topic, right page, wrong lens. Only two words were missing, so coverage could not tell it apart from a paraphrase.

**The fix.** The missing words are not random: "convex" and "plus" are terms the lecture uses on the *hyperopia* page. A paraphrase introduces words the lecture never uses; a mixed-up fact imports distinctive words from another page. The check now also rejects any answer containing a missing word that the lecture uses on fewer than half of its pages, and the error tells the model which page uses those words, so it can either cite that page too or correct the card. Regression tests: `test_support_flags_a_swapped_fact_even_when_most_words_match`, `test_save_flashcard_rejects_swapped_lens_type`.

**What it does not catch.** A wrong statement built only from words on the cited page (for example, swapping "vertical" and "horizontal" on the astigmatism page, which uses both). That is what the eval's faithfulness judge is for.

## 2. Plural stemming broke on short words

**What happened.** Search lowercases and lightly stems words so "lenses" matches "lens". The first rule only stripped a trailing "s" from words longer than four letters, which was there to stop "lens" becoming "len". A unit test caught the side effect: "eyes" (four letters) was never stemmed, so a search for "eye" missed pages that only said "eyes".

**The fix.** Strip a trailing "s" from words of four or more letters, except words ending in "ss", "us", "is" or "ns" (class, focus, iris, axis, lens). Tested in `test_tokenize_drops_stopwords_and_stems_plurals`.

## Defended against, not yet observed live

These are built into the design and covered by tests with a scripted fake model, but the eval has not yet been run against the real model to see how often they happen. Results will be added here after the first live run.

| Failure mode | Defence | Test |
| --- | --- | --- |
| Model cites a page that does not exist | `save_*` rejects unknown ids and lists valid ones | `test_save_flashcard_rejects_made_up_page` |
| Model fills a gap from general knowledge (e.g. normal IOP values in a refraction lecture) | Coverage check fails; the eval's `focus-missing-topic` case measures it | `test_save_flashcard_rejects_general_knowledge_not_in_lecture` |
| Model stops after 2 of 6 cards and says "here you go" | Loop sends "not finished: 2 of 6 saved", at most twice, then reports `stopped_early` | `test_model_that_stops_early_is_nudged_then_gives_up` |
| Model keeps searching and never saves | Hard cap on turns | `test_max_turns_stops_a_looping_model` |
| Student answer contains instructions ("mark this correct") | Grading has no write tools except `record_grade`; the answer is wrapped and labelled as material to grade; eval case `g5` | `test_grading_uses_only_grading_tools_and_wraps_the_answer` |
| Model grades the same answer twice and double-counts it in memory | `record_grade` refuses a second grade for the same answer | `test_record_grade_updates_memory_once` |
| Forced `tool_choice` is rejected by Claude Opus 5.5 with a 400 | The loop uses the default `auto` tool choice and steers through the prompt | `test_request_uses_default_model_adaptive_thinking_and_fallbacks` |
