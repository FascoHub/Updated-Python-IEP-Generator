"""IEP Assist: Python backend (Flask) serving a plain HTML/CSS/JS frontend.

HOW DATA FLOWS
    Browser (static/js/*)  --fetch JSON-->  this file (/api/...)  -->  iep_assist/*  -->  SQLite
    Every request the browser makes is listed in static/js/api.js, one function per endpoint.
    Every endpoint is in this file, in the same order, with the same names. API.md summarises both.

RUN:   python server.py      then open http://localhost:8080
"""
from __future__ import annotations

import io
import os
from datetime import datetime, timezone
from functools import wraps

from flask import Flask, jsonify, request, send_file, send_from_directory

from iep_assist import reference as ref
from iep_assist.export import to_docx, to_pdf, to_text
from iep_assist.generator import generate_iep, regenerate_section
from iep_assist.goal_quality import check_goal
from iep_assist.models import FIELD_LABELS, LEVELS, Learner
from iep_assist.scenarios import scenarios
from iep_assist.storage import ROLES, Store
from iep_assist.validation import language_flags, soft_warnings, validate_all, validate_step

app = Flask(__name__, static_folder='static', static_url_path='')
store = Store(os.environ.get('IEP_DB', 'data/iep_assist.db'))
COOKIE = 'iep_session'
SCEN = {s['id']: s for s in scenarios()}


# ------------------------------------------------------------------ helpers
def err(message: str, status: int = 400, **extra):
    return jsonify(error=message, **extra), status


def login_required(fn):
    """Reads the session cookie, looks the user up, passes it to the view as `user`."""
    @wraps(fn)
    def wrapper(*a, **kw):
        user = store.user_for(request.cookies.get(COOKIE))
        if not user:
            return err('Please sign in.', 401)
        return fn(user, *a, **kw)
    return wrapper


def can_edit(user: dict) -> bool:
    return user['role'] != 'School leader'  # school leaders are read-only


def learner_from(payload: dict) -> Learner:
    """Build a Learner from browser JSON. Unknown keys are ignored; text is trimmed."""
    d = Learner.from_dict(payload or {})
    d.age = str(d.age or '').strip()
    d.diagnosis = [x for x in (d.diagnosis or []) if isinstance(x, str)]
    d.co_occurring = bool(d.co_occurring)
    return d


def summary(doc: dict) -> dict:
    """Small row for the dashboard list (the full document is only sent when one IEP is opened)."""
    flagged = sum(1 for g in doc['goals'] if any(not c['passed'] for c in check_goal(g)))
    return dict(id=doc['id'], reference=doc['reference'], status=doc['status'], created_at=doc['created_at'],
                updated_at=doc['updated_at'], learner_name=doc['learner']['learner_name'], grade=doc['learner']['grade'],
                diagnosis_note=doc['diagnosis_note'], goal_count=len(doc['goals']), flagged_goals=flagged,
                open_missing=sum(1 for m in doc['missing'] if not m.get('resolved') and m['kind'] != 'not_relevant'))


# --------------------------------------------------------------------- pages
@app.get('/')
def index():
    return send_from_directory(app.static_folder, 'index.html')


# ---------------------------------------------------------- 1. configuration
@app.get('/api/config')
def config():
    """Static options for forms and help pages. No sign-in needed (the login page uses app_name)."""
    return jsonify(app_name=ref.APP_NAME, subtitle=ref.APP_SUBTITLE, grades=ref.GRADES, levels=LEVELS,
                   age_min=ref.AGE_MIN, age_max=ref.AGE_MAX, conditions=ref.DIAGNOSIS_OPTIONS,
                   diagnosis_labels=ref.DIAGNOSIS_LABELS, diagnosis_helper=ref.DIAGNOSIS_HELPER,
                   confirmation_text=ref.CONFIRMATION_TEXT, draft_notice=ref.DRAFT_NOTICE,
                   review_periods=ref.REVIEW_PERIODS, pipeline=ref.PIPELINE_LABELS, field_labels=FIELD_LABELS,
                   sources=ref.SOURCES, security=[dict(name=a, status=b, note=c) for a, b, c in ref.SECURITY_PLACEHOLDERS],
                   privacy_notice=ref.PRIVACY_NOTICE, verified_on=ref.VERIFIED_ON,
                   theme_presets=[dict(name=n, colors=c) for n, c in ref.THEME_PRESETS], default_theme=ref.DEFAULT_THEME,
                   roles=ROLES, scenarios=[dict(id=s['id'], title=s['title'], purpose=s['purpose']) for s in SCEN.values()])


# ----------------------------------------------------------- 2. authentication
@app.post('/api/login')
def login():
    body = request.get_json(silent=True) or {}
    token = store.login(str(body.get('email', '')), str(body.get('password', '')))
    if not token:
        return err('Email or password is not correct.', 401)
    user = store.user_for(token)
    resp = jsonify(user=user)
    resp.set_cookie(COOKIE, token, httponly=True, samesite='Lax', max_age=8 * 3600)
    return resp


@app.post('/api/logout')
@login_required
def logout(user):
    store.logout(request.cookies.get(COOKIE), user)
    resp = jsonify(ok=True)
    resp.delete_cookie(COOKIE)
    return resp


@app.get('/api/me')
def me():
    """Who is signed in? Returns {user: null} (status 200) when nobody is, so the login page loads quietly."""
    user = store.user_for(request.cookies.get(COOKIE))
    if not user:
        return jsonify(user=None)
    return jsonify(user=user, can_edit=can_edit(user), settings=store.get_settings(user['id']))


# ------------------------------------------------------------- 3. validation
@app.post('/api/validate')
@login_required
def validate(user):
    """Body: {learner:{...}, step: 1-4 | null}. Returns step errors, wording flags and soft warnings."""
    body = request.get_json(silent=True) or {}
    d = learner_from(body.get('learner'))
    step = body.get('step')
    errors = validate_step(int(step), d) if step else {}
    flags = language_flags(d)
    all_errors, first = validate_all(d)
    return jsonify(errors=errors, flags=flags, warnings=soft_warnings(d), all_errors=all_errors, first_step=first)


# ------------------------------------------------------------- 4. IEP records
@app.get('/api/ieps')
@login_required
def list_ieps(user):
    return jsonify(ieps=[summary(d) for d in store.list_ieps(user)], can_see_all=store.can_see_all(user))


@app.post('/api/ieps/generate')
@login_required
def generate(user):
    """Body: {learner:{...}}. Validates, generates (mock rules engine), saves and returns the new IEP."""
    if not can_edit(user):
        return err('Your role is read-only.', 403)
    d = learner_from((request.get_json(silent=True) or {}).get('learner'))
    errors, first = validate_all(d)
    if errors:
        return err('Some required information is missing.', 422, errors=errors, first_step=first)
    settings = store.get_settings(user['id'])
    doc = generate_iep(d, sequence=store.next_sequence(), review_period=settings['default_review_period'])
    store.save_iep(user, doc)
    store.audit(user['email'], 'Generated IEP', doc['reference'])
    return jsonify(iep=doc)


@app.get('/api/ieps/<iep_id>')
@login_required
def get_iep(user, iep_id):
    doc = store.get_iep(user, iep_id)
    if not doc:
        return err('That IEP could not be found, or you do not have permission to view it.', 404)
    store.audit(user['email'], 'Viewed IEP', doc['reference'])
    return jsonify(iep=doc, can_edit=can_edit(user), checks={g['id']: check_goal(g) for g in doc['goals']})


@app.put('/api/ieps/<iep_id>')
@login_required
def save_iep(user, iep_id):
    """Body: {iep:{...full document...}, approve: bool}. The browser edits the document, the server stores it."""
    if not can_edit(user):
        return err('Your role is read-only.', 403)
    body = request.get_json(silent=True) or {}
    doc = body.get('iep') or {}
    if doc.get('id') != iep_id:
        return err('Document id does not match the URL.', 400)
    if body.get('approve'):
        doc['status'] = 'Completed'
    doc['updated_at'] = datetime.now(timezone.utc).isoformat()
    if not store.save_iep(user, doc):
        return err('You do not have permission to change this IEP.', 403)
    store.audit(user['email'], 'Approved IEP' if body.get('approve') else 'Saved IEP', doc['reference'])
    return jsonify(iep=doc, checks={g['id']: check_goal(g) for g in doc['goals']})


@app.delete('/api/ieps/<iep_id>')
@login_required
def delete_iep(user, iep_id):
    doc = store.get_iep(user, iep_id)
    if not doc or not store.delete_iep(user, iep_id):
        return err('You do not have permission to delete this IEP.', 403)
    store.audit(user['email'], 'Deleted IEP', doc['reference'])
    return jsonify(ok=True)


@app.delete('/api/ieps')
@login_required
def delete_all(user):
    store.delete_all(user)
    store.audit(user['email'], 'Deleted all visible IEPs', '')
    return jsonify(ok=True)


@app.post('/api/ieps/<iep_id>/regenerate')
@login_required
def regenerate(user, iep_id):
    """Body: {iep:{...current edited document...}, section:'goals'}. Returns the document with that section rebuilt."""
    if not can_edit(user):
        return err('Your role is read-only.', 403)
    body = request.get_json(silent=True) or {}
    doc, key = body.get('iep'), body.get('section')
    if not doc or doc.get('id') != iep_id or key not in ('profile', 'strengths', 'present_levels', 'needs', 'goals',
                                                          'accommodations', 'strategies', 'monitoring', 'missing'):
        return err('Unknown section.', 400)
    new = regenerate_section(doc, key)
    store.audit(user['email'], 'Regenerated section', f"{doc['reference']}: {key}")
    return jsonify(iep=new, checks={g['id']: check_goal(g) for g in new['goals']})


@app.post('/api/goal-checks')
@login_required
def goal_checks(user):
    """Body: {goal:{...}}. The nine live quality checks shown beside each goal."""
    g = (request.get_json(silent=True) or {}).get('goal')
    if not isinstance(g, dict) or not all(k in g for k in ('condition', 'skill', 'criterion', 'timeframe', 'baseline', 'evidence', 'monitoring')):
        return err('Goal is incomplete.', 400)
    return jsonify(checks=check_goal(g))


@app.get('/api/ieps/<iep_id>/export')
@login_required
def export(user, iep_id):
    """Query: ?format=pdf|docx|txt"""
    doc = store.get_iep(user, iep_id)
    if not doc:
        return err('Not found.', 404)
    fmt = request.args.get('format', 'pdf')
    makers = {'pdf': (to_pdf, 'application/pdf'), 'docx': (to_docx, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'),
              'txt': (lambda i: to_text(i).encode(), 'text/plain')}
    if fmt not in makers:
        return err('Unknown format.', 400)
    maker, mime = makers[fmt]
    store.audit(user['email'], f'Exported IEP ({fmt})', doc['reference'])
    return send_file(io.BytesIO(maker(doc)), mimetype=mime, as_attachment=True, download_name=f"{doc['reference']}.{fmt}")


# --------------------------------------------------- 5. scenarios and tests
@app.get('/api/scenarios/<sid>')
@login_required
def scenario(user, sid):
    s = SCEN.get(sid)
    if not s:
        return err('Unknown scenario.', 404)
    return jsonify(id=sid, title=s['title'], learner=s['learner'].to_dict())


@app.get('/api/tests')
@login_required
def tests(user):
    """Runs every fictional scenario through the generator and checks its expected outcomes."""
    out = []
    for s in SCEN.values():
        doc = generate_iep(s['learner'])
        checks = [dict(label=l, passed=bool(ok)) for l, ok in s['expect'](doc)]
        out.append(dict(id=s['id'], title=s['title'], purpose=s['purpose'], checks=checks, goals=len(doc['goals'])))
    total = sum(len(x['checks']) for x in out)
    passed = sum(c['passed'] for x in out for c in x['checks'])
    return jsonify(scenarios=out, total=total, passed=passed)


# ------------------------------------------------------ 6. settings and audit
@app.get('/api/settings')
@login_required
def get_settings(user):
    return jsonify(settings=store.get_settings(user['id']))


@app.put('/api/settings')
@login_required
def put_settings(user):
    s = (request.get_json(silent=True) or {}).get('settings') or {}
    base = store.get_settings(user['id'])
    allowed = {k: s[k] for k in ('reveal_names', 'default_review_period', 'app_name', 'theme', 'show_hero', 'text_size') if k in s}
    if 'default_review_period' in allowed and allowed['default_review_period'] not in ref.REVIEW_PERIODS:
        allowed.pop('default_review_period')
    if 'text_size' in allowed and allowed['text_size'] not in ('normal', 'large', 'larger'):
        allowed.pop('text_size')
    base.update(allowed)
    store.save_settings(user['id'], base)
    return jsonify(settings=store.get_settings(user['id']))


@app.get('/api/audit')
@login_required
def audit(user):
    if not store.can_see_all(user):
        return err('Only coordinators and school leaders can view the activity log.', 403)
    return jsonify(log=store.audit_log())


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 8080))
    print(f'IEP Assist running at http://localhost:{port}')
    app.run(host='127.0.0.1', port=port, debug=bool(os.environ.get('DEBUG')))
