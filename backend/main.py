import json
import os
import re
import sqlite3
from datetime import date
from io import BytesIO
from pathlib import Path

import anthropic
from docx import Document
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
# from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("FRONTEND_ORIGINS", "http://localhost:5500,http://127.0.0.1:5500").split(","),
    allow_methods=["*"],
    allow_headers=["*"],
)

DB = "ieps.db"


# ---------------------------------------------------------------
# 1. INPUT: what the frontend SENDS to the backend
#    FastAPI checks every request against this. Wrong or missing
#    fields are rejected automatically with a clear error.
# ---------------------------------------------------------------
class LearnerInput(BaseModel):
    name: str
    grade: str                # e.g. "Basic 5"
    age: int
    diagnosis: list[str]      # ["Dyslexia"] or ["Dyslexia", "ADHD"]
    reading: str
    writing: str
    mathematics: str
    behaviour: str
    strengths: str
    concerns: str


# ---------------------------------------------------------------
# 2. OUTPUT: the IEP the AI returns, and the frontend receives
#    Also used to validate the professional's edits (PUT below).
# ---------------------------------------------------------------
class Goal(BaseModel):
    area: str
    annual_goal: str
    condition: str
    behaviour: str
    criterion: str
    measurement: str
    timeframe: str
    baseline: str
    benchmarks: list[str]
    evidence: str


class Accommodation(BaseModel):
    accommodation: str
    reason: str
    frequency: str


class IEP(BaseModel):
    strengths: list[str]
    present_levels: str
    needs: list[str]
    goals: list[Goal]
    accommodations: list[Accommodation]
    teaching_strategies: list[str]
    services_and_roles: list[str]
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
   timeframe), a baseline, and three benchmarks (end of First, Second, Third Term).
4. Cover the NCPWD checklist: current levels, goals, additional services, professional
   roles, accommodations, evaluation, monitoring and transition (say if transition is
   not relevant for a primary learner).
5. Start from the learner's strengths. Keep the plan manageable: 3 to 5 goals.
6. List anything missing or needing confirmation under information_needed.
7. Use plain, professional language suited to Nigerian classrooms.
8. Write plain text only: no surrounding quotation marks, and real line breaks, never the characters \n.
9. The learner's name, school, class and IEP meeting date are added by the app. Never list them as missing.
10. The reference notes are guidance for you. Do not copy their caution or instruction lines into the plan.
"""

KNOWLEDGE = "\n\n".join(
    p.read_text(encoding="utf-8") for p in sorted(Path("knowledge").glob("*.txt"))
)
SYSTEM = RULES + "\nREFERENCE MATERIAL:\n" + KNOWLEDGE

# Used when no API key is set yet, so you can build and test everything else.
MOCK = {
    "strengths": ["(mock) Speaks clearly and confidently"],
    "present_levels": "(mock) No AI key set. This is placeholder output.",
    "needs": ["(mock) Decoding"],
    "goals": [{
        "area": "Reading", "annual_goal": "(mock) Read 16 of 20 words correctly",
        "condition": "Weekly word list", "behaviour": "Read words aloud",
        "criterion": "16 of 20 on three probes", "measurement": "Teacher word-list probe",
        "timeframe": "End of session", "baseline": "[Baseline data required]",
        "benchmarks": ["Term 1: 11/20", "Term 2: 14/20", "Term 3: 16/20"],
        "evidence": "(mock)",
    }],
    "accommodations": [{"accommodation": "Extra time", "reason": "(mock)", "frequency": "Daily"}],
    "teaching_strategies": ["(mock) Syllable-division routine"],
    "services_and_roles": ["(mock) Class teacher: daily support"],
    "transition": "Not relevant at this stage.",
    "monitoring": "Weekly probe, reviewed every 6 weeks.",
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


# RANDOM INSERT FOR ESCAPED QUOTES AND SUCH:

    # block = next((b for b in msg.content if b.type == "tool_use"), None)
    # if block is None:
    #     raise ValueError("The model did not return an IEP. Please try again.")
    # plan = IEP.model_validate(block.input).model_dump()
    # for k in ("present_levels", "transition", "monitoring"):
    #     plan[k] = plan[k].strip().strip('"').replace("\\n", "\n")
    # return plan
# ---------------------------------------------------------------
# 4. DATABASE: one SQLite file. ai_draft is never changed;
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
    return {
        "id": row["id"],
        "learner": json.loads(row["learner"]),
        "ai_draft": json.loads(row["ai_draft"]),
        "final": json.loads(row["final"]) if row["final"] else None,
        "approved_by": row["approved_by"],
        "approved_at": row["approved_at"],
    }


# ---------------------------------------------------------------
# 5. ROUTES: frontend <-> backend
# ---------------------------------------------------------------
@app.post("/api/ieps/generate")
def generate(learner: LearnerInput):
    data = learner.model_dump()
    # The learner's name is NOT sent to the AI, only stored locally.
    try:
        plan = generate_iep({k: v for k, v in data.items() if k != "name"})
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
    # get_iep(id)
    if get_iep(id)["approved_at"]:
        raise HTTPException(409, "Already approved; cannot edit")

    with db() as c:
        c.execute("UPDATE ieps SET final=? WHERE id=?", (plan.model_dump_json(), id))
    return get_iep(id)
    

@app.post("/api/ieps/{id}/approve")
def approve(id: int, body: Approval):
    get_iep(id)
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
    d.add_heading("Individualised Education Plan (IEP)", 0)
    status = f"Approved by {r['approved_by']} on {r['approved_at']}" if r["approved_by"] else "DRAFT: not yet approved"
    d.add_paragraph(status)
    d.add_paragraph("AI-assisted draft. Review, verify and adapt all content using assessment "
                    "evidence and professional judgement before implementation.")

    d.add_heading("1. Learner profile", 1)
    d.add_paragraph(f"Name: {L['name']}\nGrade: {L['grade']}\nAge: {L['age']}\n"
                    f"Identified need: {', '.join(L['diagnosis'])}")

    def bullets(title, items):
        d.add_heading(title, 1)
        for i in items:
            d.add_paragraph(i, style="List Bullet")

    bullets("2. Strengths", plan["strengths"])
    d.add_heading("3. Present levels", 1)
    d.add_paragraph(plan["present_levels"])
    bullets("4. Identified needs", plan["needs"])

    d.add_heading("5. Measurable annual goals", 1)
    for n, g in enumerate(plan["goals"], 1):
        d.add_heading(f"Goal {n}: {g['area']}", 2)
        d.add_paragraph(g["annual_goal"])
        for label in ("condition", "behaviour", "criterion", "measurement", "timeframe", "baseline", "evidence"):
            d.add_paragraph(f"{label.title()}: {g[label]}")
        for b in g["benchmarks"]:
            d.add_paragraph(b, style="List Bullet")

    d.add_heading("6. Accommodations", 1)
    t = d.add_table(rows=1, cols=3)
    t.style = "Table Grid"
    for cell, text in zip(t.rows[0].cells, ("Accommodation", "Why", "Frequency")):
        cell.text = text
    for a in plan["accommodations"]:
        row = t.add_row().cells
        row[0].text, row[1].text, row[2].text = a["accommodation"], a["reason"], a["frequency"]

    bullets("7. Teaching strategies", plan["teaching_strategies"])
    bullets("8. Services and professional roles", plan["services_and_roles"])
    d.add_heading("9. Transition", 1)
    d.add_paragraph(plan["transition"])
    d.add_heading("10. Progress monitoring", 1)
    d.add_paragraph(plan["monitoring"])
    bullets("11. Information still needed", plan["information_needed"])

    buf = BytesIO()
    d.save(buf)
    return buf


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", reload=True, env_file=".env")


# Serves the owner's HTML/CSS/JS from ./frontend (same address, so no CORS setup).
# Keep this LAST so it doesn't override the /api routes.
# app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")