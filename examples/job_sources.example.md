# Job sources (example)

Copy to `data/job_sources.md` and edit. Organizations not listed are not checked; add your own under
any heading, one per line, and run `python -m hq.job_boards discover`.

Organizations the daily job check reads, keyword searches, and the filters collected jobs must pass.
Check `[x]` to include, `[ ]` to skip. After adding organizations, run `python -m hq.job_boards discover`
to find their job boards; the Jobs tab's Coverage section lists any that can't be read automatically.

Never used as sources: LinkedIn, WorkInSports and TeamWork Online. Add postings from those sites with
the "Add to Application HQ" browser button or "Add a job" instead (TeamWork Online's email job alerts
are a good way to hear about them).

## Location

Collected jobs outside the United States are skipped. A job counts as US if any of its locations is
in the US; unclear locations (e.g. "Remote") are judged from the posting. Uncheck to allow every country.
Jobs you add yourself are never filtered.

- [x] United States only

## Keyword searches

Run against legitimate job-search APIs, to catch roles outside the lists below.

- [x] sports data scientist
- [x] sports analytics
- [x] baseball analyst
- [x] hockey analyst
- [x] player projections
- [x] quantitative analyst sports
- [x] sports business analytics
- [ ] ticketing analytics

## Title filter

Collected jobs are kept only if the title contains a "keep" word and no "drop" word.
Jobs you add yourself are never filtered. One word or phrase per line; case doesn't matter.

### Keep

- data
- analyst
- analytics
- scientist
- science
- quantitative
- statistic
- research
- r&d
- modeling
- modelling
- machine learning
- ml engineer
- insights
- strategy & analytics
- baseball operations
- hockey operations
- football operations
- player development
- performance
- data engineer
- analytics engineer
- business intelligence
- pricing
- revenue strategy

### Drop

- sales
- account executive
- ticket sales
- concessions
- retail
- merchandise
- marketing coordinator
- coach
- security
- custodial
- grounds
- event staff
- intern - ticket
- software engineer
- frontend
- front-end
- web developer
- ios
- android
- accounts payable
- finops
- financial process
- kyc
- compliance
- workforce
- people systems
- payroll
- recruiter
- recruiting
- quality assurance
- qa
- mechatronics
- hardware
- product success
- customer success
- customer service

Exception: titles with "data" or "machine learning" are kept even if they contain a drop word
(e.g. "Software Engineer, Data Platform").

### Always drop

Dropped even when the title says "data" or "machine learning".

- professor
- faculty
- lecturer
- instructor
- teacher
- postdoc
- postdoctoral

## League offices

- [x] Major League Baseball (MLB) league office
- [x] National Football League (NFL) league office

## MLB

- [x] Baltimore Orioles
- [x] Chicago Cubs
- [x] Detroit Tigers

## NHL

- [x] Florida Panthers
- [x] New York Rangers

## NFL

- [x] Denver Broncos
- [x] Philadelphia Eagles

## Sports data, tracking and performance companies

- [x] Hudl (includes StatsBomb and Wyscout)
- [x] Teamworks (includes Zelus Analytics)
- [x] Catapult
