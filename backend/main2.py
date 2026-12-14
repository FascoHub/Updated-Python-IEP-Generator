import json
import os
import re
import sqlite3
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from typing import Optional

import anthropic
from docx import Document
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("FRONTEND_ORIGINS", "http://localhost:5500,http://127.0.0.1:5500").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

DB = "ieps.db"


# ---------------------------------------------------------------
# 1. INPUT: what the frontend SENDS (the teacher / specialist fills this in)
# ---------------------------------------------------------------
class TeamMember(BaseModel):
    name: str
    role: str


class LearnerInput(BaseModel):
    # Learner and school
    name: str
    school: str
    grade: str                        # e.g. "Basic 5"
    age: int
    diagnosis: list[str]              # ["Dyslexia"] or ["Dyslexia", "ADHD"]
    # Dates: the app calculates every benchmark and review date from these
    meeting_date: date
    iep_start: date
    term_ends: list[date]             # the three term-end dates, in order
    check_every_weeks: int = Field(default=6, ge=1, le=26)
    # Team, parent and consent
    team: list[TeamMember] = []
    parent_name: str = ""
    consent_given: bool = False
    consent_date: Optional[date] = None
    # Assessment information
    reading: str
    writing: str
    mathematics: str
    behaviour: str
    strengths: str
    concerns: str


# Only these fields go to the AI. Names, school, dates and parent details stay local.
CLINICAL = ("grade", "age", "diagnosis", "reading", "writing", "mathematics",
            "behaviour", "strengths", "concerns")


# ---------------------------------------------------------------
# 2. OUTPUT: the IEP the AI writes (and the professional edits)
#    No calendar dates here: the app adds them (see with_dates).
# ---------------------------------------------------------------
class Benchmark(BaseModel):
    term: int                         # 1, 2 or 3 = first, second, third term_end
    target: str


class Goal(BaseModel):
    area: str
    annual_goal: str
    condition: str
    behaviour: str
    criterion: str
    measurement: str
    due_term: int                     # term (1-3) by which the annual goal is due
    baseline: str
    benchmarks: list[Benchmark]
    evidence: str


class Accommodation(BaseModel):
    accommodation: str
    reason: str
    frequency: str


class Service(BaseModel):
    provider: str
    service: str
    minutes_per_week: Optional[int] = None   # None = to be confirmed by the team
    place: str
    start_date: str = ""                     # ISO date; left empty, the app fills it
    end_date: str = ""


class IEP(BaseModel):
    strengths: list[str]
    present_levels: str
    needs: list[str]
    goals: list[Goal]
    accommodations: list[Accommodation]
    teaching_strategies: list[str]
    services: list[Service]
    transition: str
    monitoring: str
    information_needed: list[str]


class Approval(BaseModel):
    approved_by: str


# ---------------------------------------------------------------
# 3. THE AI: rules + everything in knowledge/*.txt go in the prompt
# ---------------------------------------------------------------
RULES = """You draft Individualised Education Plans (IEPs) for Nigerian primary learners
(Basic 1-6). A specialist will review and approve your draft.

Rules:
1. Use ONLY the data in the learner input. Never invent scores, dates or assessment
   results. If a baseline is missing, write "[Baseline data required]".
2. Do not diagnose. Treat the stated diagnosis as given. Every goal and accommodation
   must be linked to evidence in the input, not to the diagnosis label alone.
3. Each goal needs the five components (condition, behaviour, criterion, measurement,
   a due term), a baseline, and up to three benchmarks. Benchmarks and due_term use
   term numbers 1, 2 or 3 (1 = first term end, 3 = last). NEVER write calendar dates
   or term names inside goal or benchmark text. The app adds the dates.
4. Cover the NCPWD checklist: current levels, goals, additional services, professional
   roles, accommodations, evaluation, monitoring and transition (say if transition is
   not relevant for a primary learner).
5. Start from the learner's strengths. Keep the plan manageable: 3 to 5 goals.
6. List anything missing or needing confirmation under information_needed.
7. Use plain, professional language suited to Nigerian classrooms.
8. Write plain text only: no surrounding quotation marks, and real line breaks, never
   the characters \\n.
9. The learner's name, school, class, IEP dates, team names, parent details, consent and
   signatures are handled by the app. Never list them as missing.
10. The reference notes are guidance for you. Do not copy their caution or instruction
    lines into the plan.
11. services: one row per provider. Use the roles in team_roles where they fit. Give
    minutes_per_week only when the plan implies an amount (for example 10 minutes of
    daily practice = 50). Otherwise use null and add the item to information_needed.
    Leave start_date and end_date empty.
12. monitoring: say how each goal is measured, how often, and who records it. Do not
    list review dates. The app adds the review schedule.
"""

KNOWLEDGE = "\n\n".join(
    p.read_text(encoding="utf-8") for p in sorted(Path("knowledge").glob("*.txt"))
)
SYSTEM = RULES + "\nREFERENCE MATERIAL:\n" + KNOWLEDGE

# Used when no API key is set, so you can build and test everything else.
MOCK = {
    "strengths": ["(mock) Speaks clearly and confidently"],
    "present_levels": "(mock) No AI key set. This is placeholder output.",
    "needs": ["(mock) Decoding"],
    "goals": [{
        "area": "Reading", "annual_goal": "(mock) Read 16 of 20 words correctly",
        "condition": "Weekly word list", "behaviour": "Read words aloud",
        "criterion": "16 of 20 on three probes", "measurement": "Teacher word-list probe",
        "due_term": 3, "baseline": "[Baseline data required]",
        "benchmarks": [{"term": 1, "target": "11 of 20"}, {"term": 2, "target": "14 of 20"},
                       {"term": 3, "target": "16 of 20"}],
        "evidence": "(mock)",
    }],
    "accommodations": [{"accommodation": "Extra time", "reason": "(mock)", "frequency": "Daily"}],
    "teaching_strategies": ["(mock) Syllable-division routine"],
    "services": [{"provider": "Class teacher", "service": "(mock) Daily word-building practice",
                  "minutes_per_week": 50, "place": "Classroom"}],
    "transition": "Not relevant at this stage.",
    "monitoring": "Weekly word-list probe recorded by the class teacher.",
    "information_needed": ["(mock) Hearing and vision screening"],
}


def generate_iep(data: dict) -> dict:
    if not os.getenv("ANTHROPIC_API_KEY"):
        return MOCK
    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment
    msg = client.messages.create(
        model=os.getenv("LLM_MODEL", "claude-sonnet-5-5"),
        max_tokens=8000,
        system=SYSTEM,
        # The tool's schema makes Claude return JSON that matches the IEP model.
        tools=[{"name": "submit_iep", "description": "Submit the drafted IEP.",
                "input_schema": IEP.model_json_schema()}],
        tool_choice={"type": "auto"},
        messages=[{"role": "user", "content": f"Learner data:\n{json.dumps(data)}\n\nCall the submit_iep tool with the completed IEP. Do not reply with plain text."}],
    )
    block = next((b for b in msg.content if b.type == "tool_use"), None)
    if block is None:
        raise ValueError("The model did not return an IEP. Please try again.")
    plan = IEP.model_validate(block.input).model_dump()
    for k in ("present_levels", "transition", "monitoring"):
        plan[k] = plan[k].strip().strip('"').replace("\\n", "\n")
    return plan


# ---------------------------------------------------------------
# 4. DATES: calculated here, never by the AI, and never stored.
#    They are re-derived from the learner's dates every time a plan is read,
#    so changing a term number always gives the right date.
# ---------------------------------------------------------------
def nice(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%b %Y')}"


def with_dates(plan: dict, L: dict) -> dict:
    start = date.fromisoformat(L["iep_start"])
    ends = [date.fromisoformat(x) for x in L["term_ends"]]

    def end_of(term: int) -> str:
        return ends[min(max(term, 1), 3) - 1].isoformat()

    for g in plan["goals"]:
        g["due_date"] = end_of(g["due_term"])
        for b in g["benchmarks"]:
            b["date"] = end_of(b["term"])
    for s in plan["services"]:
        s["start_date"] = s.get("start_date") or start.isoformat()
        s["end_date"] = s.get("end_date") or ends[-1].isoformat()

    reviews = [{"date": e.isoformat(), "type": f"Formal review: end of term {i}"}
               for i, e in enumerate(ends, 1)]
    reviews[-1]["type"] += " (annual review)"
    d = start + timedelta(weeks=L["check_every_weeks"])
    while d < ends[-1]:
        if all(abs((d - e).days) > 14 for e in ends):   # skip checks right next to a formal review
            reviews.append({"date": d.isoformat(), "type": "Informal team check"})
        d += timedelta(weeks=L["check_every_weeks"])
    plan["review_schedule"] = sorted(reviews, key=lambda r: r["date"])
    return plan


# ---------------------------------------------------------------
# 5. DATABASE: one SQLite file. ai_draft is never changed;
#    the professional's edits go in `final`.
# ---------------------------------------------------------------
def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c


with db() as c:
    c.execute("""CREATE TABLE IF NOT EXISTS ieps (
        id INTEGER PRIMARY KEY, learner TEXT, ai_draft TEXT,
        final TEXT, approved_by TEXT, approved_at TEXT)""")


def get_iep(id: int) -> dict:
    row = db().execute("SELECT * FROM ieps WHERE id=?", (id,)).fetchone()
    if not row:
        raise HTTPException(404, "IEP not found")
    learner = json.loads(row["learner"])
    return {
        "id": row["id"],
        "learner": learner,
        "ai_draft": with_dates(json.loads(row["ai_draft"]), learner),
        "final": with_dates(json.loads(row["final"]), learner) if row["final"] else None,
        "approved_by": row["approved_by"],
        "approved_at": row["approved_at"],
    }


# ---------------------------------------------------------------
# 6. ROUTES: frontend <-> backend
# ---------------------------------------------------------------
@app.post("/api/ieps/generate")
def generate(learner: LearnerInput):
    t = learner.term_ends
    if len(t) != 3 or not (learner.iep_start < t[0] < t[1] < t[2]):
        raise HTTPException(422, "term_ends must be three dates in order, all after iep_start")
    data = learner.model_dump(mode="json")
    ai_input = {k: data[k] for k in CLINICAL}
    ai_input["team_roles"] = [m["role"] for m in data["team"]]
    try:
        plan = generate_iep(ai_input)
    except Exception as e:
        raise HTTPException(502, f"AI generation failed: {e}")
    with db() as c:
        cur = c.execute("INSERT INTO ieps (learner, ai_draft) VALUES (?, ?)",
                        (json.dumps(data), json.dumps(plan)))
    return get_iep(cur.lastrowid)


@app.get("/api/ieps/{id}")
def read(id: int):
    return get_iep(id)


@app.put("/api/ieps/{id}")
def save_edits(id: int, plan: IEP):
    if get_iep(id)["approved_at"]:
        raise HTTPException(409, "Already approved; cannot edit")
    with db() as c:
        c.execute("UPDATE ieps SET final=? WHERE id=?", (plan.model_dump_json(), id))
    return get_iep(id)


@app.post("/api/ieps/{id}/approve")
def approve(id: int, body: Approval):
    if get_iep(id)["approved_at"]:
        raise HTTPException(409, "Already approved")
    with db() as c:
        c.execute("UPDATE ieps SET approved_by=?, approved_at=?, final=COALESCE(final, ai_draft) WHERE id=?",
                  (body.approved_by, date.today().isoformat(), id))
    return get_iep(id)


@app.get("/api/ieps/{id}/export")
def export(id: int):
    r = get_iep(id)
    plan = r["final"] or r["ai_draft"]
    last = (r["learner"]["name"].split() or ["learner"])[-1]
    last = re.sub(r"[^A-Za-z0-9]", "", last) or "learner"
    return Response(
        make_docx(r, plan).getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f'attachment; filename="{last}_{date.today()}_IEP.docx"'},
    )


def make_docx(r: dict, plan: dict) -> BytesIO:
    L = r["learner"]
    d = Document()
    num = iter(range(1, 99))

    def heading(title):
        d.add_heading(f"{next(num)}. {title}", 1)

    def bullets(title, items):
        heading(title)
        for i in items:
            d.add_paragraph(i, style="List Bullet")

    def table(headers, rows):
        t = d.add_table(rows=1, cols=len(headers))
        t.style = "Table Grid"
        for cell, h in zip(t.rows[0].cells, headers):
            cell.text = h
            cell.paragraphs[0].runs[0].bold = True
        for row in rows:
            for cell, v in zip(t.add_row().cells, row):
                cell.text = str(v)

    d.add_heading("Individualised Education Plan (IEP)", 0)
    d.add_paragraph(f"Approved by {r['approved_by']} on {nice(r['approved_at'])}" if r["approved_by"]
                    else "DRAFT: not yet approved")
    d.add_paragraph("AI-assisted draft. Review, verify and adapt all content using assessment "
                    "evidence and professional judgement before implementation.")

    heading("Learner profile")
    d.add_paragraph(
        f"Name: {L['name']}\nSchool: {L['school']}\nGrade: {L['grade']}\nAge: {L['age']}\n"
        f"Identified need: {', '.join(L['diagnosis'])}\n"
        f"IEP meeting date: {nice(L['meeting_date'])}\n"
        f"IEP period: {nice(L['iep_start'])} to {nice(L['term_ends'][-1])}")

    heading("IEP team, parent/carer and consent")
    members = [(m["name"], m["role"]) for m in L["team"]]
    if L["parent_name"]:
        members.append((L["parent_name"], "Parent/carer"))
    if members:
        table(["Name", "Role"], members)
    else:
        d.add_paragraph("[Information not provided] No team members were entered.")
    if L["consent_given"]:
        when = f" on {nice(L['consent_date'])}" if L["consent_date"] else ""
        d.add_paragraph(f"Parent/carer consent to this IEP: given{when}.")
    else:
        d.add_paragraph("Parent/carer consent to this IEP: not yet recorded.")

    bullets("Strengths", plan["strengths"])
    heading("Present levels")
    d.add_paragraph(plan["present_levels"])
    bullets("Identified needs", plan["needs"])

    heading("Measurable annual goals")
    for n, g in enumerate(plan["goals"], 1):
        d.add_heading(f"Goal {n}: {g['area']}", 2)
        d.add_paragraph(g["annual_goal"])
        for label in ("condition", "behaviour", "criterion", "measurement", "baseline", "evidence"):
            d.add_paragraph(f"{label.title()}: {g[label]}")
        d.add_paragraph(f"Due: {nice(g['due_date'])}")
        table(["Date", "Benchmark"], [(nice(b["date"]), b["target"]) for b in g["benchmarks"]])

    heading("Accommodations")
    table(["Accommodation", "Why", "Frequency"],
          [(a["accommodation"], a["reason"], a["frequency"]) for a in plan["accommodations"]])

    bullets("Teaching strategies", plan["teaching_strategies"])

    heading("Services and professional roles")
    table(["Provider", "Service", "Minutes per week", "Place", "Dates"],
          [(s["provider"], s["service"],
            s["minutes_per_week"] if s["minutes_per_week"] is not None else "To be confirmed",
            s["place"], f"{nice(s['start_date'])} to {nice(s['end_date'])}")
           for s in plan["services"]])

    heading("Transition")
    d.add_paragraph(plan["transition"])

    heading("Progress monitoring and review dates")
    d.add_paragraph(plan["monitoring"])
    table(["Date", "Review"], [(nice(x["date"]), x["type"]) for x in plan["review_schedule"]])

    # Printed only while items are unresolved. Resolved items are removed on screen.
    if plan["information_needed"]:
        bullets("Information still needed", plan["information_needed"])

    heading("Agreement and signatures")
    d.add_paragraph("Signing shows that the person took part in developing this IEP and has "
                    "received a copy.")
    table(["Name and role", "Signature", "Date"],
          [(f"{n} ({ro})", "", "") for n, ro in members] + [("Learner (optional)", "", "")])

    buf = BytesIO()
    d.save(buf)
    return buf


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", reload=True, env_file=".env")