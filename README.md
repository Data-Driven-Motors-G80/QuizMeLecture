# QuizMeLecture

QuizMeLecture is a small Flask web app that pulls the text out of lecture slides. You upload a PDF or PowerPoint file, and it gives you back the text page by page (or slide by slide, including speaker notes) as JSON, Markdown, or plain text.

It is the first step of a study tool: the plan is to turn the extracted text into flashcards and practice quizzes.

## Features

- Drag-and-drop upload for `.pdf` and `.pptx` files
- Text extraction with `pdfplumber` (PDF) and `python-pptx` (slides and speaker notes)
- Export as JSON, Markdown, or plain text
- A command-line version in `lecture_scraper.py` for processing one file or a whole folder

## Run it locally

Requires Python 3.10 or newer.

```bash
git clone https://github.com/Data-Driven-Motors-G80/QuizMeLecture.git
cd QuizMeLecture
python -m venv .venv
source .venv/bin/activate        # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py
```

Then open http://localhost:5000 and drop in a lecture file.

To use the command-line version instead:

```bash
python lecture_scraper.py path/to/lecture.pdf --format md
```

Output is written to `scraped_lectures/` (ignored by git).

## API

| Route | Method | What it does |
| --- | --- | --- |
| `/` | GET | Serves the upload page (`index.html`) |
| `/upload` | POST | Takes a file in the `file` form field and returns the extracted content as JSON |
| `/process` | POST | Placeholder, not implemented yet |
| `/download/<filename>` | GET | Placeholder, returns 501 for now |

Uploaded files are processed and deleted right away; nothing is stored on the server.

## Roadmap

- Generate flashcards from the extracted text
- Generate practice quizzes with answer checking
- Finish the `/process` and `/download` routes

## Tech stack

Python, Flask, Flask-CORS, pdfplumber, PyPDF2, python-pptx, HTML/CSS/JavaScript
