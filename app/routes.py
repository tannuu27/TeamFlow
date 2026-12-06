import csv
import io
from datetime import datetime
from flask import (Blueprint, render_template, redirect, url_for,
                   request, flash, jsonify, abort, Response)
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import or_, and_

from app import db
from app.models import User, Project, Task, Notification, Message, TaskAudit

main = Blueprint('main', __name__)


# ──────────────────────────────────────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────────────────────────────────────

def leader_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_leader:
            abort(403)
        return f(*args, **kwargs)
    return decorated


def notify(user_id, message, ntype='info', link=None):
    n = Notification(user_id=user_id, message=message, type=ntype, link=link)
    db.session.add(n)


def _member_matrix():
    """Return per-member stats used by the leader dashboard."""
    members = User.query.filter_by(role='member').all()
    matrix = []
    for m in members:
        tasks = m.tasks_assigned.all()
        total = len(tasks)
        done  = sum(1 for t in tasks if t.status == 'Done')
        over  = sum(1 for t in tasks if t.is_overdue)
        avg   = int(sum(t.progress for t in tasks) / total) if total else 0
        matrix.append({
            'user':    m,
            'total':   total,
            'done':    done,
            'overdue': over,
            'avg':     avg,
        })
    return matrix


# ──────────────────────────────────────────────────────────────────────────────
# Auth
# ──────────────────────────────────────────────────────────────────────────────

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
        if user and check_password_hash(user.password, password):
            login_user(user, remember=True)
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

        # Validation
        if not name or not email or not password or not confirm:
            flash('All fields are required.', 'danger')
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
        if User.query.filter_by(email=email).first():
            flash('An account with that email already exists.', 'danger')
            return render_template('auth/register.html')

        # Pick a distinct avatar colour based on role
        color = '#4f46e5' if role == 'leader' else '#059669'
        user = User(name=name, email=email,
                    password=generate_password_hash(password),
                    role=role, avatar_color=color)
        db.session.add(user)
        db.session.commit()

        login_user(user, remember=True)
        flash(f'Welcome to TeamFlow, {name}! Your account has been created.', 'success')
        return redirect(url_for('main.dashboard'))
    return render_template('auth/register.html')


@main.route('/logout')
@login_required
def logout():
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('main.login'))


# ──────────────────────────────────────────────────────────────────────────────
# Dashboard
# ──────────────────────────────────────────────────────────────────────────────

@main.route('/dashboard')
@login_required
def dashboard():
    if current_user.is_leader:
        projects  = Project.query.filter_by(leader_id=current_user.id).all()
        members   = User.query.filter_by(role='member').all()
        all_tasks = Task.query.join(Project).filter(Project.leader_id == current_user.id).all()
        urgent    = [t for t in all_tasks if t.priority in ('Urgent', 'High') and t.status != 'Done']
        urgent.sort(key=lambda t: t.priority_level)

        # Chart data embedded in template (never blank)
        project_chart = {
            'labels':   [p.name for p in projects],
            'progress': [p.progress for p in projects],
            'colors':   ['#4f46e5', '#059669', '#dc2626', '#d97706', '#0891b2',
                         '#7c3aed', '#db2777', '#ea580c'][:len(projects)],
        }
        member_colors = [m.avatar_color for m in members]
        member_chart  = {
            'labels': [m.name for m in members],
            'values': [],
            'colors': member_colors,
        }
        for m in members:
            tasks = m.tasks_assigned.all()
            avg   = int(sum(t.progress for t in tasks) / len(tasks)) if tasks else 0
            member_chart['values'].append(avg)

        matrix = _member_matrix()

        return render_template('leader/dashboard.html',
                               projects=projects,
                               members=members,
                               all_tasks=all_tasks,
                               urgent_tasks=urgent,
                               project_chart=project_chart,
                               member_chart=member_chart,
                               matrix=matrix)
    else:
        my_tasks = current_user.tasks_assigned.all()
        my_tasks = sorted(my_tasks, key=lambda t: (t.priority_level, t.due_date or datetime.max))
        projects = current_user.projects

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

        # Chart: my task statuses as a doughnut
        done_count  = sum(1 for t in my_tasks if t.status == 'Done')
        inpro_count = sum(1 for t in my_tasks if t.status == 'In Progress')
        todo_count  = sum(1 for t in my_tasks if t.status == 'To-Do')
        my_chart = {
            'labels': ['Done', 'In Progress', 'To-Do'],
            'values': [done_count, inpro_count, todo_count],
            'colors': ['#059669', '#4f46e5', '#94a3b8'],
        }

        return render_template('member/dashboard.html',
                               my_tasks=my_tasks,
                               projects=projects,
                               peer_progress=peer_progress,
                               my_chart=my_chart)


# ──────────────────────────────────────────────────────────────────────────────
# Projects
# ──────────────────────────────────────────────────────────────────────────────

@main.route('/projects')
@login_required
def projects():
    if current_user.is_leader:
        projs = Project.query.filter_by(leader_id=current_user.id).all()
    else:
        projs = current_user.projects
    return render_template('projects/list.html', projects=projs)


@main.route('/projects/create', methods=['GET', 'POST'])
@login_required
@leader_required
def create_project():
    members = User.query.filter_by(role='member').all()
    if request.method == 'POST':
        name        = request.form.get('name', '').strip()
        description = request.form.get('description', '').strip()
        deadline_s  = request.form.get('deadline', '').strip()
        member_ids  = request.form.getlist('members')

        if not name:
            flash('Project name is required.', 'danger')
            return render_template('projects/create.html', members=members)

        deadline = None
        if deadline_s:
            try:
                deadline = datetime.strptime(deadline_s, '%Y-%m-%d')
            except ValueError:
                flash('Invalid deadline format.', 'danger')
                return render_template('projects/create.html', members=members)

        project = Project(name=name, description=description,
                          leader_id=current_user.id, deadline=deadline)
        db.session.add(project)
        db.session.flush()

        for mid in member_ids:
            user = User.query.get(int(mid))
            if user and user.role == 'member':
                project.members.append(user)
                notify(user.id, f'You have been added to project: {project.name}',
                       'info', url_for('main.projects'))

        db.session.commit()
        flash(f'Project "{name}" created successfully.', 'success')
        return redirect(url_for('main.projects'))
    return render_template('projects/create.html', members=members)


@main.route('/projects/<int:project_id>')
@login_required
def project_detail(project_id):
    project = Project.query.get_or_404(project_id)
    if not current_user.is_leader and current_user not in project.members:
        abort(403)
    tasks = project.tasks.all()
    tasks.sort(key=lambda t: (t.priority_level, t.due_date or datetime.max))
    members = User.query.filter_by(role='member').all()
    return render_template('projects/detail.html', project=project, tasks=tasks, members=members)


@main.route('/projects/<int:project_id>/edit', methods=['GET', 'POST'])
@login_required
@leader_required
def edit_project(project_id):
    project     = Project.query.get_or_404(project_id)
    if project.leader_id != current_user.id:
        abort(403)
    all_members = User.query.filter_by(role='member').all()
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
        project.members = []
        for mid in member_ids:
            user = User.query.get(int(mid))
            if user and user.role == 'member':
                project.members.append(user)
        db.session.commit()
        flash('Project updated.', 'success')
        return redirect(url_for('main.project_detail', project_id=project.id))
    return render_template('projects/edit.html', project=project, all_members=all_members)


@main.route('/projects/<int:project_id>/delete', methods=['POST'])
@login_required
@leader_required
def delete_project(project_id):
    project = Project.query.get_or_404(project_id)
    if project.leader_id != current_user.id:
        abort(403)
    db.session.delete(project)
    db.session.commit()
    flash('Project deleted.', 'info')
    return redirect(url_for('main.projects'))


# ──────────────────────────────────────────────────────────────────────────────
# Tasks
# ──────────────────────────────────────────────────────────────────────────────

@main.route('/tasks')
@login_required
def tasks():
    if current_user.is_leader:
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
@leader_required
def create_task():
    projects = Project.query.filter_by(leader_id=current_user.id).all()
    members  = User.query.filter_by(role='member').all()
    if request.method == 'POST':
        title       = request.form.get('title', '').strip()
        description = request.form.get('description', '').strip()
        project_id  = request.form.get('project_id', type=int)
        assignee_id = request.form.get('assignee_id', type=int)
        priority    = request.form.get('priority', 'Medium')
        due_date_s  = request.form.get('due_date', '').strip()

        if not title or not project_id or not assignee_id:
            flash('Title, project and assignee are required.', 'danger')
            return render_template('tasks/create.html', projects=projects, members=members)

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

        # Seed first audit entry
        entry = TaskAudit(
            task_id=task.id, actor_id=current_user.id,
            action=f'Task created and assigned to {assignee.name} | Priority: {priority}',
            new_progress=0, new_status='To-Do',
        )
        db.session.add(entry)

        due_str = due_date.strftime('%d %b %Y') if due_date else 'No deadline'
        notify(assignee_id,
               f'New task assigned: "{title}" | Priority: {priority} | Due: {due_str}',
               'task_assigned', url_for('main.task_detail', task_id=task.id))

        db.session.commit()
        flash(f'Task "{title}" created and assigned to {assignee.name}.', 'success')
        return redirect(url_for('main.tasks'))
    return render_template('tasks/create.html', projects=projects, members=members)


@main.route('/tasks/<int:task_id>')
@login_required
def task_detail(task_id):
    task = Task.query.get_or_404(task_id)
    if not current_user.is_leader and task.assignee_id != current_user.id:
        abort(403)
    audit = task.audit_log.order_by(TaskAudit.created_at.desc()).all()
    return render_template('tasks/detail.html', task=task, audit=audit)


@main.route('/tasks/<int:task_id>/edit', methods=['GET', 'POST'])
@login_required
@leader_required
def edit_task(task_id):
    task     = Task.query.get_or_404(task_id)
    projects = Project.query.filter_by(leader_id=current_user.id).all()
    members  = User.query.filter_by(role='member').all()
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
            old_assignee = task.assignee.name
            task.assignee_id = new_assignee_id
            new_assignee = User.query.get(new_assignee_id)
            entry = TaskAudit(
                task_id=task.id, actor_id=current_user.id,
                action=f'Task reassigned from {old_assignee} to {new_assignee.name} by {current_user.name}',
            )
            db.session.add(entry)
            notify(new_assignee_id,
                   f'Task reassigned to you: "{task.title}" | Priority: {task.priority}',
                   'task_assigned', url_for('main.task_detail', task_id=task.id))

        task.updated_at = datetime.utcnow()
        db.session.commit()
        flash('Task updated.', 'success')
        return redirect(url_for('main.task_detail', task_id=task.id))
    return render_template('tasks/edit.html', task=task, projects=projects, members=members)


@main.route('/tasks/<int:task_id>/delete', methods=['POST'])
@login_required
@leader_required
def delete_task(task_id):
    task = Task.query.get_or_404(task_id)
    db.session.delete(task)
    db.session.commit()
    flash('Task deleted.', 'info')
    return redirect(url_for('main.tasks'))


@main.route('/tasks/<int:task_id>/update_progress', methods=['POST'])
@login_required
def update_progress(task_id):
    """
    STRICT RULE: only the assigned member may update progress/status.
    The Team Leader is blocked — view only.
    """
    task = Task.query.get_or_404(task_id)

    # Leader is NOT allowed to change progress
    if current_user.is_leader:
        return jsonify({'error': 'Only the assigned member can update progress.'}), 403

    # Another member trying to update someone else's task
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

    # Write audit log entry
    changes = []
    if task.progress != old_progress:
        changes.append(f'progress from {old_progress}% to {task.progress}%')
    if task.status != old_status:
        changes.append(f'status from "{old_status}" to "{task.status}"')
    if changes:
        entry = TaskAudit(
            task_id=task.id,
            actor_id=current_user.id,
            action=f'{current_user.name} updated {" and ".join(changes)}',
            old_progress=old_progress,
            new_progress=task.progress,
            old_status=old_status,
            new_status=task.status,
        )
        db.session.add(entry)

    db.session.commit()
    return jsonify({'progress': task.progress, 'status': task.status})


# ──────────────────────────────────────────────────────────────────────────────
# Members  (Leader only)
# ──────────────────────────────────────────────────────────────────────────────

@main.route('/members')
@login_required
@leader_required
def members():
    all_members = User.query.filter_by(role='member').all()
    return render_template('leader/members.html', members=all_members)


@main.route('/members/add', methods=['GET', 'POST'])
@login_required
@leader_required
def add_member():
    if request.method == 'POST':
        name     = request.form.get('name', '').strip()
        email    = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        color    = request.form.get('avatar_color', '#4f46e5')

        if not name or not email or not password:
            flash('All fields are required.', 'danger')
            return render_template('leader/add_member.html')
        if User.query.filter_by(email=email).first():
            flash('A user with that email already exists.', 'danger')
            return render_template('leader/add_member.html')

        user = User(name=name, email=email,
                    password=generate_password_hash(password),
                    role='member', avatar_color=color)
        db.session.add(user)
        db.session.commit()
        flash(f'Member {name} added.', 'success')
        return redirect(url_for('main.members'))
    return render_template('leader/add_member.html')


@main.route('/members/<int:user_id>/remove', methods=['POST'])
@login_required
@leader_required
def remove_member(user_id):
    user = User.query.get_or_404(user_id)
    if user.role == 'leader':
        abort(403)
    db.session.delete(user)
    db.session.commit()
    flash(f'Member {user.name} removed.', 'info')
    return redirect(url_for('main.members'))


@main.route('/members/<int:user_id>/detail')
@login_required
@leader_required
def member_detail(user_id):
    member = User.query.get_or_404(user_id)
    if member.role == 'leader':
        abort(403)
    tasks = member.tasks_assigned.order_by(Task.created_at.desc()).all()
    return render_template('leader/member_detail.html', member=member, tasks=tasks)


# ──────────────────────────────────────────────────────────────────────────────
# CSV Export  (Leader only)
# ──────────────────────────────────────────────────────────────────────────────

@main.route('/export/csv')
@login_required
@leader_required
def export_csv():
    output = io.StringIO()
    writer = csv.writer(output)

    # Header
    writer.writerow([
        'Project', 'Project Deadline', 'Project Progress %',
        'Task', 'Assigned To', 'Priority', 'Status',
        'Task Progress %', 'Due Date', 'Overdue', 'Created At',
    ])

    projects = Project.query.filter_by(leader_id=current_user.id).all()
    for p in projects:
        for t in p.tasks.all():
            writer.writerow([
                p.name,
                p.deadline.strftime('%d %b %Y') if p.deadline else '',
                p.progress,
                t.title,
                t.assignee.name,
                t.priority,
                t.status,
                t.progress,
                t.due_date.strftime('%d %b %Y') if t.due_date else '',
                'Yes' if t.is_overdue else 'No',
                t.created_at.strftime('%d %b %Y %H:%M'),
            ])

    output.seek(0)
    filename = f'teamflow_report_{datetime.utcnow().strftime("%Y%m%d_%H%M")}.csv'
    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment; filename={filename}'}
    )


# ──────────────────────────────────────────────────────────────────────────────
# Notifications
# ──────────────────────────────────────────────────────────────────────────────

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


# ──────────────────────────────────────────────────────────────────────────────
# Messaging
# ──────────────────────────────────────────────────────────────────────────────

@main.route('/messages')
@login_required
def messages():
    if current_user.is_leader:
        mems = User.query.filter_by(role='member').all()
        broadcasts = (Message.query.filter_by(channel='broadcast')
                      .order_by(Message.created_at.desc()).limit(20).all())
        return render_template('messages/leader_inbox.html',
                               members=mems, broadcasts=broadcasts)
    else:
        leader = User.query.filter_by(role='leader').first()
        return render_template('messages/member_inbox.html', leader=leader)


@main.route('/messages/thread/<int:other_id>')
@login_required
def message_thread(other_id):
    other = User.query.get_or_404(other_id)
    if not current_user.is_leader:
        if other.role == 'member' and other.id != current_user.id:
            return redirect(url_for('main.team_channel', other_id=other_id))
    else:
        if other.role == 'leader':
            abort(403)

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
    return render_template('messages/thread.html', other=other, messages=msgs)


@main.route('/messages/team/<int:other_id>')
@login_required
def team_channel(other_id):
    if current_user.is_leader:
        abort(403)
    other = User.query.get_or_404(other_id)
    if other.role != 'member':
        abort(403)
    msgs = (Message.query
            .filter(
                Message.channel == 'team',
                or_(
                    and_(Message.sender_id == current_user.id, Message.receiver_id == other_id),
                    and_(Message.sender_id == other_id, Message.receiver_id == current_user.id),
                )
            )
            .order_by(Message.created_at.asc()).all())
    return render_template('messages/team_channel.html', other=other, messages=msgs)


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
        if not current_user.is_leader:
            return jsonify({'error': 'Forbidden'}), 403
        msg = Message(sender_id=current_user.id, receiver_id=None,
                      content=content, channel='broadcast')
        db.session.add(msg)
        for m in User.query.filter_by(role='member').all():
            notify(m.id, f'Broadcast from Team Leader: {content[:80]}',
                   'message', url_for('main.messages'))
        db.session.commit()
        return jsonify({'status': 'sent', 'id': msg.id})

    if channel == 'private':
        if not receiver_id:
            return jsonify({'error': 'receiver_id required'}), 400
        receiver = User.query.get_or_404(int(receiver_id))
        if not current_user.is_leader and receiver.role != 'leader':
            return jsonify({'error': 'Forbidden'}), 403
        msg = Message(sender_id=current_user.id, receiver_id=receiver.id,
                      content=content, channel='private')
        db.session.add(msg)
        notify(receiver.id, f'New message from {current_user.name}: {content[:60]}',
               'message', url_for('main.message_thread', other_id=current_user.id))
        db.session.commit()
        return jsonify({'status': 'sent', 'id': msg.id,
                        'sender': current_user.name,
                        'created_at': msg.created_at.strftime('%H:%M')})

    if channel == 'team':
        if current_user.is_leader:
            return jsonify({'error': 'Forbidden'}), 403
        if not receiver_id:
            return jsonify({'error': 'receiver_id required'}), 400
        receiver = User.query.get_or_404(int(receiver_id))
        if receiver.role != 'member':
            return jsonify({'error': 'Forbidden'}), 403
        msg = Message(sender_id=current_user.id, receiver_id=receiver.id,
                      content=content, channel='team')
        db.session.add(msg)
        db.session.commit()
        return jsonify({'status': 'sent', 'id': msg.id,
                        'sender': current_user.name,
                        'created_at': msg.created_at.strftime('%H:%M')})

    return jsonify({'error': 'Invalid channel'}), 400


# ──────────────────────────────────────────────────────────────────────────────
# Legacy chart API endpoints (kept for backward compat, not used by templates)
# ──────────────────────────────────────────────────────────────────────────────

@main.route('/api/chart/projects')
@login_required
@leader_required
def api_chart_projects():
    projs = Project.query.filter_by(leader_id=current_user.id).all()
    return jsonify({'labels': [p.name for p in projs],
                    'progress': [p.progress for p in projs]})


@main.route('/api/chart/member_progress')
@login_required
@leader_required
def api_chart_member_progress():
    mems = User.query.filter_by(role='member').all()
    labels, values = [], []
    for m in mems:
        tasks = m.tasks_assigned.all()
        avg = int(sum(t.progress for t in tasks) / len(tasks)) if tasks else 0
        labels.append(m.name)
        values.append(avg)
    return jsonify({'labels': labels, 'values': values})


# ──────────────────────────────────────────────────────────────────────────────
# Error handlers
# ──────────────────────────────────────────────────────────────────────────────

@main.app_errorhandler(403)
def forbidden(e):
    return render_template('errors/403.html'), 403


@main.app_errorhandler(404)
def not_found(e):
    return render_template('errors/404.html'), 404
