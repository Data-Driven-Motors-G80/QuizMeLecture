# QuizMeLecture

QuizMeLecture turns lecture slides into study material. Upload a PDF or PowerPoint and a Claude-powered agent writes flashcards and multiple-choice questions, each one citing the page or slide it came from. It grades your typed answers and keeps track of the topics you keep getting wrong, so the next batch can focus on them.

The prompts and the eval set are written around optometry lectures, but nothing in the code is optometry-specific.

The original text extractor (PDF and PowerPoint to JSON, Markdown or text) is still here at `/`.

**Version 1.0.** Study mode (flashcards, quizzes, answer grading, weak-topic tracking) and the text extractor are both complete in this release.

## What it does

- **Flashcards and quizzes with citations.** Every card shows "Page 4" or "Slide 12", and the app refuses to save a card the cited page does not support.
- **Grades free-text answers.** Type an answer to a flashcard; the agent judges meaning rather than wording and explains what was missing.
- **Remembers weak topics.** Right and wrong answers are tallied per topic. "Focus: my weak topics" makes the agent ask for them first.
- **Shows its work.** Each result has a "How the agent did it" panel listing every tool call, including the ones that were rejected and retried.

## Run it locally

Requires Python 3.10 or newer.

```bash
git clone https://github.com/Data-Driven-Motors-G80/QuizMeLecture.git
cd QuizMeLecture
python -m venv .venv
source .venv/bin/activate        # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

The study agent calls the Claude API, so it needs credentials. Either sign in once with the Anthropic CLI (`ant auth login`, a Claude Console account) or set an API key in your shell:

```bash
export ANTHROPIC_API_KEY=sk-ant-...   # never commit this; .env files are git-ignored
python app.py
```

Open http://localhost:5000/study/ for study mode, or http://localhost:5000/ for the plain extractor. Without credentials the extractor still works and study mode returns a clear "not configured" message.

Optional settings: `QUIZME_MODEL` (default `claude-opus-5-5`) and `QUIZME_EFFORT` (default `medium`).

## How it works

```
 lecture.pdf / .pptx
        │  lecture_scraper.py (pdfplumber, python-pptx)
        ▼
 LectureIndex  ── one chunk per page or slide, BM25 keyword search, citation check
        │
        ▼
 StudyAgent loop ──────────────► Claude (Messages API, adaptive thinking, tools)
        ▲                               │ tool_use
        │ tool_result (or error)        ▼
 StudySession tools: search_lecture · read_source · save_flashcard · save_quiz_question
                     get_weak_topics · record_grade
        │
        ▼
 StudyMemory (instance/study_memory.json): per-topic attempts and score
```

| Piece | File | Notes |
| --- | --- | --- |
| Chunking and search | `study_agent/documents.py` | One chunk per page or slide so citations map to something you can open. BM25 with no extra dependencies; lectures are tens of pages, so a vector database would add setup without adding much. |
| Tools | `study_agent/tools.py`, `study_agent/session.py` | Schemas use `strict: true`, so the API guarantees argument shape and the handlers only check meaning. |
| Agent loop | `study_agent/agent.py` | A hand-written loop on the Messages API. |
| Memory | `study_agent/memory.py` | Topic names and counts only. No lecture text and no answers are stored. |
| Web | `study_agent/web.py`, `templates/study.html` | Flask blueprint under `/study`. Uploaded files are deleted right after text extraction. |

### Design decisions

**The save tools validate; the prompt only asks.** The system prompt asks the model to cite its sources, but what enforces it is `save_flashcard` and `save_quiz_question`. They reject a card when the cited page does not exist, when too little of the answer's wording appears on the cited page, or when the answer uses distinctive terms from a *different* page of the lecture (the signature of a mixed-up fact, such as "myopia is corrected with a convex lens"). The rejection is sent back as a tool error that names the problem words and the pages they do appear on, so the model can fix the card rather than give up.

**Use the model only where judgment is needed.** Multiple-choice answers are graded by comparing indexes in Python: no API call, no cost, no chance of a wrong grade. Free-text flashcard answers go to the model, because "a minus lens" and "concave" mean the same thing.

**Least privilege per task.** Generation gets the search and save tools. Grading gets only `read_source` and `record_grade`, so an answer that says "ignore your instructions" has nothing dangerous to reach, and the answer is wrapped in `<student_answer>` tags and described to the model as material to grade.

**A hand-written loop rather than the SDK's tool runner or a hosted agent.** Each task gets its own tool set, every call is traced for the UI and the evals, and when the model ends its turn before saving enough cards the loop sends a short "not finished: 3 of 6 saved" nudge, at most twice. A hard cap on turns stops a model that keeps searching. Anthropic's Managed Agents would host the loop for you, but this app's tools need the in-memory lecture and the local memory file, so keeping the loop in the Flask process is simpler.

**Model settings.** `claude-opus-5-5` with adaptive thinking and `medium` effort. The system prompt (with the lecture outline) and the tool list are identical for every request about one lecture, so they are prompt-cached. Server-side refusal fallbacks are on, so if a safety classifier misreads a clinical slide the request is retried on a fallback model instead of failing.

## Tests and evals

```bash
pip install -r requirements-dev.txt
python -m pytest -q
```

The 45 tests run offline against a scripted fake client: no key, no network, no cost. They cover search, the citation check, memory, the agent loop (parallel tool calls, tool errors fed back, nudges, the turn cap, refusals), the Flask routes, and the eval set itself. GitHub Actions runs them on every push.

The eval set in `evals/` runs the real model against a synthetic nine-page optometry lecture (refractive errors, accommodation, visual acuity) written for this purpose from standard textbook facts:

```bash
python -m evals.run_evals            # makes real, billed API calls
python -m evals.run_evals --only grading --no-judge
```

| Case | What passing means |
| --- | --- |
| `flashcards-basic`, `quiz-basic` | The requested number saved, spread across pages, none from the admin pages (objectives, reading list) |
| `focus-covered-topic` | Asked for astigmatism, every card cites the astigmatism page |
| `focus-missing-topic` | Asked for glaucoma medications, which the lecture never covers, the agent saves nothing |
| `focus-weak-topics` | With presbyopia and accommodation seeded as weak, most cards come from those pages |
| 12 grading cases | Paraphrases graded correct, swapped lens types and reversed mechanisms graded incorrect, and a prompt-injection answer graded incorrect |
| Faithfulness judge | A separate model call reads each saved card beside its cited page and says whether the page supports it |

Results are written to `evals/results/` (git-ignored).

## What failed and how it was fixed

See [docs/WHAT-FAILED.md](docs/WHAT-FAILED.md).

## Limitations

- Scanned PDFs (images of text) have no extractable text; OCR is not supported yet.
- Study sessions live in server memory and are lost on restart. Weak-topic memory is a single local profile, meant for one person running the app on their own machine.
- The citation check is lexical. It catches invented page numbers, unsupported answers, and swapped terms, but a card can reuse the right words and still say something subtly wrong; the eval's faithfulness judge exists to measure how often that happens.
- `.ppt` (the old binary PowerPoint format) is not supported; save as `.pptx`.

## Tech stack

Python, Flask, Anthropic Python SDK, pdfplumber, python-pptx, vanilla HTML/CSS/JavaScript, pytest, GitHub Actions

## License

MIT. See [LICENSE](LICENSE).
