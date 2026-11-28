# IEP Assist: API reference (Python backend <-> browser)

All endpoints are in `server.py`. The browser calls them only through `static/js/api.js` (one function per endpoint).
Data is JSON. The session is an HttpOnly cookie (`iep_session`) set by `/api/login`. Errors look like `{"error": "message"}` (validation errors also carry `errors` and `first_step`).

Tip: open the app and press **⇄ Data flow** (bottom left). It lists every call with the exact JSON sent and received.

| Function in api.js | Method and path | Sends | Returns |
|---|---|---|---|
| `getConfig()` | GET `/api/config` | nothing | dropdown options, texts, sources, scenarios |
| `login(email, password)` | POST `/api/login` | `{email, password}` | `{user}` and sets cookie |
| `logout()` | POST `/api/logout` | nothing | `{ok}` |
| `getMe()` | GET `/api/me` | nothing | `{user, can_edit, settings}` or `{user: null}` |
| `validate(learner, step)` | POST `/api/validate` | `{learner, step}` | `{errors, flags, warnings}` |
| `listIeps()` | GET `/api/ieps` | nothing | `{ieps: [summary], can_see_all}` |
| `generateIep(learner)` | POST `/api/ieps/generate` | `{learner}` | `{iep}` or 422 `{errors, first_step}` |
| `getIep(id)` | GET `/api/ieps/<id>` | nothing | `{iep, can_edit, checks}` |
| `saveIep(iep, approve)` | PUT `/api/ieps/<id>` | `{iep, approve}` | `{iep, checks}` |
| `deleteIep(id)` | DELETE `/api/ieps/<id>` | nothing | `{ok}` |
| `deleteAllIeps()` | DELETE `/api/ieps` | nothing | `{ok}` |
| `regenerateSection(iep, section)` | POST `/api/ieps/<id>/regenerate` | `{iep, section}` | `{iep, checks}` |
| `goalChecks(goal)` | POST `/api/goal-checks` | `{goal}` | `{checks: [{id,label,passed,note}]}` |
| `downloadExport(id, format)` | GET `/api/ieps/<id>/export?format=pdf\|docx\|txt` | nothing | the file |
| `getScenario(id)` | GET `/api/scenarios/<id>` | nothing | `{learner}` |
| `runTests()` | GET `/api/tests` | nothing | `{scenarios, total, passed}` |
| `saveSettings(settings)` | PUT `/api/settings` | `{settings}` | `{settings}` |
| `getAudit()` | GET `/api/audit` | nothing | `{log}` (coordinator and leader only) |

## The `learner` object (what the form sends)

```json
{
  "learner_name": "Folake Balogun", "grade": "Primary 5", "age": "10",
  "diagnosis": ["ADHD", "Dyslexia"], "co_occurring": true,
  "reading_level": "Approaching Grade Level", "reading_observation": "...", "writing_observation": "...",
  "math_level": "At Grade Level", "math_observation": "...",
  "behaviour_social": "...", "parent_concerns": "...", "learner_strengths": "..."
}
```
Levels: Below Grade Level, Approaching Grade Level, At Grade Level, Above Grade Level, Not Assessed. Age is text on purpose, so a missing age is never invented.

## The `iep` object (what Python returns and the browser edits)

Top level: `id, reference, status ("Draft"|"Completed"), created_at, updated_at, learner, iep_date, diagnosis_note, review_period, strengths[], language_notes[], present_levels[], needs[], goals[], no_goal_messages[], accommodations[], strategies[], missing[], overlap_summary[], trace[], generator_version`.

A goal: `id, domain, area_key, area_label, condition, skill, criterion, timeframe, baseline, evidence[], why, overlap_note, monitoring{measure, method, frequency, collected_by, review_point}`.
Placeholders are strings in square brackets, such as `[Baseline data required] ...`. The browser highlights them. Python must never replace them with invented numbers.

## Roles
`Class teacher` sees and edits own IEPs. `Special-needs coordinator` sees all and can edit. `School leader` sees all, read-only (the server returns 403 on writes).
