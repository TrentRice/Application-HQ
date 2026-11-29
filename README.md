# Application HQ

A personal job-search app for sports analytics and data science roles. It finds relevant jobs, judges how well each one fits your experience, tracks your applications, and writes a tailored **one-page** resume and cover letter for any posting.

It runs locally on your own computer as a [Streamlit](https://streamlit.io) app and uses Claude through your existing Claude subscription. No paid API key is needed.

## What it does

| | |
|---|---|
| **Finds jobs** | Checks 37 job boards from MLB, NHL, NFL and PWHL teams, league offices and sports-tech companies every day, runs keyword searches for roles elsewhere, and adds any posting you're viewing in one click with a browser button. |
| **Judges fit** | Scores each job 0–100 against your experience by meaning and by keywords, shows which of your bullets matches each requirement and where the gaps are, checks degree and years-of-experience lines against your profile, and detects experience level and salary. It learns which posting lines are real requirements from your own labels. A Claude fit review gives an honest verdict and an application tip. |
| **Shows the market** | Which skills your postings ask for most, what those jobs pay, and which of those skills are missing from your bullet bank. |
| **Tracks applications** | Statuses from *saved* to *offer*, applied dates, notes, and follow-up reminders. |
| **Writes applications** | A one-page resume and a cover letter tailored to the posting, built only from your real experience, with every bullet following one formula: **[action verb] [what you did] [with what tools or methods], [impact, ideally quantified]**. |

A typical week: open the app and new jobs from the daily check are waiting. Skim them by score, level and salary, run a Claude review on the promising ones, click **Tailor** to get the resume and cover letter, and mark the job *applied*. The app reminds you to follow up after two weeks. Now and then, check the Skills tab for skills your postings keep asking for that your bullet bank doesn't mention yet.

## The app

Run `streamlit run app.py` and open http://localhost:8501. It has four tabs.

### Jobs

Your job feed and application tracker.

- **Job list:** a sortable table with relevance score, title, organization, location, experience level, salary, status, Claude's verdict, applied date and source. Filter by status, level (defaults to Entry, Mid and Unclear) and minimum score.
- **Tracking summary:** saved, applied, interviewing, offers and follow-ups due, with a ⏰ reminder for applications that have had no update for 14 days.
- **Job page** (click a row):
  - relevance score, requirements matched, level (with the reason) and salary;
  - **where your experience matches:** each requirement next to the bullet from your bank that covers it, and why (meaning, shared keywords such as *"shares etl, load"*, or a tool you've used such as *"uses SQL"*);
  - **education & experience:** degree and years-of-experience lines checked against your education and job dates (✅ meets, ⚠️ in progress or a specific field, ❌ short);
  - **possible gaps:** requirements you don't match, plus tools the posting names that appear nowhere in your experience (e.g. Stan, PyMC);
  - **all requirements, line by line,** each with a **✅ counts / 🚫 doesn't count** toggle (see [Line labels](#judging-fit));
  - **not counted:** lines left out of the score, with the reason: company values, headings, job details ("Reports to:", "FLSA status:"), hiring-process and pay text, locations, intros, *marked by you*, or *not a requirement (learned)*. Conditions such as schedule, travel or work authorization are flagged ⚠ for you to check;
  - **🤖 Review fit with Claude:** see [Judging fit](#judging-fit);
  - status, applied date and notes;
  - **✏️ Edit:** fix the title, organization or location, or paste the full description, which rescores the job;
  - **✨ Tailor resume & cover letter:** generates both documents for this job, with downloads named after it (e.g. `YourName_Resume_Company_Role.docx`).
- **🔄 Check for new jobs**, **Coverage** (which organizations are collected automatically and why the others aren't), **➕ Add a job** (paste one manually), and **🔖 setup** for the browser button.

### Skills

The skills your job postings ask for most: share of postings, number of postings, and the median annualized salary of those that list pay, with each bar colored by whether the skill appears in your bullet bank. Filter by level, job type (read from the posting: full-time, internship, seasonal and so on), status and skill category. A table view lists every skill (`hq/skills.py`).

### Generate

Paste any job description and get the tailored resume and cover letter directly, without adding the job to your list. Includes a resume check: how full the page is, anything trimmed to fit, and bullets that could be stronger.

### What's stored

Everything the generator can draw on: your header, education, skill pools, and every job and project fact from your bullet bank, grouped by sub-heading. Facts without a number are flagged ⚠. **Sync bullet bank now** re-reads your Word document.

The **🧠 Line classifier** section shows how many lines you've labeled, whether the classifier is in use and how it compares with the built-in rules, the wording it has learned means "doesn't count", and a **Train now** button.

## Finding jobs

### Where jobs come from

1. **Organization job boards (daily).** `data/job_sources.md` lists the organizations to watch. Their postings are read through official public job-board APIs: Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee and Teamtailor. Teams' own Workday careers sites are read only where their `robots.txt` allows it, and that's re-checked on every run. Some teams have several boards (e.g. the Athletics' and Phillies' separate baseball-operations and business boards), and some post through a parent company (e.g. Monumental Sports for the Capitals).
2. **Keyword searches (daily, optional).** With a free [Adzuna](https://developer.adzuna.com) developer key, the keyword searches in `data/job_sources.md` (e.g. "sports data scientist", "baseball analyst") find roles at organizations not on the list. Results must show a sports connection, and they're labeled *adzuna*. Adzuna provides only a short preview of each description, so paste the full posting under **✏️ Edit** for an accurate score.
3. **The "Add to Application HQ" browser button.** A bookmarklet that sends the job you're viewing, on any site, to a pre-filled "Add this job" form in the app. It reads only the page in front of you, only when you click it, and sends it only to the app on your computer. Install it from the 🔖 section of the Jobs tab. It's how postings from TeamWork Online and LinkedIn get in.
4. **Manual entry:** ➕ **Add a job** on the Jobs tab.

**LinkedIn, WorkInSports and TeamWork Online are never contacted automatically.** Their terms or bot protection don't allow it. Many pro teams post only on TeamWork Online, so its email job alerts plus the browser button are the way to cover them.

### Filters

Collected jobs are kept only if they pass the rules in `data/job_sources.md`, which you can edit:
- **Title filter:** *keep* words (data, analyst, research, R&D, …), *drop* words (sales, coach, accounts payable, …), and an *always drop* list (professor, lecturer, …). Titles containing "data" or "machine learning" are kept even with a drop word, unless they hit the always-drop list.
- **Location:** United States only, on by default. A job counts as US if any of its locations is in the US. Unclear ones like "Remote" are judged from the posting.
- **Duplicates:** the same job posted for several locations, or listed under two company names, is kept once.

Jobs you add yourself are never filtered.

### The daily check

New jobs are collected about once a day, when your computer logs in or when you open the Jobs tab and the last check is over 20 hours old. It runs in the background and takes about 20 seconds, and only one check ever runs at a time. **🔄 Check for new jobs** runs one on demand.

To find each organization's job board after editing your list, run `python -m hq.job_boards discover`. Results are saved in `data/job_boards.json`, which you can edit by hand: add boards discovery missed, list several boards for one organization, add a display `label`, or skip one. Entries marked `"manual": true` are never changed by discovery.

## Judging fit

**Relevance score (0–100, free and instant).** The posting is split into lines. Lines that aren't skill requirements are set aside (see *Which lines count* below), and each remaining requirement is matched to the closest bullet in your bank. The score averages how well your experience covers the posting's strongest half of its requirements, so long postings don't score higher just for being long. It measures how closely a posting overlaps with your bullets, not how much you'd want the job, so use it to sort and the Claude review to decide.

**How a requirement is matched to a bullet.** Every bullet is compared with the requirement, and the highest combined similarity wins:
1. **Meaning:** both are embedded with a sentence-embedding model (`all-MiniLM-L6-v2`) and compared by cosine similarity. A bullet's embedding also includes its job or project title, sub-heading, tools, impact and keywords.
2. **Keywords:** a bullet gets a bonus of up to +0.2 when it contains at least 35% of the line's specific words, weighted by how rare each word is across your postings (tf-idf). "ETL" or "Statcast" counts; filler like "experience" or "skills" never does. Words are stemmed, so "modeling" and "models" match, and at least two must be shared (`hq/lexical.py`).
3. **Matched or not:** a combined similarity of 0.40 or more counts as matched. A line below that which names a tool you've used ("R or Python", "SQL") still counts, linked to the most relevant bullet that uses the tool.

**Which lines count.** Built-in rules set aside headings, job details, hiring-process and pay text, locations, intros, company-values text and conditions. Degree and years-of-experience lines are checked against your profile instead of your bullets.

**Line labels and the line classifier.** Each line on a job page has a ✅ counts / 🚫 doesn't count toggle. Your label applies wherever that line appears, rescores those jobs immediately, and always wins. Once you've labeled 150 lines (at least 25 of each kind), a logistic regression is trained on each line's embedding and its word and phrase tf-idf, with the lines the rules classify confidently as extra examples. It's evaluated with cross-validation grouped by job, so it's always tested on postings it hasn't seen, and it replaces the rules only if it finds "doesn't count" lines better (F1). Even then it decides only when it's at least 60% sure. It retrains every 25 new labels and with the daily check (`hq/line_model.py`).

**Level and salary (free).** The experience level (Intern, Entry, Mid, Senior, Lead/Manager, Director+, or Unclear) is read from the title, or else from the years of experience the posting asks for. Salary is detected from the posting ("$70,000 - $90,000 annually" becomes `$70,000–$90,000/yr`; budget figures are ignored), and you can edit it.

**Claude fit review (one request on your Claude plan, on demand).** Claude reads the posting and your whole bullet bank and returns:
- a verdict: 🟢 *strong fit* / 🟡 *worth applying* / 🟠 *stretch* / 🔴 *skip*;
- what you clearly meet, each tied to specific experience;
- the real gaps;
- which experiences to lead with;
- one concrete application tip.

The review is saved with the job, and **Tailor** then leads with those experiences.

## Writing the resume and cover letter

```
Word bullet bank (data/*.docx) ──sync──► data/profile.json  (new/edited bullets split into formula parts)
                                                │
data/profile.json ──► vector index (ChromaDB, auto-rebuilt when the profile changes)
                              │
job description ──► embed ──► rank every fact by relevance
                              │
                              ▼
                 Claude writes bullets in formula parts
                 (action / what / how / impact + fact_ids)
                              │
                              ▼
         checks: strong verb · tools present · no invented numbers ·
         stored metric used · ≤ 2 lines   ──fail──► revise (up to 2×) ──► fall back to your wording
                              │
                              ▼
        one-page fitter: trims lowest-relevance bullets until it fits
                              │
                              ▼
        templates/resume_template.docx ──► output/tailored_resume.docx
```

1. **Facts are ranked against the job.** Your facts are embedded and stored in ChromaDB (`vectorstore/`), and the job description is compared against them (retrieval-augmented generation).
2. **Claude picks and writes.** For each job on your resume it chooses the most relevant facts, up to that job's `max_bullets`. It also picks the best projects from your pool and the most relevant skills, all as schema-validated JSON in formula parts. It also reads the company and role, which name the downloads.
3. **Every bullet is checked.** Each must start with a strong past-tense verb, name tools or methods, use only numbers from your own bullets, use a stored metric when one exists, and fit in two lines. Failures go back to Claude for up to two revisions, then fall back to your own wording.
4. **It's fitted to one page.** The template uses exact line spacing and the text is measured with real Arial font metrics, so page height is calculated without Word. The lowest-relevance bullets are trimmed first, and every job keeps at least one.
5. **It's rendered** into [`templates/resume_template.docx`](templates/resume_template.docx), a [docxtpl](https://docxtpl.readthedocs.io) template that loops over jobs, projects, bullets and skills.

The **cover letter** uses the same ranking and your original bullet wording. It fills `{{INTRO}}`, `{{BODY}}`, `{{WHY_COMPANY}}` and `{{CLOSING}}`, plus `{{NAME}}`, `{{LOCATION}}`, `{{PHONE}}` and `{{EMAIL}}` from your profile, in [`templates/cover_letter_template.docx`](templates/cover_letter_template.docx).

## Your experience: the bullet bank

Your **Word bullet bank** in `data/` is the source of truth for jobs and projects. Edit it in Word and save. The next Generate or Tailor syncs it automatically, or click **Sync bullet bank now**. Only new or edited bullets are sent to Claude, which splits each into formula parts (action / what / tools / impact / metrics). Every number in those parts must appear in your original bullet. Each fact keeps your original wording, and its ID is a fingerprint of the text, so unchanged bullets are never reprocessed.

Keep the document's structure so the importer can read it:
- **Jobs:** a Heading 2 of the form `Company – Job Title`, then a line with the dates (e.g. `May 2026 – Aug 2026 · Halifax, NS`).
- **Project groups:** a Heading 2 containing "Projects" (e.g. `Personal Projects`). Each project is a Heading 3 followed by a `dates · tools` line.
- **Sub-headings:** Heading 3 inside a job, or Heading 4 inside a project, group related bullets. A bold "Resume one-liners" line marks a project's preferred summary bullets.
- **Bullets:** any bulleted list item, including Word's "List Bullet" style. Start each with a past-tense verb and include numbers where you have them. Numbers in your bullets are the only numbers the generator can use.

Other settings live in `data/profile.json` and are edited by hand:
- **`header`, `education`:** printed as-is on every resume. `letter_location` optionally sets a different location line for the cover letter.
- **`skills`:** each group has a `pool` and `max_items`. The most relevant items are chosen per job, and each group always fits on one line.
- **`section_settings`:** per-job overrides keyed by section id, e.g. `{"ns-health": {"max_bullets": 2}}`. Jobs default to 2 bullets and projects to 1. You can also override a printed `title`.
- **`projects_to_show`:** how many projects appear on each resume.

## Setup

You need Python 3.10 or newer, and Claude Code signed in with a Claude Pro or Max account.

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m hq.llm                   # should print "ready"

cp examples/profile.example.json data/profile.json   # then edit header, education, skills
cp examples/bullet_bank.example.docx data/           # or put your own bullet bank .docx in data/
cp examples/job_sources.example.md data/job_sources.md   # organizations to watch, searches and filters
python -m hq.job_boards discover                     # find job boards for those organizations
```

The app finds the `claude` command on your PATH, or the copy that ships with the Claude Code VS Code extension. If it can't find either, install [Claude Code](https://claude.com/claude-code) or set `CLAUDE_BIN=/path/to/claude` in `.env`. The first run downloads the embedding model, which takes about a minute.

**Optional keyword searches:** get a free key at [developer.adzuna.com](https://developer.adzuna.com) and add it to `.env`:
```
ADZUNA_APP_ID=...
ADZUNA_APP_KEY=...
```

## Usage

```bash
source .venv/bin/activate
streamlit run app.py
```

Open http://localhost:8501. This isn't a public website: `localhost` means the app is running on your own computer, so the link only works on the machine that ran the command, and only while it's running. [`.streamlit/config.toml`](.streamlit/config.toml) also restricts the app to this computer, so other devices on the same Wi-Fi can't open it. On my laptop it starts automatically at login, but there's no hosted version to visit.

Everything also works from the command line, run from the repo root:

```bash
python -m hq.collect                 # check job boards and keyword searches now (--if-stale: only if not checked today)
python -m hq.job_boards discover     # find organizations' job boards (--redo to re-check all)
python -m hq.jobs score              # score new jobs (--all to rescore everything)
python -m hq.review <job id>         # Claude's fit review for one job
python -m hq.line_model status       # line labels and classifier status (train: retrain now)
python -m hq.bullet_bank             # sync the Word bullet bank (--force to re-read it)
python -m hq.resume                  # resume for data/job_description.txt → output/tailored_resume.docx
python -m hq.cover_letter            # cover letter → output/tailored_cover_letter.docx
python -m hq.index "query"           # rebuild the experience index and test a search
python -m hq.llm                     # check that Claude Code is reachable and signed in
```

## Private files (not in this repo)

This repo is the working tool I use for my own job search. Files containing my personal details stay on my machine and are excluded from GitHub by `.gitignore`:

| File | What it is |
|---|---|
| `data/profile.json` | My contact details, education, skill pools and the facts synced from my bullet bank |
| `data/<bullet bank>.docx` | My full experience bullet bank: every job and project |
| `data/jobs.db` | My job list, scores, Claude reviews, statuses, notes and line labels |
| `data/line_model.pkl`, `data/line_model.json` | The line classifier trained on my labels, and its evaluation |
| `data/job_sources.md`, `data/job_boards.json` | The organizations I'm watching and their job boards |
| `data/job_description.txt` | The posting I most recently tailored for |
| `output/` | The resumes, cover letters and reports the app generates |

They're missing here on purpose. To see how they're structured, or to run the app yourself, start from the fictional versions in [`examples/`](examples/). The templates contain only placeholders: name, location, phone and email are filled in from `data/profile.json` when a document is generated, so no personal details are stored in the committed files.

## Project structure

```
Application-HQ/
├── app.py                    Streamlit app: Jobs, Skills, Generate and What's stored tabs
├── requirements.txt          Pinned dependencies
├── .streamlit/config.toml    Restricts the app to this computer (localhost)
├── .env                      Optional settings and keys (CLAUDE_*, ADZUNA_*), not committed
├── data/                     Personal, git-ignored (see above)
├── examples/                 Fictional profile, bullet bank and job sources to start from
├── hq/
│   ├── profile.py            Profile data model
│   ├── bullet_bank.py        Syncs the Word bullet bank into profile.json
│   ├── index.py              Experience index (ChromaDB) and relevance ranking
│   ├── bullets.py            Bullet formula and checks
│   ├── layout.py             Page geometry and one-page measurement
│   ├── build_template.py     Generates templates/resume_template.docx
│   ├── resume.py             Resume pipeline
│   ├── cover_letter.py       Cover letter pipeline
│   ├── jobs.py               Job storage, relevance scoring, level, salary and tracking
│   ├── review.py             Claude's fit review for a job
│   ├── lexical.py            Keyword (tf-idf) matching of requirement lines to your bullets
│   ├── line_model.py         Your line labels and the classifier trained on them
│   ├── skills.py             Skill demand, job type and salary stats for the Skills tab
│   ├── job_sources.py        Reads data/job_sources.md (organizations, searches, filters)
│   ├── job_boards.py         Finds and reads organizations' public job boards
│   ├── collect.py            The job check: boards + keyword searches into your list
│   ├── adzuna.py             Keyword searches through Adzuna's job search API
│   ├── locations.py          US location check
│   ├── bookmarklet.py        The "Add to Application HQ" browser button
│   └── llm.py                Calls Claude via the Claude Code CLI (structured output)
├── templates/
│   ├── resume_template.docx
│   └── cover_letter_template.docx
├── vectorstore/              Generated experience index (not committed)
└── output/                   Generated documents and reports (git-ignored)
```

## Changing the resume design

The template is generated by `python -m hq.build_template` from the sizes and spacing in [`hq/layout.py`](hq/layout.py). To change the design, edit those constants and rebuild. That keeps the one-page measurement accurate.

You can also restyle `templates/resume_template.docx` in Word directly, for example colors or bold. Keep every `{{ }}` and `{%p %}` tag intact. If you change the font, size, margins or spacing, mirror the change in `layout.py`, or the one-page check will drift.

## Model

Claude runs through the Claude Code CLI in headless mode (`claude -p`), using your Claude subscription rather than a paid API key, so usage counts against your plan's limits.
- **Resume plus cover letter:** about 3–4 requests and roughly a minute.
- **Fit review:** 1 request, about 30 seconds.
- **Bullet bank sync:** about 1 request per 20 new or edited bullets.

Scoring, keyword matching, the line classifier, the Skills tab, level and salary detection and job collection don't use Claude at all. This setup is meant for personal use on your own machine. To share the tool with other people, switch `hq/llm.py` to the Claude API with an API key.

Each request runs with no tools, no MCP servers, no settings or hooks, and no saved session. The answer is constrained with `--json-schema` and validated against the pydantic schemas in `hq/`.

Optional `.env` settings:
- `CLAUDE_MODEL=...` picks a model (default: your Claude Code default), for example `sonnet` to save plan usage.
- `CLAUDE_EFFORT=low|medium|high` sets thinking depth (default: `medium`).
- `CLAUDE_BIN=...` gives the path to the `claude` executable.

## Data sources

Job postings come from organizations' public job boards, via the hiring systems' official APIs, and from [Adzuna](https://www.adzuna.com) (keyword searches). Each posting links back to the original, and applications happen on the employer's own site.
