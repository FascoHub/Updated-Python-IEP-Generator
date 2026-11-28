# IEP Assist: Python backend + plain HTML/CSS/JS frontend

Python (Flask) does everything on the server. The screen is ordinary HTML, CSS and JavaScript with no build step and no React.
Open the app in any browser and edit the files; reload to see changes.

## How to run it

1. Install **Python 3.10 or newer** from python.org (Windows: tick "Add Python to PATH").
2. Unzip this folder.
3. Windows: double-click `run.bat`. Mac/Linux: run `./run.sh`.
   (First run creates a `.venv` folder and installs Flask, reportlab and python-docx, so it needs internet once.)
4. Open **http://localhost:8080** (the Windows script opens it for you).
5. Sign in with `teacher@demo.school`, `coordinator@demo.school` or `leader@demo.school`. Password: `demo-password`.

Manual alternative: `pip install -r requirements.txt` then `python server.py`. Use `PORT=9000 python server.py` for another port.

## Where things are (follow the data)

```
server.py                  <- ALL endpoints (Flask). Start reading here.
iep_assist/                <- Python logic, unchanged from the earlier Python version
  generator.py             <- mock rules engine: learner -> IEP (replace this to add real AI)
  validation.py            <- form checks and deficit-wording screen
  goal_quality.py          <- the nine goal checks
  storage.py               <- SQLite: users, sessions, IEPs, audit, settings
  export.py                <- PDF, Word and text exports
static/                    <- the whole frontend
  index.html
  css/styles.css           <- colours are variables at the top of the file
  js/api.js                <- THE ONLY FILE THAT CALLS THE BACKEND (one function per endpoint)
  js/app.js                <- start-up, routes, page shell
  js/state.js, ui.js       <- shared state, small DOM helpers
  js/views/                <- one file per screen: login, dashboard, wizard, iep, info, settings
  js/devpanel.js           <- the "Data flow" panel
API.md                     <- every endpoint, request and response
tests/test_api.py          <- backend tests (pytest)
tests/e2e_browser.py       <- drives the real UI in Chromium (Playwright)
```

## See the data move

Press **⇄ Data flow** (bottom-left of any page). Every call the browser makes is listed with the JSON sent to Python and the JSON returned.
Example: on the wizard, press Next and watch `POST /api/validate`. Press Generate and watch `POST /api/ieps/generate`.

## Typical changes

- **Change the AI/generation logic:** edit `iep_assist/generator.py` (`generate_iep`). The browser only needs the same JSON shape (see API.md).
- **Add a form field:** add it to `Learner` in `iep_assist/models.py`, to `learner_from()` is automatic, then add the input in `static/js/views/wizard.js`.
- **Add an endpoint:** add a route in `server.py`, then one function in `static/js/api.js`, then call it from a view.
- **Change look and colours:** `static/css/styles.css` (variables at the top) or the in-app Settings page.
- **Frontend on a different server:** serve `static/` elsewhere, install `flask-cors`, enable it in `server.py`, and change the paths in `api.js` to the full server address.

## Tests

```
pytest tests/test_api.py                       # backend, no browser
PORT=8099 python server.py                     # in one terminal
BASE=http://localhost:8099 python tests/e2e_browser.py   # real browser (needs: pip install playwright && playwright install chromium)
```

## Rules the code keeps (do not break these)

- A diagnosis is context only. Goals come from the teacher's written observations.
- No invented baselines, scores or criteria. Gaps stay as `[Baseline data required]`, `[Information not provided]`, `[Teacher observation recommended]`.
- Every draft shows the AI-generated-draft notice and needs teacher review and approval.
- This is a research prototype. Use fictional data only. It makes no claim of legal compliance. Before real use: HTTPS, a managed encrypted database, proper sign-in (SSO and multi-factor), a data protection impact assessment and consent under the Nigeria Data Protection Act 2023.

## Not built yet (from the NCPWD checklist brief)

IEP team table, additional services and facilities fields, transition note, implementation status, dated progress log, signature block, and the checklist-alignment panel.
