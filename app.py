"""
Application HQ front end.

    streamlit run app.py

Jobs tab: your list of postings, each scored against your experience, with one-click tailoring.
Generate tab: paste a job description, get a one-page tailored resume and a cover letter.
What's stored tab: see exactly which experience, metrics and skills the generator can draw on.

Experience comes from your Word bullet bank in data/. It's synced automatically before each
Generate (only new or edited bullets are processed), or on demand from the What's stored tab.
"""

import json
import re
import subprocess
import sys

import pandas as pd
import streamlit as st

from hq import collect as collector
from hq import jobs
from hq import line_model
from hq import skills as skill_stats
from hq.review import focus_text
from hq.bookmarklet import bookmarklet, guess_org, guess_title
from hq.paths import COVER_DOCX, JOB_DESCRIPTION, RESUME_DOCX, RESUME_REPORT, ROOT
from hq.profile import load_profile

STEPS = [
    ("Syncing bullet bank", "hq.bullet_bank"),
    ("Writing tailored resume", "hq.resume"),
    ("Writing cover letter", "hq.cover_letter"),
]
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _file_part(text: str, limit: int = 40) -> str:
    """'Junior Analyst, Player Projections' -> 'JuniorAnalyst-PlayerProjections'."""
    words = re.sub(r"[^A-Za-z0-9,&/\- ]+", "", text).replace("&", "and")
    parts = [p for p in re.split(r"[,/\-]+", words) if p.strip()]
    joined = "-".join("".join(w[:1].upper() + w[1:] for w in part.split()) for part in parts)
    return joined[:limit].rstrip("-")


def download_name(kind: str, report: dict | None) -> str:
    """e.g. TrentRice_Resume_WashingtonNationals_JuniorAnalyst-PlayerProjections.docx"""
    person = _file_part(load_profile().header.name) or "Application"
    pieces = [person, kind]
    if report:
        pieces += [_file_part(report.get("company", ""), 30), _file_part(report.get("role", ""))]
    return "_".join(p for p in pieces if p) + ".docx"


LABEL_OPTIONS = ["✅ counts", "🚫 doesn't count"]


def _save_label(line: str, widget_key: str, job_id: str) -> None:
    """A line toggle changed: store your label, rescore every job containing the line, maybe retrain."""
    choice = st.session_state.get(widget_key)
    counts = {LABEL_OPTIONS[0]: True, LABEL_OPTIONS[1]: False}.get(choice)
    line_model.set_label(line, counts, job_id)
    jobs.rescore(line_model.jobs_with_line(line) or [job_id])
    if line_model.needs_training():
        line_model.train_in_background()
    st.toast("Label saved" if counts is not None else "Label removed")


def label_toggle(line: str, job_id: str, where: str, my_labels: dict) -> None:
    mine = my_labels.get(line_model.key(line))
    default = None if mine is None else LABEL_OPTIONS[0 if mine["counts"] else 1]
    widget_key = f"lab-{where}-{job_id}-{abs(hash(line_model.key(line)))}"
    st.segmented_control("Does this line count?", LABEL_OPTIONS, default=default, key=widget_key,
                         label_visibility="collapsed", on_change=_save_label, args=(line, widget_key, job_id))


def run_step(module: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def generate(description: str, job_id: str | None) -> None:
    """Run the sync + resume + cover letter pipeline for a job description."""
    JOB_DESCRIPTION.parent.mkdir(parents=True, exist_ok=True)
    JOB_DESCRIPTION.write_text(description.strip(), encoding="utf-8")
    st.session_state.pop("results", None)

    failed = False
    with st.status("Working...", expanded=True) as status:
        for label, module in STEPS:
            st.write(f"⏳ {label}...")
            result = run_step(module)
            if result.returncode != 0:
                st.write(f"❌ {label} failed")
                st.code(result.stderr[-3000:] or result.stdout[-3000:], language="text")
                status.update(label="Failed", state="error")
                failed = True
                break
            st.write(f"✅ {label}")
            if module == "hq.bullet_bank":  # show what the sync did
                for line in result.stdout.strip().splitlines()[-6:]:
                    if not line.startswith("Converting"):
                        st.caption(line)
        if not failed:
            status.update(label="Done", state="complete", expanded=False)

    if not failed:
        report = json.loads(RESUME_REPORT.read_text()) if RESUME_REPORT.exists() else None
        names = {RESUME_DOCX: download_name("Resume", report), COVER_DOCX: download_name("CoverLetter", report)}
        st.session_state["results"] = {
            "files": [(names[p], p.read_bytes()) for p in (RESUME_DOCX, COVER_DOCX) if p.exists()],
            "report": report,
            "job_id": job_id,
        }


def show_results(job_id: str | None) -> None:
    """Downloads and the resume check, for results generated from this place."""
    # Kept in session state so results survive the rerun a download click triggers.
    results = st.session_state.get("results")
    if not results or results.get("job_id") != job_id:
        return
    cols = st.columns(len(results["files"]) or 1)
    for col, (name, data) in zip(cols, results["files"]):
        label = "Download resume" if "_Resume" in name else "Download cover letter"
        col.download_button(label, data=data, file_name=name, mime=DOCX_MIME, key=f"dl-{name}", help=name)

    report = results["report"]
    if report:
        st.subheader("Resume check")
        fill = report["page_fill"]
        st.progress(min(fill, 1.0), text=f"One page: {fill:.0%} full ({report['lines_free']} lines free)")
        if report["trimmed_to_fit"]:
            with st.expander(f"✂️ {len(report['trimmed_to_fit'])} item(s) trimmed to stay on one page"):
                for t in report["trimmed_to_fit"]:
                    st.write(f"- {t}")
        if report["notes"]:
            st.caption("Bullets that could be stronger. Add a number to these bullets in your bullet bank:")
            for n in report["notes"]:
                st.warning(f"**{n['section']}**: {n['bullet']}\n\n⚠ {n['note']}")
        else:
            st.success("Every bullet follows the formula with a quantified impact.")


st.set_page_config(page_title="Application HQ", page_icon="📄", layout="wide")
st.title("📄 Application HQ")

jobs_tab, skills_tab, generate_tab, stored_tab = st.tabs(["Jobs", "Skills", "Generate", "What's stored"])

# ---- Jobs ---------------------------------------------------------------------------
with jobs_tab:
    # ---- A job sent from the browser with the "Add to Application HQ" bookmark
    qp = st.query_params
    if qp.get("add"):
        st.subheader("📥 Add this job")
        st.caption("Read from the page you were viewing. Check the title and organization, then save.")
        with st.form("bookmark_job"):
            b1, b2 = st.columns(2)
            org_guess = guess_org(qp.get("org", ""), qp.get("page", ""), qp.get("url", ""))
            b_title = b1.text_input("Job title *", value=guess_title(qp.get("title", ""), org_guess,
                                                                      qp.get("page", ""), qp.get("url", "")))
            b_org = b2.text_input("Organization *", value=org_guess)
            b3, b4, b5 = st.columns([2, 2, 1])
            b_loc = b3.text_input("Location")
            b_url = b4.text_input("Link", value=qp.get("url", ""))
            b_sal = b5.text_input("Salary", help="Leave blank to detect it from the description")
            b_desc = st.text_area("Job description *", value=qp.get("text", ""), height=260,
                                  help="Everything on the page was captured; trimming menus or footers is optional")
            save_col, cancel_col, _ = st.columns([1, 1, 4])
            save = save_col.form_submit_button("Save and score", type="primary")
            cancel = cancel_col.form_submit_button("Cancel")
        if cancel:
            st.query_params.clear()
            st.rerun()
        if save:
            if not (b_title.strip() and b_org.strip() and b_desc.strip()):
                st.error("Title, organization and description are required.")
            else:
                jid, is_new = jobs.add_job(title=b_title, company=b_org, description=b_desc, url=b_url,
                                           location=b_loc, salary=b_sal)
                with st.spinner("Scoring against your experience..."):
                    run_step("hq.jobs", "score")
                st.query_params.clear()
                st.session_state["selected_job"] = jid
                if not is_new:
                    st.session_state["collect_message"] = "That job was already in your list."
                st.rerun()
        st.divider()

    all_jobs = jobs.list_jobs()

    # ---- Automatic collection from your organizations' job boards
    last = collector.last_status()
    # Daily check: if the last one is stale, start one in the background (the page doesn't wait)
    if collector.is_stale() and not collector.is_running() and not st.session_state.get("auto_check_started"):
        subprocess.Popen([sys.executable, "-m", "hq.collect", "--if-stale"], cwd=ROOT,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        st.session_state["auto_check_started"] = True
    running = collector.is_running()
    c_btn, c_info = st.columns([1, 4])
    if c_btn.button("🔄 Check for new jobs", help="Read every known job board and add new matching postings"):
        with st.spinner("Checking your organizations' job boards..."):
            result = run_step("hq.collect")
        if result.returncode != 0:
            st.error(result.stderr[-2000:] or result.stdout[-2000:])
        else:
            st.session_state["collect_message"] = result.stdout.strip().splitlines()[0]
            st.rerun()
    if st.session_state.get("collect_message"):
        c_info.success(st.session_state.pop("collect_message"))
    elif running or (st.session_state.get("auto_check_started") and collector.is_stale()):
        c_info.info("🔄 Checking for new jobs in the background. Refresh in a minute to see them.")
    elif last:
        when = pd.to_datetime(last["finished"], unit="s", utc=True).tz_convert("America/New_York")
        new_note = f" **{last['added']} new**" if last["added"] else " no new jobs"
        c_info.caption(f"Last checked {when:%b %d at %I:%M %p} (checks daily on its own):{new_note} · "
                       f"{last['boards']} job boards, {last['kept']} matching postings.")
    else:
        c_info.caption("Jobs haven't been collected yet. Click **Check for new jobs**.")

    boards_file = ROOT / "data" / "job_boards.json"
    if boards_file.exists():
        boards = json.loads(boards_file.read_text())
        covered = sorted(o for o, b in boards.items() if b.get("provider") or b.get("boards"))
        missing = sorted(o for o, b in boards.items() if not (b.get("provider") or b.get("boards")))
        with st.expander(f"Coverage: {len(covered)} of {len(boards)} organizations are checked automatically"):
            st.markdown("**Checked automatically:** " + ", ".join(covered))
            explained = {o: boards[o]["reason"] for o in missing if boards[o].get("manual")}
            others = [o for o in missing if o not in explained]
            if explained:
                st.markdown("**Looked into individually:**")
                for o, why in explained.items():
                    st.markdown(f"- {o}: {why}")
            st.markdown(f"**Not covered ({len(others)}):** mostly teams that post on TeamWork Online. Set up "
                        "TeamWork Online email alerts for these teams and add postings with the "
                        "**Add to Application HQ** button.")
            st.caption(", ".join(others))

    with st.expander("🔖 Set up the **Add to Application HQ** button (one-time)"):
        st.markdown(
            "Adds any job you're viewing (TeamWork Online, LinkedIn, a team's site) to your list in one click. "
            "It reads only the page in front of you, only when you click it, and sends it only to this app on "
            "your computer.\n\n"
            "**Install in Safari:**\n"
            "1. Show the Favorites Bar: **View → Show Favorites Bar**.\n"
            "2. Bookmark any page into Favorites (**⌘D**, choose *Favorites*), and name it *Add to Application HQ*.\n"
            "3. **Bookmarks → Edit Bookmarks**, find it, right-click → **Edit Address**, and paste the code below "
            "in place of the address.\n\n"
            "**Use:** open a job posting and click **Add to Application HQ** in the Favorites Bar. Highlight "
            "the job description first if the page is cluttered. A tab opens here with the job filled in; "
            "check it and click **Save and score**.")
        st.code(bookmarklet(), language="text", wrap_lines=True)



    with st.expander("➕ Add a job", expanded=not all_jobs):
        st.caption("Paste a posting from anywhere (LinkedIn, job alert emails, a team's site). "
                   "It's scored against your experience right away; no Claude usage.")
        with st.form("add_job", clear_on_submit=True):
            c1, c2 = st.columns(2)
            title = c1.text_input("Job title *")
            company = c2.text_input("Organization *")
            c3, c4, c5 = st.columns([2, 2, 1])
            location = c3.text_input("Location")
            url = c4.text_input("Link to the posting")
            salary = c5.text_input("Salary", help="Leave blank to detect it from the description")
            description = st.text_area("Job description *", height=220, placeholder="Paste the full posting...")
            submitted = st.form_submit_button("Add and score", type="primary")
        if submitted:
            if not (title.strip() and company.strip() and description.strip()):
                st.error("Title, organization and description are required.")
            else:
                jid, is_new = jobs.add_job(title=title, company=company, description=description,
                                           url=url, location=location, salary=salary)
                with st.spinner("Scoring against your experience..."):
                    result = run_step("hq.jobs", "score")
                if result.returncode != 0:
                    st.error(result.stderr[-2000:] or result.stdout[-2000:])
                else:
                    if not is_new:
                        st.info("That job is already in your list.")
                    st.session_state["selected_job"] = jid
                    st.rerun()

    if not all_jobs:
        st.info("No jobs yet. Add one above. Automatic collection from your organization list comes next.")
    else:
        counts = {k: sum(1 for j in all_jobs if j["status"] == k) for k in jobs.STATUSES}
        due = [j for j in all_jobs if jobs.follow_up_due(j)]
        k1, k2, k3, k4, k5 = st.columns(5)
        k1.metric("Saved", counts["saved"])
        k2.metric("Applied", counts["applied"])
        k3.metric("Interviewing", counts["interviewing"])
        k4.metric("Offers", counts["offer"])
        k5.metric("Follow-ups due", len(due), help=f"Applied over {jobs.FOLLOW_UP_DAYS} days ago with no update")
        if due:
            st.warning("⏰ Time to follow up: " + "; ".join(f"**{j['title']}** at {j['company']}" for j in due))

        f1, f4, f2, f3 = st.columns([2, 2, 1, 1])
        show_status = f1.multiselect("Show", jobs.STATUSES, default=jobs.ACTIVE_STATUSES)
        show_levels = f4.multiselect("Level", jobs.LEVELS, default=["Entry", "Mid", "Unclear"],
                                     help="Defaults to the levels that fit your experience; add others any time")
        min_score = f2.slider("Minimum score", 0, 100, 0, step=5)
        if f3.button("Rescore all", help="Rescore every job against your current experience"):
            with st.spinner("Rescoring..."):
                run_step("hq.jobs", "score", "--all")
            st.rerun()

        visible = [j for j in all_jobs if j["status"] in show_status and (j["score"] or 0) >= min_score
                   and (j["level"] or "Unclear") in show_levels]
        table = pd.DataFrame([{
            "Score": j["score"] if j["score"] is not None else 0,
            "Title": j["title"],
            "Organization": j["company"],
            "Location": j["location"],
            "Level": j["level"] or "Unclear",
            "Salary": j["salary"] or "N/A",
            "Status": ("⏰ " if jobs.follow_up_due(j) else "") + j["status"],
            "Claude": (j["review"] or {}).get("verdict", ""),
            "Applied": pd.to_datetime(j["applied_at"], unit="s").strftime("%b %d") if j["applied_at"] else "",
            "Source": "added by you" if j["source"] == "manual" else j["source"],
            "Added": pd.to_datetime(j["added_at"], unit="s").strftime("%b %d"),
            "Link": j["url"] or None,
        } for j in visible])
        st.caption(f"{len(visible)} of {len(all_jobs)} jobs · click a row for details"
                   + (" · keyword-search results [Jobs by Adzuna](https://www.adzuna.com)"
                      if any(j["source"] == "adzuna" for j in all_jobs) else ""))
        event = st.dataframe(
            table, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
            column_config={
                "Score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
                "Link": st.column_config.LinkColumn("Link", display_text="Open ↗"),
            },
        ) if visible else None
        if event is not None and event.selection.rows:
            st.session_state["selected_job"] = visible[event.selection.rows[0]]["id"]

        job = jobs.get_job(st.session_state.get("selected_job", "")) if st.session_state.get("selected_job") else None
        if job:
            st.divider()
            st.subheader(f"{job['title']} · {job['company']}")
            meta = [x for x in (job["location"], f"🎯 {job['level'] or 'Unclear'} level ({job['level_reason']})",
                                f"💵 {job['salary'] or 'Salary N/A'}",
                                job["posted_at"] and f"posted {job['posted_at']}",
                                job["source"] != "manual" and f"via {job['source']}") if x]
            if job["url"]:
                meta.append(f"[Open posting ↗]({job['url']})")
            if meta:
                st.markdown(" · ".join(meta))

            detail = job["score_detail"] or {}
            if job["source"] == "adzuna":
                st.info("🔎 Found by a keyword search, which only provides a short preview of the description, so "
                        "this score is rough. Open the posting and paste the full description under **✏️ Edit** "
                        "(or capture it with the Add to Application HQ button) for an accurate score and review.")
            m1, m2, m3 = st.columns([1, 1, 2])
            m1.metric("Relevance", f"{job['score']}/100" if job["score"] is not None else "–")
            if detail:
                m2.metric("Requirements matched", f"{detail.get('covered', 0)}/{detail.get('requirements', 0)}")
            s1, s2 = m3.columns(2)
            new_status = s1.selectbox("Status", jobs.STATUSES, index=jobs.STATUSES.index(job["status"]),
                                      key=f"status-{job['id']}")
            new_salary = s2.text_input("Salary", value=job["salary"], placeholder="N/A",
                                       key=f"salary-{job['id']}", help="Edit if it's missing or wrong")
            if new_salary.strip() != job["salary"]:
                jobs.set_salary(job["id"], new_salary)
                st.rerun()
            if new_status != job["status"]:
                jobs.set_status(job["id"], new_status)
                st.rerun()

            if job["status"] in ("applied", "interviewing", "offer", "rejected"):
                a1, a2 = st.columns([1, 3])
                current = pd.to_datetime(job["applied_at"], unit="s").date() if job["applied_at"] else None
                key = f"applied-{job['id']}"

                def _save_applied(jid=job["id"], key=key):  # only when you actually change the date
                    picked = st.session_state.get(key)
                    jobs.set_applied_date(jid, pd.Timestamp(picked).timestamp() + 12 * 3600 if picked else None)

                a1.date_input("Applied on", value=current, key=key, on_change=_save_applied)
                if jobs.follow_up_due(job):
                    a2.warning(f"⏰ Applied over {jobs.FOLLOW_UP_DAYS} days ago with no update: a short follow-up "
                               "email to the recruiter or hiring manager is worth sending.")

            notes = st.text_area("Notes", value=job["notes"], height=80, key=f"notes-{job['id']}",
                                 placeholder="Recruiter, referral, interview dates, what you heard back...")
            if notes != job["notes"]:
                if st.button("Save notes", key=f"save-notes-{job['id']}"):
                    jobs.set_notes(job["id"], notes)
                    st.rerun()

            # ---- Claude's fit review
            review = job["review"]
            if review:
                icon = {"strong fit": "🟢", "worth applying": "🟡", "stretch": "🟠", "skip": "🔴"}.get(review["verdict"], "")
                when = pd.to_datetime(job["reviewed_at"], unit="s").strftime("%b %d")
                with st.container(border=True):
                    st.markdown(f"### {icon} Claude's review: {review['verdict']}")
                    st.write(review["summary"])
                    r1, r2 = st.columns(2)
                    with r1:
                        st.markdown("**You meet**")
                        for x in review["strengths"]:
                            st.markdown(f"- {x}")
                        st.markdown("**Lead with:** " + "; ".join(review["lead_with"]))
                    with r2:
                        st.markdown("**Gaps**")
                        for x in review["gaps"] or ["None significant"]:
                            st.markdown(f"- {x}")
                    st.info(f"💡 {review['application_tip']}")
                    st.caption(f"Reviewed {when}. The Tailor button will lead with the experiences above.")
                    if st.button("Review again", key=f"rereview-{job['id']}"):
                        with st.spinner("Claude is reviewing this job (about 30 seconds)..."):
                            result = run_step("hq.review", job["id"])
                        if result.returncode != 0:
                            st.error(result.stderr[-2000:] or result.stdout[-2000:])
                        st.rerun()
            else:
                if st.button("🤖 Review fit with Claude", key=f"review-{job['id']}",
                             help="About 30 seconds; uses one request on your Claude plan"):
                    with st.spinner("Claude is reviewing this job (about 30 seconds)..."):
                        result = run_step("hq.review", job["id"])
                    if result.returncode != 0:
                        st.error(result.stderr[-2000:] or result.stdout[-2000:])
                    else:
                        st.rerun()

            left, right = st.columns(2)
            with left:
                st.markdown("**Where your experience matches**")
                for m in detail.get("matches", []):
                    st.markdown(f"✅ {m['requirement']}  \n<small>↳ {m['fact']}</small>", unsafe_allow_html=True)
                if not detail.get("matches"):
                    st.caption("No strong matches found.")
            with right:
                checks = detail.get("checks", [])
                if checks:
                    st.markdown("**Education & experience** (checked against your profile)")
                    icons = {"meets": "✅", "check": "⚠️", "short": "❌"}
                    for c in checks:
                        st.markdown(f"{icons[c['status']]} {c['requirement']}  \n<small>{c['note']}</small>",
                                    unsafe_allow_html=True)
                st.markdown("**Possible gaps**")
                if detail.get("missing_tools"):
                    st.markdown("Tools or methods in the posting that aren't in your bullet bank: "
                                + ", ".join(f"`{t}`" for t in detail["missing_tools"]))
                for g in detail.get("gaps", []):
                    st.markdown(f"⚠️ {g['requirement']}")
                if not detail.get("missing_tools") and not detail.get("gaps"):
                    st.caption("No obvious gaps found.")

            all_lines = detail.get("lines", [])
            unmatched = [l for l in all_lines if not l["matched"]]
            if all_lines:
                with st.expander(f"Requirements not matched ({len(unmatched)} of {len(all_lines)})"):
                    st.caption("Requirements your experience didn't clearly match, with the closest bullet from "
                               "your bank. If you have the experience, a bullet that says so will raise the score.")
                    for l in unmatched:
                        st.markdown(f"❌ {l['requirement']}  \n<small>closest ({l['similarity']:.2f}): "
                                    f"{l['fact']}</small>", unsafe_allow_html=True)
                with st.expander(f"All requirements, line by line ({len(all_lines)})"):
                    st.caption("✅/❌ = matched or not by your experience. Use the toggle on the right if a line "
                               "isn't really a requirement (🚫) or should definitely count (✅). Your label applies "
                               "wherever the line appears and teaches the line classifier.")
                    my_labels = line_model.labels()
                    for l in all_lines:
                        mark = "✅" if l["matched"] else "❌"
                        t1, t2 = st.columns([5, 2])
                        t1.markdown(f"{mark} {l['requirement']}  \n<small>{l['similarity']:.2f} · "
                                    f"{l['fact']}</small>", unsafe_allow_html=True)
                        with t2:
                            label_toggle(l["requirement"], job["id"], "all", my_labels)

            excluded = detail.get("excluded", [])
            if excluded:
                conditions = [x for x in excluded if x["reason"] == "condition"]
                label = f"Not counted ({len(excluded)}): company values, job details, headings, hiring process"
                if conditions:
                    label += f", {len(conditions)} condition(s) to check"
                with st.expander(label):
                    st.caption("These lines aren't skill requirements, so they don't affect the score or the matched "
                               "count. Degree and years-of-experience lines are checked against your profile instead. "
                               "Conditions (schedule, travel, work authorization) are flagged ⚠ so you can check "
                               "them yourself.")
                    my_labels = line_model.labels()
                    for x in excluded:
                        icon = "⚠️" if x["reason"] == "condition" else "➖"
                        t1, t2 = st.columns([5, 2])
                        t1.markdown(f"{icon} *{x['reason']}* · {x['requirement']}")
                        with t2:
                            label_toggle(x["requirement"], job["id"], "ex", my_labels)

            with st.expander("✏️ Edit title, organization, location or description"):
                with st.form(f"edit-{job['id']}"):
                    e1, e2, e3 = st.columns(3)
                    e_title = e1.text_input("Job title", value=job["title"])
                    e_org = e2.text_input("Organization", value=job["company"])
                    e_loc = e3.text_input("Location", value=job["location"])
                    e_desc = st.text_area("Description", value=job["description"], height=200,
                                          help="Paste the full posting here to replace a short preview; it's rescored on save")
                    if st.form_submit_button("Save changes"):
                        jobs.set_details(job["id"], e_title, e_org, e_loc)
                        if e_desc.strip() != job["description"].strip():
                            jobs.set_description(job["id"], e_desc)
                            with st.spinner("Rescoring with the new description..."):
                                run_step("hq.jobs", "score")
                        st.rerun()

            with st.expander("Full job description"):
                st.text(job["description"])

            b1, b2, _ = st.columns([2, 1, 3])
            if b1.button("✨ Tailor resume & cover letter", type="primary", key=f"tailor-{job['id']}"):
                header = "\n".join(x for x in (job["title"], job["company"], job["location"]) if x)
                generate(f"{header}\n\n{job['description']}{focus_text(job['review'])}", job["id"])
            if b2.button("Delete job", key=f"delete-{job['id']}"):
                jobs.delete_job(job["id"])
                st.session_state.pop("selected_job", None)
                st.rerun()
            show_results(job["id"])

# ---- Generate ---------------------------------------------------------------------
with generate_tab:
    st.caption("Paste a job description to generate a tailored one-page resume and cover letter.")
    job_description = st.text_area(
        "Job description", height=350, placeholder="Paste the full job posting here..."
    )
    if st.button("Generate", type="primary", disabled=not job_description.strip()):
        generate(job_description, None)
    show_results(None)

# ---- What's stored ----------------------------------------------------------------
with stored_tab:
    sync_col, info_col = st.columns([1, 3])
    if sync_col.button("Sync bullet bank now"):
        with st.spinner("Reading your bullet bank (new or edited bullets go to Claude)..."):
            result = run_step("hq.bullet_bank")
        if result.returncode != 0:
            st.error(result.stderr[-2000:] or result.stdout[-2000:])
        else:
            for line in result.stdout.strip().splitlines():
                if not line.startswith("Converting"):
                    st.caption(line)
    info_col.caption(
        "Experience and projects come from your Word bullet bank in data/. "
        "Edit the document, then sync here or just click Generate."
    )

    try:
        profile = load_profile()
    except Exception as e:  # malformed profile.json
        st.error(f"Could not read data/profile.json: {e}")
        st.stop()

    with st.expander("🧠 Line classifier (which posting lines count as requirements)"):
        st.write(line_model.describe())
        lm_status = line_model.status()
        if lm_status.get("reason"):
            st.caption(lm_status["reason"])
        if lm_status.get("telling_phrases"):
            st.caption("Wording it has learned means \"doesn't count\": " + ", ".join(lm_status["telling_phrases"]))
        st.caption(f"Label lines with the toggles on any job page. Training starts at {line_model.MIN_LABELS} labels "
                   f"(at least {line_model.MIN_PER_CLASS} of each kind) and repeats every "
                   f"{line_model.RETRAIN_EVERY} new labels and with the daily job check. It's only used if it beats "
                   "the built-in rules on postings it hasn't seen; your own labels always win.")
        if st.button("Train now"):
            with st.spinner("Training and evaluating..."):
                result = run_step("hq.line_model", "train")
            st.code(result.stdout[-1500:] or result.stderr[-1500:])

    facts = profile.all_facts()
    missing = sum(1 for _, f in facts if not f.metrics)
    st.caption(
        f"{len(profile.experience)} jobs · {len(profile.projects)} projects in the pool "
        f"({profile.projects_to_show} shown per resume) · {len(facts)} facts · "
        f"{missing} without a metric. Source: your bullet bank, via data/profile.json"
    )
    st.markdown("Bullet formula: **[action verb] [what you did] [with what tools or methods], [impact]**")

    h = profile.header
    with st.expander(f"Header & education: {h.name}, {h.title}"):
        st.write(f"{h.location} · {h.phone} · {h.email}")
        st.write(" · ".join(f"[{l.label}]({l.url})" for l in h.links))
        for e in profile.education:
            st.write(f"- **{e.degree}**, {e.school}, {e.detail} ({e.date})")

    with st.expander("Skill pools (the generator picks the most relevant from each)"):
        for g in profile.skills:
            st.write(f"**{g.name}** (up to {g.max_items}): {', '.join(g.pool)}")

    def show(section, kind):
        label = f"{section.title}" + (f" · {section.org}" if section.org else "") + f" · {section.dates}"
        with st.expander(f"{kind} {label}  ({len(section.facts)} facts, max {section.max_bullets} bullets)"):
            if section.stack:
                st.caption(f"Tools: {section.stack}")
            last_group = None
            for f in section.facts:
                if f.group != last_group and f.group:
                    st.markdown(f"**{f.group}**")
                last_group = f.group
                badge = "📊 " + "; ".join(f.metrics) if f.metrics else "⚠ no metric stored"
                if f.one_liner:
                    badge = "⭐ one-liner · " + badge
                st.markdown(
                    f"**{f.action}** {f.what} · _{', '.join(f.tools) or 'no tools'}_ · "
                    f"{f.impact or '(no impact)'}  \n<small>{badge}</small>",
                    unsafe_allow_html=True,
                )

    st.markdown("#### Experience")
    for s in profile.experience:
        show(s, "💼")
    st.markdown("#### Project pool")
    for s in profile.projects:
        show(s, "🛠")


# ---- Skills ------------------------------------------------------------------------
with skills_tab:
    import altair as alt

    all_jobs_s = jobs.list_jobs()
    if not all_jobs_s:
        st.info("No jobs yet. Skills appear here once your job list has postings.")
    else:
        for j in all_jobs_s:
            j["job_type"] = skill_stats.job_type(j["title"], j["description"])
        present_types = [t for t in skill_stats.JOB_TYPES if any(j["job_type"] == t for j in all_jobs_s)]

        s1, s2, s3, s4, s5 = st.columns([2, 2, 2, 2, 1])
        lv = s1.multiselect("Level", jobs.LEVELS, default=["Entry", "Mid", "Unclear"], key="sk-level")
        jt = s2.multiselect("Job type", present_types, default=present_types, key="sk-type",
                            help="Read from the title and posting (e.g. \"(Seasonal)\", \"Intern\"); "
                                 "anything not stated counts as full-time")
        stt = s3.multiselect("Status", jobs.STATUSES, default=jobs.ACTIVE_STATUSES, key="sk-status")
        cats = s4.multiselect("Skill category", skill_stats.CATEGORIES, default=skill_stats.CATEGORIES,
                              key="sk-cat")
        top_n = s5.number_input("Show top", 5, 60, 15, step=5, key="sk-top")

        chosen = [j for j in all_jobs_s if j["level"] in lv and j["job_type"] in jt and j["status"] in stt]
        if not chosen:
            st.info("No postings match these filters.")
        else:
            try:
                mine = skill_stats.your_skills(load_profile())
            except SystemExit:
                mine = set()
            head, rows = skill_stats.summarize(chosen, mine)
            base_head, _ = skill_stats.summarize(all_jobs_s, mine)
            rows = [r for r in rows if r["Category"] in cats]

            k1, k2, k3 = st.columns(3)
            narrowed = len(chosen) < len(all_jobs_s)
            k1.metric("Postings matched", head["postings"],
                      help=f"Out of {len(all_jobs_s)} jobs in your list")
            k2.metric("Avg skills per posting", f"{head['avg_skills']:.1f}",
                      delta=(f"{head['avg_skills'] - base_head['avg_skills']:+.1f} vs all your postings"
                             if narrowed else None), delta_color="off")
            if head["median_salary"]:
                d = (head["median_salary"] - base_head["median_salary"]) if narrowed and base_head["median_salary"] else None
                k3.metric("Median salary (annualized)", f"${head['median_salary'] / 1000:.1f}K",
                          delta=(f"{'+' if d >= 0 else '-'}${abs(d) / 1000:.1f}K vs all your postings"
                                 if d is not None else None), delta_color="off",
                          help=f"From the {head['with_salary']} matched postings that list pay; "
                               "hourly pay counted as 2,080 hours a year")
            else:
                k3.metric("Median salary (annualized)", "N/A", help="None of the matched postings list pay")

            if not rows:
                st.info("None of the skills in these categories appear in the matched postings.")
            else:
                dark = getattr(getattr(st.context, "theme", None), "type", "dark") != "light"
                have_c, gap_c = ("#338ced", "#e76624") if dark else ("#257de0", "#f47230")
                ink = "#efefef" if dark else "#191919"
                have, gap = "In your bullets", "Not in your bullets"
                df = pd.DataFrame(rows[: int(top_n)])
                df["Yours"] = df["In your bullets"].map({True: have, False: gap})
                df["Demand"] = df.apply(lambda r: f"{r['Share']:.0%} of postings ({r['Jobs']})", axis=1)
                df["Label"] = df["Share"].map(lambda x: f"{x:.0%}")
                df["Pay"] = df.apply(lambda r: (f"${r['Median salary'] / 1000:.0f}K/yr median "
                                                f"({r['Salaries listed']} listing pay)") if r["Median salary"]
                                     else f"not enough listed ({r['Salaries listed']})", axis=1)

                st.markdown("#### Top skills in your job postings")
                order = list(df["Skill"])
                y = alt.Y("Skill:N", sort=order, title=None, axis=alt.Axis(labelLimit=280, ticks=False, domain=False))
                x = alt.X("Share:Q", title="Share of postings", axis=alt.Axis(format="%", tickCount=5),
                          scale=alt.Scale(domain=[0, min(1.0, float(df["Share"].max()) * 1.15)]))
                tip = [alt.Tooltip("Skill:N"), alt.Tooltip("Category:N"), alt.Tooltip("Demand:N", title="Demand"),
                       alt.Tooltip("Pay:N", title="Salary"), alt.Tooltip("Yours:N", title="Your bullets")]
                bars = alt.Chart(df).mark_bar(cornerRadiusEnd=4, size=18).encode(
                    y=y, x=x, tooltip=tip,
                    color=alt.Color("Yours:N", scale=alt.Scale(domain=[have, gap], range=[have_c, gap_c]),
                                    legend=alt.Legend(title=None, orient="top")))
                labels = alt.Chart(df).mark_text(align="left", dx=6, color=ink).encode(
                    y=y, x="Share:Q", text="Label:N", tooltip=tip)
                st.altair_chart((bars + labels).properties(height=30 * len(df) + 40), width="stretch")

                gaps = [r["Skill"] for r in rows if not r["In your bullets"]][:5]
                if gaps:
                    st.caption("Most-requested skills that don't appear in your bullet bank: " + ", ".join(gaps)
                               + ". If you have them, a bullet that says so raises your scores on these postings.")

                with st.expander(f"Table view: all {len(rows)} skills"):
                    st.dataframe(
                        pd.DataFrame(rows)[["Skill", "Category", "Share", "Jobs", "Median salary",
                                            "Salaries listed", "In your bullets"]],
                        hide_index=True, width="stretch",
                        column_config={
                            "Share": st.column_config.ProgressColumn("Share of postings", format="percent",
                                                                     min_value=0, max_value=1),
                            "Median salary": st.column_config.NumberColumn("Median salary (annualized)",
                                                                           format="$%.0f"),
                            "In your bullets": st.column_config.CheckboxColumn("In your bullets"),
                        })
                st.caption("A skill counts once per posting. Skills are matched by name in the posting text "
                           "(hq/skills.py), so a posting that describes a skill without naming it isn't counted.")
