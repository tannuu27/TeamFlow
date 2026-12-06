import csv
import io
import logging
from datetime import datetime
from flask import (Blueprint, render_template, redirect, url_for,
                   request, flash, jsonify, abort, Response, session)
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import or_, and_

from app import db, mail
from app.models import User, Project, Task, Notification, Message, TaskAudit

main = Blueprint('main', __name__)
logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

AVATAR_COLORS = [
    '#4f46e5','#059669','#dc2626','#d97706',
    '#0891b2','#7c3aed','#db2777','#ea580c',
    '#16a34a','#2563eb','#9333ea','#c2410c',
]


def _next_color():
    count = User.query.count()
    return AVATAR_COLORS[count % len(AVATAR_COLORS)]


def leader_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated:
            abort(403)
        # In dual-role, check session view mode
        if _effective_role() != 'leader':
            abort(403)
        return f(*args, **kwargs)
    return decorated


def _effective_role():
    """Return the view mode the user is currently browsing in."""
    if not current_user.is_authenticated:
        return 'member'
    return session.get('view_mode', current_user.role)


def notify(user_id, message, ntype='info', link=None):
    n = Notification(user_id=user_id, message=message, type=ntype, link=link)
    db.session.add(n)


def _send_email(to, subject, body, html=None):
    """Send an email; silently log and continue on failure. Never blocks the request."""
    try:
        import threading

        from flask_mail import Message as MailMessage
        from flask import current_app
        if not current_app.config.get('MAIL_USERNAME'):
            logger.info('[Mail disabled] To:%s | %s', to, subject)
            return

        app = current_app._get_current_object()

        def _do_send():
            with app.app_context():
                try:
                    msg = MailMessage(subject, recipients=[to], body=body, html=html or body)
                    mail.send(msg)
                except Exception as exc:
                    logger.warning('Email send failed: %s', exc)

        threading.Thread(target=_do_send, daemon=True).start()
    except Exception as exc:
        logger.warning('Email send failed: %s', exc)


REGISTER_URL = 'https://teamflow-gu3b.onrender.com/register'


def _invite_email_html(project_name, leader_name, task, due_str, register_url=REGISTER_URL):
    """Styled HTML invitation email with a call-to-action button."""
    task_html = ''
    if task:
        task_html = f'''
        <tr>
          <td style="padding:14px 18px;background:#f8faff;border-radius:10px">
            <p style="margin:0 0 6px;font-size:15px;color:#111827"><strong>📋 Your Task:</strong></p>
            <p style="margin:0 0 4px;font-size:16px;color:#4f46e5;font-weight:700">{task}</p>
            <p style="margin:0;font-size:13px;color:#6b7280">📅 Due: {due_str}</p>
          </td>
        </tr>'''
    return f'''<!DOCTYPE html>
<html><body style="margin:0;padding:0;background:#f1f5f9;font-family:'Segoe UI',Arial,sans-serif">
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:linear-gradient(135deg,#eef2ff,#fdf2f8);padding:34px 12px">
    <tr><td align="center">
      <table role="presentation" width="520" cellpadding="0" cellspacing="0"
             style="background:#ffffff;border-radius:18px;box-shadow:0 10px 40px rgba(79,70,229,.16);overflow:hidden">
        <tr>
          <td style="background:linear-gradient(120deg,#4f46e5,#818cf8 55%,#db2777);padding:30px 28px;text-align:center">
            <div style="font-size:30px">🚀</div>
            <h1 style="color:#ffffff;margin:8px 0 4px;font-size:22px">You've been invited to TeamFlow</h1>
            <p style="color:#e0e7ff;margin:0;font-size:14px">Project: <strong>{project_name}</strong></p>
          </td>
        </tr>
        <tr><td style="padding:26px 28px 10px;color:#1f2937;font-size:15px;line-height:1.7">
          <p style="margin:0 0 14px">Hi there 👋</p>
          <p style="margin:0 0 18px"><strong>{leader_name}</strong> (Team Leader) has added you to the project
          <strong style="color:#4f46e5">"{project_name}"</strong> on TeamFlow.</p>
        </td></tr>
        <tr><td style="padding:0 28px 6px"><table role="presentation" width="100%" cellpadding="0" cellspacing="0">{task_html}</table></td></tr>
        <tr><td align="center" style="padding:26px 28px 30px">
          <a href="{register_url}"
             style="display:inline-block;background:linear-gradient(120deg,#4f46e5,#818cf8);color:#ffffff;text-decoration:none;
                    font-weight:700;font-size:15px;padding:14px 38px;border-radius:999px;
                    box-shadow:0 6px 18px rgba(79,70,229,.35)">Create My Account →</a>
          <p style="margin:16px 0 0;font-size:12.5px;color:#9ca3af">
            Sign up with <strong>this email address</strong> to claim your account and see your tasks instantly.
          </p>
        </td></tr>
        <tr><td style="background:#f8fafc;padding:14px 28px;text-align:center;font-size:12px;color:#94a3b8;border-top:1px solid #e2e8f0">
          TeamFlow · Role-Based Team Collaboration
        </td></tr>
      </table>
    </td></tr>
  </table>
</body></html>'''


def _member_matrix(leader_id):
    """Return per-member stats for projects led by leader_id."""
    project_ids = [p.id for p in Project.query.filter_by(leader_id=leader_id).all()]
    if not project_ids:
        return []
    # Collect unique members across those projects
    seen = set()
    rows = []
    for pid in project_ids:
        project = Project.query.get(pid)
        for m in project.members:
            if m.id in seen:
                continue
            seen.add(m.id)
            tasks = Task.query.filter_by(assignee_id=m.id, project_id=pid).all()
            total = len(tasks)
            done  = sum(1 for t in tasks if t.status == 'Done')
            over  = sum(1 for t in tasks if t.is_overdue)
            avg   = int(sum(t.progress for t in tasks) / total) if total else 0
            rows.append({'user': m, 'total': total, 'done': done, 'overdue': over, 'avg': avg})
    return rows


# ─────────────────────────────────────────────────────────────────────────────
# Auth
# ─────────────────────────────────────────────────────────────────────────────

@main.route('/', methods=['GET'])
def index():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    return redirect(url_for('main.login'))


@main.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    if request.method == 'POST':
        email    = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        user = User.query.filter_by(email=email).first()

        if not user:
            flash('Invalid email or password.', 'danger')
            return render_template('auth/login.html')

        # Invited member who has not set a password yet — never a 500, always a clear path
        if user.is_pending or not user.password_set:
            flash('Your account was created via a team invitation. Please sign up with this email '
                  'to set your password and activate your projects and tasks.', 'info')
            return redirect(url_for('main.register'))

        if check_password_hash(user.password, password):
            login_user(user, remember=True)
            session['view_mode'] = user.role
            flash(f'Welcome back, {user.name}!', 'success')
            return redirect(url_for('main.dashboard'))

        flash('Invalid email or password.', 'danger')
    return render_template('auth/login.html')


@main.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.dashboard'))
    if request.method == 'POST':
        name     = request.form.get('name', '').strip()
        email    = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm  = request.form.get('confirm_password', '')
        role     = request.form.get('role', 'member')

        if not name or not email or not password or not confirm:
            flash('All fields are required.', 'danger')
            return render_template('auth/register.html')
        if '@' not in email or '.' not in email.split('@')[-1]:
            flash('Please enter a valid email address.', 'danger')
            return render_template('auth/register.html')
        if role not in ('leader', 'member'):
            flash('Invalid role selected.', 'danger')
            return render_template('auth/register.html')
        if password != confirm:
            flash('Passwords do not match.', 'danger')
            return render_template('auth/register.html')
        if len(password) < 6:
            flash('Password must be at least 6 characters.', 'danger')
            return render_template('auth/register.html')

        existing = User.query.filter_by(email=email).first()
        if existing and not existing.is_pending:
            flash('An account with that email already exists.', 'danger')
            return render_template('auth/register.html')

        if existing and existing.is_pending:
            # Activate the invited account — the member claims it by signing up
            # with the exact Gmail the leader invited.
            existing.name       = name
            existing.password   = generate_password_hash(password)
            existing.role       = 'member'
            existing.is_pending = False
            existing.is_invited = False
            existing.password_set = True
            existing.avatar_color = _next_color()
            db.session.commit()
            login_user(existing, remember=True)
            session['view_mode'] = 'member'
            flash(f'Welcome to TeamFlow, {name}! Your invited account is now active — '
                  f'your projects and tasks are ready.', 'success')
            return redirect(url_for('main.dashboard'))

        color = _next_color()
        user = User(name=name, email=email,
                    password=generate_password_hash(password),
                    role=role, avatar_color=color,
                    is_invited=False, password_set=True)
        db.session.add(user)
        db.session.commit()
        login_user(user, remember=True)
        session['view_mode'] = role
        flash(f'Welcome to TeamFlow, {name}!', 'success')
        return redirect(url_for('main.dashboard'))
    return render_template('auth/register.html')


@main.route('/logout')
@login_required
def logout():
    logout_user()
    session.pop('view_mode', None)
    flash('You have been logged out.', 'info')
    return redirect(url_for('main.login'))


@main.route('/switch_view/<mode>')
@login_required
def switch_view(mode):
    if mode in ('leader', 'member'):
        session['view_mode'] = mode
    return redirect(request.referrer or url_for('main.dashboard'))


# ─────────────────────────────────────────────────────────────────────────────
# Dashboard
# ─────────────────────────────────────────────────────────────────────────────

@main.route('/dashboard')
@login_required
def dashboard():
    view = _effective_role()
    if view == 'leader':
        projects  = Project.query.filter_by(leader_id=current_user.id).all()
        # For member matrix, use all roles
        all_members_set = set()
        for p in projects:
            for m in p.members:
                all_members_set.add(m)
        members   = list(all_members_set)
        all_tasks = Task.query.join(Project).filter(Project.leader_id == current_user.id).all()
        urgent    = [t for t in all_tasks if t.priority in ('Urgent', 'High') and t.status != 'Done']
        urgent.sort(key=lambda t: t.priority_level)

        project_chart = {
            'labels':   [p.name for p in projects],
            'progress': [p.progress for p in projects],
            'colors':   AVATAR_COLORS[:len(projects)],
        }
        member_chart = {
            'labels': [m.name for m in members],
            'values': [],
            'colors': [m.avatar_color for m in members],
        }
        for m in members:
            tasks = Task.query.filter(
                Task.assignee_id == m.id,
                Task.project_id.in_([p.id for p in projects])
            ).all()
            avg = int(sum(t.progress for t in tasks) / len(tasks)) if tasks else 0
            member_chart['values'].append(avg)

        matrix = _member_matrix(current_user.id)
        return render_template('leader/dashboard.html',
                               projects=projects, members=members,
                               all_tasks=all_tasks, urgent_tasks=urgent,
                               project_chart=project_chart,
                               member_chart=member_chart, matrix=matrix)
    else:
        my_tasks = current_user.tasks_assigned.all()
        my_tasks = sorted(my_tasks, key=lambda t: (t.priority_level, t.due_date or datetime.max))
        # Projects where user is a member OR a leader
        member_projects = list(current_user.projects)
        led_projects    = Project.query.filter_by(leader_id=current_user.id).all()
        all_projects    = {p.id: p for p in member_projects + led_projects}
        projects        = list(all_projects.values())

        peer_ids = set()
        for p in projects:
            for m in p.members:
                if m.id != current_user.id:
                    peer_ids.add(m.id)
        peers = User.query.filter(User.id.in_(peer_ids)).all()
        peer_progress = []
        for peer in peers:
            peer_tasks = Task.query.filter_by(assignee_id=peer.id).all()
            avg = int(sum(t.progress for t in peer_tasks) / len(peer_tasks)) if peer_tasks else 0
            peer_progress.append({'user': peer, 'avg': avg, 'total': len(peer_tasks)})

        done_count  = sum(1 for t in my_tasks if t.status == 'Done')
        inpro_count = sum(1 for t in my_tasks if t.status == 'In Progress')
        todo_count  = sum(1 for t in my_tasks if t.status == 'To-Do')
        my_chart = {
            'labels': ['Done', 'In Progress', 'To-Do'],
            'values': [done_count, inpro_count, todo_count],
            'colors': ['#059669', '#4f46e5', '#94a3b8'],
        }
        return render_template('member/dashboard.html',
                               my_tasks=my_tasks, projects=projects,
                               peer_progress=peer_progress, my_chart=my_chart)


# ─────────────────────────────────────────────────────────────────────────────
# Projects
# ─────────────────────────────────────────────────────────────────────────────

@main.route('/projects')
@login_required
def projects():
    view = _effective_role()
    if view == 'leader':
        projs = Project.query.filter_by(leader_id=current_user.id).all()
    else:
        member_projs = list(current_user.projects)
        led_projs    = Project.query.filter_by(leader_id=current_user.id).all()
        seen = {p.id for p in member_projs}
        for p in led_projs:
            if p.id not in seen:
                member_projs.append(p)
        projs = member_projs
    return render_template('projects/list.html', projects=projs)


@main.route('/projects/create', methods=['GET', 'POST'])
@login_required
def create_project():
    if _effective_role() != 'leader':
        abort(403)
    # All users except self — invited (pending) members included so the
    # leader can re-assign or re-invite them by picking them from the search.
    all_users = User.query.filter(User.id != current_user.id).all()
    # Pre-serialize to plain JSON-safe dicts for the member search UI
    # (User ORM objects cannot be passed through the tojson filter safely)
    all_users_data = [{'id': u.id, 'name': u.name, 'email': u.email,
                       'avatar_color': u.avatar_color or '#4f46e5',
                       'initials': u.initials}
                      for u in all_users]

    if request.method == 'POST':
        name        = request.form.get('name', '').strip()
        description = request.form.get('description', '').strip()
        deadline_s  = request.form.get('deadline', '').strip()
        team_size   = request.form.get('team_size', '').strip()

        if not name:
            flash('Project name is required.', 'danger')
            return render_template('projects/create.html', all_users_data=all_users_data)

        deadline = None
        if deadline_s:
            try:
                deadline = datetime.strptime(deadline_s, '%Y-%m-%d')
            except ValueError:
                flash('Invalid deadline format.', 'danger')
                return render_template('projects/create.html', all_users_data=all_users_data)

        project = Project(name=name, description=description,
                          leader_id=current_user.id, deadline=deadline,
                          team_size=int(team_size) if team_size.isdigit() else None)
        db.session.add(project)
        db.session.flush()

        # Process member rows submitted via the dynamic form. Row indices can
        # be non-contiguous (rows are removable), so discover them by regex.
        import re as _re
        row_ids = sorted(
            int(m.group(1)) for k in request.form
            if (m := _re.match(r'^member_email_(\d+)$', k))
        )
        for member_index in row_ids:
            member_email      = request.form.get(f'member_email_{member_index}', '').strip().lower()
            # Tolerate "Name <email>" values from browser autocompletion
            if '<' in member_email and '>' in member_email:
                member_email = member_email.split('<', 1)[1].split('>', 1)[0].strip().lower()
            member_name       = request.form.get(f'member_name_{member_index}', '').strip()
            task_title        = request.form.get(f'task_title_{member_index}', '').strip()
            task_desc         = request.form.get(f'task_desc_{member_index}', '').strip()
            task_priority     = request.form.get(f'task_priority_{member_index}', 'Medium')
            task_due_s        = request.form.get(f'task_due_{member_index}', '').strip()

            if not member_email:
                continue

            # Find or create the user (pre-linked, passwordless invite)
            member = User.query.filter_by(email=member_email).first()
            is_new_invite = False
            if not member:
                member = User(
                    name=member_name or member_email.split('@')[0].title(),
                    email=member_email,
                    password=generate_password_hash('pending-invite-' + member_email),
                    role='member',
                    avatar_color=_next_color(),
                    is_pending=True,
                    is_invited=True,
                    password_set=False,
                )
                db.session.add(member)
                db.session.flush()
                is_new_invite = True

            if member not in project.members:
                project.members.append(member)

            # Create the task if title given
            task_due = None
            if task_due_s:
                try:
                    task_due = datetime.strptime(task_due_s, '%Y-%m-%d')
                except ValueError:
                    pass
            if task_title:
                task = Task(
                    title=task_title, description=task_desc,
                    project_id=project.id, assignee_id=member.id,
                    created_by_id=current_user.id,
                    priority=task_priority, due_date=task_due,
                )
                db.session.add(task)
                db.session.flush()
                db.session.add(TaskAudit(
                    task_id=task.id, actor_id=current_user.id,
                    action=f'Task created and assigned to {member.name} | Priority: {task_priority}',
                    new_progress=0, new_status='To-Do',
                ))
                due_str = task_due.strftime('%d %b %Y') if task_due else 'No deadline'
                # In-app notification for every member (pending ones see it on activation)
                notify(member.id,
                       f'New task "{task_title}" on project "{name}" | Due: {due_str}',
                       'task_assigned', url_for('main.task_detail', task_id=task.id))

            due_str = task_due.strftime('%d %b %Y') if task_due else (task_due_s or 'Not set')
            subject = (f'You\'ve been invited to TeamFlow – Project: {name}'
                       if (member.is_pending or is_new_invite)
                       else f'You\'ve been added to project: {name} on TeamFlow')
            body = (f'Hi {member.name},\n\n'
                    f'{current_user.name} has added you to the project "{name}" on TeamFlow.\n\n'
                    f'Your assigned task: {task_title or "(no task yet)"}\n'
                    f'Due: {due_str}\n\n'
                    f'Sign up at {REGISTER_URL} with this email to start tracking your progress.\n\n'
                    f'— TeamFlow')
            html = _invite_email_html(name, current_user.name, task_title or None, due_str)
            # Non-blocking: never fails project creation, even without SMTP env vars
            _send_email(member_email, subject, body, html=html)

        db.session.commit()
        flash(f'Project "{name}" created successfully.', 'success')
        return redirect(url_for('main.projects'))
    return render_template('projects/create.html', all_users_data=all_users_data)


@main.route('/projects/<int:project_id>')
@login_required
def project_detail(project_id):
    project = Project.query.get_or_404(project_id)
    is_leader_of = (project.leader_id == current_user.id)
    is_member_of = current_user in project.members
    if not is_leader_of and not is_member_of:
        abort(403)
    tasks = project.tasks.all()
    tasks.sort(key=lambda t: (t.priority_level, t.due_date or datetime.max))
    all_users = User.query.filter_by(is_pending=False).all()
    return render_template('projects/detail.html', project=project, tasks=tasks,
                           all_users=all_users, is_leader_of=is_leader_of)


@main.route('/projects/<int:project_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_project(project_id):
    if _effective_role() != 'leader':
        abort(403)
    project     = Project.query.get_or_404(project_id)
    if project.leader_id != current_user.id:
        abort(403)
    # All users, including invited-but-pending ones, so nobody gets dropped
    all_users = User.query.filter(User.id != current_user.id).all()
    all_users_data = [{'id': u.id, 'name': u.name, 'email': u.email,
                       'avatar_color': u.avatar_color or '#4f46e5',
                       'initials': u.initials}
                      for u in all_users]
    if request.method == 'POST':
        project.name        = request.form.get('name', project.name).strip()
        project.description = request.form.get('description', '').strip()
        deadline_s          = request.form.get('deadline', '')
        member_ids          = request.form.getlist('members')
        if deadline_s:
            try:
                project.deadline = datetime.strptime(deadline_s, '%Y-%m-%d')
            except ValueError:
                flash('Invalid deadline.', 'danger')

        # Keep every existing member that is still checked (checkbox list
        # contains existing + other users), then append new email rows.
        project.members = []
        for mid in member_ids:
            user = User.query.get(int(mid))
            if user:
                project.members.append(user)

        # Add-new-member rows (email only — never a password). Indices may be
        # non-contiguous, so discover them by regex.
        import re as _re
        row_ids = sorted(
            int(m.group(1)) for k in request.form
            if (m := _re.match(r'^member_email_(\d+)$', k))
        )
        for idx in row_ids:
            member_email = request.form.get(f'member_email_{idx}', '').strip().lower()
            if '<' in member_email and '>' in member_email:
                member_email = member_email.split('<', 1)[1].split('>', 1)[0].strip().lower()
            member_name = request.form.get(f'member_name_{idx}', '').strip()
            if not member_email:
                continue
            member = User.query.filter_by(email=member_email).first()
            if not member:
                member = User(
                    name=member_name or member_email.split('@')[0].title(),
                    email=member_email,
                    password=generate_password_hash('pending-invite-' + member_email),
                    role='member', avatar_color=_next_color(),
                    is_pending=True, is_invited=True, password_set=False,
                )
                db.session.add(member)
                db.session.flush()
            if member not in project.members:
                project.members.append(member)
                _send_email(member_email,
                            f'You\'ve been invited to TeamFlow – Project: {project.name}',
                            f'Hi {member.name},\n\n{current_user.name} added you to the project '
                            f'"{project.name}".\n\nSign up at {REGISTER_URL} with this email.\n\n— TeamFlow',
                            html=_invite_email_html(project.name, current_user.name, None, 'Not set'))

        db.session.commit()
        flash('Project updated.', 'success')
        return redirect(url_for('main.project_detail', project_id=project.id))
    return render_template('projects/edit.html', project=project,
                           all_members=all_users, all_users_data=all_users_data)


@main.route('/projects/<int:project_id>/delete', methods=['POST'])
@login_required
def delete_project(project_id):
    if _effective_role() != 'leader':
        abort(403)
    project = Project.query.get_or_404(project_id)
    if project.leader_id != current_user.id:
        abort(403)
    db.session.delete(project)
    db.session.commit()
    flash('Project deleted.', 'info')
    return redirect(url_for('main.projects'))


# ─────────────────────────────────────────────────────────────────────────────
# Tasks
# ─────────────────────────────────────────────────────────────────────────────

@main.route('/tasks')
@login_required
def tasks():
    view = _effective_role()
    if view == 'leader':
        all_tasks = (Task.query.join(Project)
                     .filter(Project.leader_id == current_user.id).all())
        all_tasks.sort(key=lambda t: (t.priority_level, t.due_date or datetime.max))
        return render_template('tasks/list.html', tasks=all_tasks, is_leader=True)
    else:
        my_tasks = current_user.tasks_assigned.all()
        my_tasks.sort(key=lambda t: (t.priority_level, t.due_date or datetime.max))
        return render_template('tasks/list.html', tasks=my_tasks, is_leader=False)


@main.route('/tasks/create', methods=['GET', 'POST'])
@login_required
def create_task():
    if _effective_role() != 'leader':
        abort(403)
    projects = Project.query.filter_by(leader_id=current_user.id).all()
    # Include invited (pending) members so tasks can be assigned to them too
    all_users = User.query.filter(User.id != current_user.id).all()
    if request.method == 'POST':
        title       = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        project_id  = request.form.get('project_id', type=int)
        assignee_id = request.form.get('assignee_id', type=int)
        priority    = request.form.get('priority', 'Medium')
        due_date_s  = request.form.get('due_date', '').strip()

        if not title or not project_id or not assignee_id:
            flash('Title, project and assignee are required.', 'danger')
            return render_template('tasks/create.html', projects=projects, all_users=all_users)

        project  = Project.query.get_or_404(project_id)
        assignee = User.query.get_or_404(assignee_id)
        if project.leader_id != current_user.id:
            abort(403)

        due_date = None
        if due_date_s:
            try:
                due_date = datetime.strptime(due_date_s, '%Y-%m-%d')
            except ValueError:
                flash('Invalid due date.', 'danger')

        task = Task(title=title, description=description,
                    project_id=project_id, assignee_id=assignee_id,
                    created_by_id=current_user.id, priority=priority, due_date=due_date)
        db.session.add(task)
        db.session.flush()

        db.session.add(TaskAudit(
            task_id=task.id, actor_id=current_user.id,
            action=f'Task created and assigned to {assignee.name} | Priority: {priority}',
            new_progress=0, new_status='To-Do',
        ))

        due_str = due_date.strftime('%d %b %Y') if due_date else 'No deadline'
        notify(assignee_id,
               f'New task assigned: "{title}" | Priority: {priority} | Due: {due_str}',
               'task_assigned', url_for('main.task_detail', task_id=task.id))

        db.session.commit()
        flash(f'Task "{title}" assigned to {assignee.name}.', 'success')
        return redirect(url_for('main.tasks'))
    return render_template('tasks/create.html', projects=projects, all_users=all_users)


@main.route('/tasks/<int:task_id>')
@login_required
def task_detail(task_id):
    task = Task.query.get_or_404(task_id)
    is_leader_of = (task.project.leader_id == current_user.id)
    is_assignee  = (task.assignee_id == current_user.id)
    if not is_leader_of and not is_assignee:
        abort(403)
    audit = task.audit_log.order_by(TaskAudit.created_at.desc()).all()
    # Fetch all tasks on the same project for team visibility
    team_tasks = task.project.tasks.all()
    return render_template('tasks/detail.html', task=task, audit=audit,
                           team_tasks=team_tasks, is_leader_of=is_leader_of)


@main.route('/tasks/<int:task_id>/edit', methods=['GET', 'POST'])
@login_required
def edit_task(task_id):
    if _effective_role() != 'leader':
        abort(403)
    task      = Task.query.get_or_404(task_id)
    projects  = Project.query.filter_by(leader_id=current_user.id).all()
    all_users = User.query.filter(User.id != current_user.id).all()
    if request.method == 'POST':
        task.title       = request.form.get('title', task.title).strip()
        task.description = request.form.get('description', '').strip()
        task.priority    = request.form.get('priority', task.priority)
        due_date_s       = request.form.get('due_date', '')
        new_assignee_id  = request.form.get('assignee_id', type=int)

        if due_date_s:
            try:
                task.due_date = datetime.strptime(due_date_s, '%Y-%m-%d')
            except ValueError:
                flash('Invalid due date.', 'danger')

        if new_assignee_id and new_assignee_id != task.assignee_id:
            old_name = task.assignee.name
            task.assignee_id = new_assignee_id
            new_assignee = User.query.get(new_assignee_id)
            db.session.add(TaskAudit(
                task_id=task.id, actor_id=current_user.id,
                action=f'Task reassigned from {old_name} to {new_assignee.name}',
            ))
            notify(new_assignee_id,
                   f'Task reassigned to you: "{task.title}"',
                   'task_assigned', url_for('main.task_detail', task_id=task.id))

        task.updated_at = datetime.utcnow()
        db.session.commit()
        flash('Task updated.', 'success')
        return redirect(url_for('main.task_detail', task_id=task.id))
    return render_template('tasks/edit.html', task=task, projects=projects, all_users=all_users)


@main.route('/tasks/<int:task_id>/delete', methods=['POST'])
@login_required
def delete_task(task_id):
    if _effective_role() != 'leader':
        abort(403)
    task = Task.query.get_or_404(task_id)
    db.session.delete(task)
    db.session.commit()
    flash('Task deleted.', 'info')
    return redirect(url_for('main.tasks'))


@main.route('/tasks/<int:task_id>/start', methods=['POST'])
@login_required
def start_task(task_id):
    task = Task.query.get_or_404(task_id)
    if task.assignee_id != current_user.id:
        return jsonify({'error': 'Not your task'}), 403
    if task.status == 'To-Do':
        old_status = task.status
        task.status = 'In Progress'
        if task.progress == 0:
            task.progress = 1
        task.updated_at = datetime.utcnow()
        db.session.add(TaskAudit(
            task_id=task.id, actor_id=current_user.id,
            action=f'{current_user.name} started the task',
            old_status=old_status, new_status='In Progress',
            old_progress=0, new_progress=task.progress,
        ))
        db.session.commit()
    return jsonify({'status': task.status, 'progress': task.progress})


@main.route('/tasks/<int:task_id>/update_progress', methods=['POST'])
@login_required
def update_progress(task_id):
    task = Task.query.get_or_404(task_id)
    # Leader in leader mode cannot update progress
    if _effective_role() == 'leader' and task.project.leader_id == current_user.id:
        return jsonify({'error': 'Only the assigned member can update progress.'}), 403
    if task.assignee_id != current_user.id:
        return jsonify({'error': 'You can only update your own tasks.'}), 403

    data     = request.get_json(silent=True) or {}
    progress = data.get('progress')
    status   = data.get('status')

    old_progress = task.progress
    old_status   = task.status

    if progress is not None:
        progress = int(progress)
        if not 0 <= progress <= 100:
            return jsonify({'error': 'Progress must be 0–100'}), 400
        task.progress = progress
        if progress == 100:
            task.status = 'Done'
        elif progress > 0:
            task.status = 'In Progress'
        else:
            task.status = 'To-Do'

    if status and status in ('To-Do', 'In Progress', 'Done'):
        task.status = status

    task.updated_at = datetime.utcnow()

    changes = []
    if task.progress != old_progress:
        changes.append(f'progress from {old_progress}% to {task.progress}%')
    if task.status != old_status:
        changes.append(f'status from "{old_status}" to "{task.status}"')
    if changes:
        db.session.add(TaskAudit(
            task_id=task.id, actor_id=current_user.id,
            action=f'{current_user.name} updated {" and ".join(changes)}',
            old_progress=old_progress, new_progress=task.progress,
            old_status=old_status, new_status=task.status,
        ))

    db.session.commit()
    return jsonify({'progress': task.progress, 'status': task.status})


# ─────────────────────────────────────────────────────────────────────────────
# Members  (Leader view only)
# ─────────────────────────────────────────────────────────────────────────────

@main.route('/members')
@login_required
def members():
    if _effective_role() != 'leader':
        abort(403)
    # Show all non-pending users who are members of projects led by current user
    project_ids = [p.id for p in Project.query.filter_by(leader_id=current_user.id).all()]
    all_members = []
    seen = set()
    for pid in project_ids:
        p = Project.query.get(pid)
        for m in p.members:
            if m.id not in seen:
                seen.add(m.id)
                all_members.append(m)
    return render_template('leader/members.html', members=all_members)


@main.route('/members/add', methods=['GET', 'POST'])
@login_required
def add_member():
    if _effective_role() != 'leader':
        abort(403)
    if request.method == 'POST':
        name     = request.form.get('name', '').strip()
        email    = request.form.get('email', '').strip().lower()

        if not name or not email:
            flash('Name and email are required.', 'danger')
            return render_template('leader/add_member.html')
        if '@' not in email or '.' not in email.split('@')[-1]:
            flash('Please enter a valid email address.', 'danger')
            return render_template('leader/add_member.html')

        member = User.query.filter_by(email=email).first()
        if member:
            flash(f'{member.name} already has an account with that email.', 'info')
            return redirect(url_for('main.members'))

        # Passwordless invite: the member sets their own password at /register
        member = User(
            name=name, email=email,
            password=generate_password_hash('pending-invite-' + email),
            role='member', avatar_color=_next_color(),
            is_pending=True, is_invited=True, password_set=False,
        )
        db.session.add(member)
        db.session.commit()

        _send_email(
            email,
            'You\'ve been invited to TeamFlow',
            f'Hi {name},\n\n{current_user.name} invited you to TeamFlow.\n\n'
            f'Sign up at {REGISTER_URL} with this email to set your password.\n\n— TeamFlow',
            html=_invite_email_html('TeamFlow', current_user.name, None, 'Not set'),
        )
        flash(f'Invitation sent to {email}. They can sign up with that email to activate their account.',
              'success')
        return redirect(url_for('main.members'))
    return render_template('leader/add_member.html')


@main.route('/members/<int:user_id>/remove', methods=['POST'])
@login_required
def remove_member(user_id):
    if _effective_role() != 'leader':
        abort(403)
    user = User.query.get_or_404(user_id)
    db.session.delete(user)
    db.session.commit()
    flash(f'Member {user.name} removed.', 'info')
    return redirect(url_for('main.members'))


@main.route('/members/<int:user_id>/detail')
@login_required
def member_detail(user_id):
    if _effective_role() != 'leader':
        abort(403)
    member = User.query.get_or_404(user_id)
    tasks = member.tasks_assigned.order_by(Task.created_at.desc()).all()
    return render_template('leader/member_detail.html', member=member, tasks=tasks)


@main.route('/api/users/search')
@login_required
def api_users_search():
    q = request.args.get('q', '').strip().lower()
    if len(q) < 2:
        return jsonify([])
    users = User.query.filter(
        User.is_pending == False,
        User.id != current_user.id,
        or_(User.email.ilike(f'%{q}%'), User.name.ilike(f'%{q}%'))
    ).limit(10).all()
    return jsonify([{'id': u.id, 'name': u.name, 'email': u.email,
                     'avatar_color': u.avatar_color, 'initials': u.initials} for u in users])


# ─────────────────────────────────────────────────────────────────────────────
# CSV Export  (Leader view)
# ─────────────────────────────────────────────────────────────────────────────

@main.route('/export/csv')
@login_required
def export_csv():
    if _effective_role() != 'leader':
        abort(403)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        'Project', 'Project Deadline', 'Project Progress %',
        'Task', 'Assigned To', 'Priority', 'Status',
        'Task Progress %', 'Due Date', 'Overdue', 'Created At',
    ])
    for p in Project.query.filter_by(leader_id=current_user.id).all():
        for t in p.tasks.all():
            writer.writerow([
                p.name,
                p.deadline.strftime('%d %b %Y') if p.deadline else '',
                p.progress, t.title, t.assignee.name, t.priority, t.status,
                t.progress,
                t.due_date.strftime('%d %b %Y') if t.due_date else '',
                'Yes' if t.is_overdue else 'No',
                t.created_at.strftime('%d %b %Y %H:%M'),
            ])
    output.seek(0)
    filename = f'teamflow_{datetime.utcnow().strftime("%Y%m%d_%H%M")}.csv'
    return Response(output.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': f'attachment; filename={filename}'})


# ─────────────────────────────────────────────────────────────────────────────
# Notifications
# ─────────────────────────────────────────────────────────────────────────────

@main.route('/notifications')
@login_required
def notifications():
    notifs = (Notification.query.filter_by(user_id=current_user.id)
              .order_by(Notification.created_at.desc()).all())
    return render_template('notifications.html', notifications=notifs)


@main.route('/notifications/mark_read', methods=['POST'])
@login_required
def mark_notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({'is_read': True})
    db.session.commit()
    return jsonify({'status': 'ok'})


@main.route('/notifications/unread_count')
@login_required
def unread_count():
    count = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return jsonify({'count': count})


# ─────────────────────────────────────────────────────────────────────────────
# Messaging
# ─────────────────────────────────────────────────────────────────────────────

def _get_conversations(user):
    """Return list of users who have exchanged private messages with user."""
    sent_to   = db.session.query(Message.receiver_id).filter(
        Message.sender_id == user.id, Message.channel == 'private',
        Message.receiver_id != None).distinct()
    rcvd_from = db.session.query(Message.sender_id).filter(
        Message.receiver_id == user.id, Message.channel == 'private').distinct()
    ids = set([r[0] for r in sent_to] + [r[0] for r in rcvd_from])
    return User.query.filter(User.id.in_(ids)).all()


@main.route('/messages')
@login_required
def messages():
    conversations = _get_conversations(current_user)
    # Unread counts per conversation
    unread_map = {}
    for c in conversations:
        cnt = Message.query.filter_by(
            sender_id=c.id, receiver_id=current_user.id,
            channel='private', is_read=False).count()
        unread_map[c.id] = cnt

    if _effective_role() == 'leader':
        broadcasts = (Message.query.filter_by(channel='broadcast')
                      .order_by(Message.created_at.desc()).limit(20).all())
        # All users across projects
        project_ids = [p.id for p in Project.query.filter_by(leader_id=current_user.id).all()]
        team_users = set()
        for pid in project_ids:
            p = Project.query.get(pid)
            for m in p.members:
                team_users.add(m)
        return render_template('messages/leader_inbox.html',
                               conversations=conversations, unread_map=unread_map,
                               broadcasts=broadcasts, team_users=list(team_users))
    else:
        # For member: show leaders + teammates
        reachable = set()
        for p in list(current_user.projects) + Project.query.filter_by(leader_id=current_user.id).all():
            reachable.add(p.leader)
            for m in p.members:
                if m.id != current_user.id:
                    reachable.add(m)
        reachable.discard(current_user)
        return render_template('messages/member_inbox.html',
                               conversations=conversations, unread_map=unread_map,
                               reachable=list(reachable))


@main.route('/messages/thread/<int:other_id>')
@login_required
def message_thread(other_id):
    other = User.query.get_or_404(other_id)
    if other.id == current_user.id:
        abort(400)

    # Mark incoming as read
    Message.query.filter(
        Message.channel == 'private',
        Message.receiver_id == current_user.id,
        Message.sender_id == other_id,
        Message.is_read == False
    ).update({'is_read': True})
    db.session.commit()

    msgs = (Message.query
            .filter(
                Message.channel == 'private',
                or_(
                    and_(Message.sender_id == current_user.id, Message.receiver_id == other_id),
                    and_(Message.sender_id == other_id, Message.receiver_id == current_user.id),
                )
            )
            .order_by(Message.created_at.asc()).all())

    conversations = _get_conversations(current_user)
    unread_map = {}
    for c in conversations:
        cnt = Message.query.filter_by(
            sender_id=c.id, receiver_id=current_user.id,
            channel='private', is_read=False).count()
        unread_map[c.id] = cnt

    return render_template('messages/thread.html', other=other, messages=msgs,
                           conversations=conversations, unread_map=unread_map)


@main.route('/team-channel/<int:other_id>')
@login_required
def team_channel(other_id):
    other = User.query.get_or_404(other_id)
    if other.id == current_user.id:
        abort(400)

    # Mark incoming team messages as read
    Message.query.filter(
        Message.channel == 'team',
        Message.receiver_id == current_user.id,
        Message.sender_id == other_id,
        Message.is_read == False
    ).update({'is_read': True})
    db.session.commit()

    msgs = (Message.query
            .filter(
                Message.channel == 'team',
                or_(
                    and_(Message.sender_id == current_user.id, Message.receiver_id == other_id),
                    and_(Message.sender_id == other_id, Message.receiver_id == current_user.id),
                )
            )
            .order_by(Message.created_at.asc()).all())

    conversations = _get_conversations(current_user)
    unread_map = {}
    for c in conversations:
        cnt = Message.query.filter_by(
            sender_id=c.id, receiver_id=current_user.id,
            channel='private', is_read=False).count()
        unread_map[c.id] = cnt

    return render_template('messages/team_channel.html', other=other, messages=msgs,
                           conversations=conversations, unread_map=unread_map)


@main.route('/messages/send', methods=['POST'])
@login_required
def send_message():
    data        = request.get_json(silent=True) or {}
    content     = (data.get('content') or '').strip()
    receiver_id = data.get('receiver_id')
    channel     = data.get('channel', 'private')

    if not content:
        return jsonify({'error': 'Empty message'}), 400

    if channel == 'broadcast':
        if _effective_role() != 'leader':
            return jsonify({'error': 'Forbidden'}), 403
        msg = Message(sender_id=current_user.id, receiver_id=None,
                      content=content, channel='broadcast')
        db.session.add(msg)
        # Notify all project members
        project_ids = [p.id for p in Project.query.filter_by(leader_id=current_user.id).all()]
        notified = set()
        for pid in project_ids:
            p = Project.query.get(pid)
            for m in p.members:
                if m.id not in notified:
                    notified.add(m.id)
                    notify(m.id, f'Broadcast from {current_user.name}: {content[:80]}',
                           'message', url_for('main.messages'))
        db.session.commit()
        return jsonify({'status': 'sent', 'id': msg.id})

    if channel in ('private', 'team'):
        if not receiver_id:
            return jsonify({'error': 'receiver_id required'}), 400
        receiver = User.query.get_or_404(int(receiver_id))
        msg = Message(sender_id=current_user.id, receiver_id=receiver.id,
                      content=content, channel=channel)
        db.session.add(msg)
        notify(receiver.id, f'New message from {current_user.name}: {content[:60]}',
               'message', url_for('main.messages' if channel == 'team' else 'main.message_thread',
                                  other_id=current_user.id))
        db.session.commit()
        return jsonify({'status': 'sent', 'id': msg.id,
                        'sender': current_user.name,
                        'created_at': msg.created_at.strftime('%H:%M')})

    return jsonify({'error': 'Invalid channel'}), 400


@main.route('/messages/unread_count')
@login_required
def messages_unread_count():
    count = Message.query.filter_by(
        receiver_id=current_user.id, is_read=False, channel='private').count()
    return jsonify({'count': count})


# ─────────────────────────────────────────────────────────────────────────────
# Error handlers
# ─────────────────────────────────────────────────────────────────────────────

@main.app_errorhandler(403)
def forbidden(e):
    return render_template('errors/403.html'), 403


@main.app_errorhandler(404)
def not_found(e):
    return render_template('errors/404.html'), 404
