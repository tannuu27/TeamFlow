from datetime import datetime
from flask_login import UserMixin
from app import db, login_manager


@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))


# Association table: projects <-> members
project_members = db.Table(
    'project_members',
    db.Column('project_id', db.Integer, db.ForeignKey('project.id'), primary_key=True),
    db.Column('user_id',    db.Integer, db.ForeignKey('user.id'),    primary_key=True),
)


class User(UserMixin, db.Model):
    id           = db.Column(db.Integer, primary_key=True)
    name         = db.Column(db.String(100), nullable=False)
    email        = db.Column(db.String(150), unique=True, nullable=False)
    password     = db.Column(db.String(256), nullable=False)
    role         = db.Column(db.String(20), nullable=False, default='member')  # 'leader' | 'member'
    avatar_color = db.Column(db.String(10), default='#4f46e5')
    is_pending   = db.Column(db.Boolean, default=False)   # invited but not yet registered
    is_invited   = db.Column(db.Boolean, default=False)   # created via leader invitation
    password_set = db.Column(db.Boolean, default=True)    # False while password is a placeholder
    created_at   = db.Column(db.DateTime, default=datetime.utcnow)

    tasks_assigned    = db.relationship('Task', foreign_keys='Task.assignee_id',  back_populates='assignee',  lazy='dynamic')
    tasks_created     = db.relationship('Task', foreign_keys='Task.created_by_id', back_populates='creator',  lazy='dynamic')
    projects_led      = db.relationship('Project', foreign_keys='Project.leader_id', back_populates='leader', lazy='dynamic')
    notifications     = db.relationship('Notification', back_populates='user', lazy='dynamic', cascade='all, delete-orphan')
    sent_messages     = db.relationship('Message', foreign_keys='Message.sender_id',   back_populates='sender',   lazy='dynamic')
    received_messages = db.relationship('Message', foreign_keys='Message.receiver_id', back_populates='receiver', lazy='dynamic')
    audit_entries     = db.relationship('TaskAudit', back_populates='actor', lazy='dynamic')

    @property
    def is_leader(self):
        return self.role == 'leader'

    @property
    def initials(self):
        parts = self.name.split()
        return (parts[0][0] + parts[-1][0]).upper() if len(parts) >= 2 else self.name[:2].upper()

    def __repr__(self):
        return f'<User {self.email}>'


class Project(db.Model):
    id          = db.Column(db.Integer, primary_key=True)
    name        = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default='')
    leader_id   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)
    deadline    = db.Column(db.DateTime, nullable=True)
    team_size   = db.Column(db.Integer, nullable=True)

    leader  = db.relationship('User', foreign_keys=[leader_id], back_populates='projects_led')
    members = db.relationship('User', secondary=project_members, lazy='subquery',
                              backref=db.backref('projects', lazy=True))
    tasks   = db.relationship('Task', back_populates='project', lazy='dynamic', cascade='all, delete-orphan')

    @property
    def progress(self):
        all_tasks = self.tasks.all()
        if not all_tasks:
            return 0
        return int(sum(t.progress for t in all_tasks) / len(all_tasks))

    @property
    def total_tasks(self):
        return self.tasks.count()

    @property
    def done_tasks(self):
        return self.tasks.filter_by(status='Done').count()

    def __repr__(self):
        return f'<Project {self.name}>'


class Task(db.Model):
    id            = db.Column(db.Integer, primary_key=True)
    title         = db.Column(db.String(200), nullable=False)
    description   = db.Column(db.Text, default='')
    project_id    = db.Column(db.Integer, db.ForeignKey('project.id'), nullable=False)
    assignee_id   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    priority      = db.Column(db.String(20), default='Medium')   # 'Urgent','High','Medium','Low'
    status        = db.Column(db.String(20), default='To-Do')    # 'To-Do','In Progress','Done'
    progress      = db.Column(db.Integer, default=0)             # 0–100
    due_date      = db.Column(db.DateTime, nullable=True)
    created_at    = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at    = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    project  = db.relationship('Project', back_populates='tasks')
    assignee = db.relationship('User', foreign_keys=[assignee_id], back_populates='tasks_assigned')
    creator  = db.relationship('User', foreign_keys=[created_by_id], back_populates='tasks_created')
    audit_log = db.relationship('TaskAudit', back_populates='task', lazy='dynamic',
                                cascade='all, delete-orphan', order_by='TaskAudit.created_at')

    PRIORITY_ORDER = {'Urgent': 0, 'High': 1, 'Medium': 2, 'Low': 3}

    @property
    def priority_level(self):
        return self.PRIORITY_ORDER.get(self.priority, 2)

    @property
    def days_remaining(self):
        if not self.due_date:
            return None
        return (self.due_date - datetime.utcnow()).days

    @property
    def is_overdue(self):
        if not self.due_date:
            return False
        return datetime.utcnow() > self.due_date and self.status != 'Done'

    def __repr__(self):
        return f'<Task {self.title}>'


class TaskAudit(db.Model):
    """Immutable timestamped log of every progress/status change on a task."""
    id          = db.Column(db.Integer, primary_key=True)
    task_id     = db.Column(db.Integer, db.ForeignKey('task.id'), nullable=False)
    actor_id    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    action      = db.Column(db.String(300), nullable=False)   # human-readable description
    old_progress= db.Column(db.Integer, nullable=True)
    new_progress= db.Column(db.Integer, nullable=True)
    old_status  = db.Column(db.String(30), nullable=True)
    new_status  = db.Column(db.String(30), nullable=True)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)

    task  = db.relationship('Task', back_populates='audit_log')
    actor = db.relationship('User', back_populates='audit_entries')

    def __repr__(self):
        return f'<TaskAudit task={self.task_id} actor={self.actor_id}>'


class Notification(db.Model):
    id         = db.Column(db.Integer, primary_key=True)
    user_id    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    message    = db.Column(db.Text, nullable=False)
    type       = db.Column(db.String(30), default='info')
    is_read    = db.Column(db.Boolean, default=False)
    link       = db.Column(db.String(300), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    user = db.relationship('User', back_populates='notifications')

    def __repr__(self):
        return f'<Notification {self.id} for user {self.user_id}>'


class Message(db.Model):
    id          = db.Column(db.Integer, primary_key=True)
    sender_id   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    receiver_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    content     = db.Column(db.Text, nullable=False)
    channel     = db.Column(db.String(30), default='private')  # 'private','broadcast','team'
    is_read     = db.Column(db.Boolean, default=False)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)

    sender   = db.relationship('User', foreign_keys=[sender_id],   back_populates='sent_messages')
    receiver = db.relationship('User', foreign_keys=[receiver_id], back_populates='received_messages')

    def __repr__(self):
        return f'<Message {self.id} from {self.sender_id}>'
