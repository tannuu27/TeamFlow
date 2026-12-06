from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash
from app import db
from app.models import User, Project, Task, Notification, Message, TaskAudit


def seed_data():
    """Seed demo accounts, projects, tasks, notifications and messages on first run."""
    if User.query.count() > 0:
        return

    leader = User(name='Alex Johnson', email='admin@teamflow.com',
                  password=generate_password_hash('Admin@123'), role='leader', avatar_color='#4f46e5')
    rahul  = User(name='Rahul Sharma', email='rahul@teamflow.com',
                  password=generate_password_hash('User@123'),  role='member', avatar_color='#059669')
    priya  = User(name='Priya Patel',  email='priya@teamflow.com',
                  password=generate_password_hash('User@123'),  role='member', avatar_color='#dc2626')
    db.session.add_all([leader, rahul, priya])
    db.session.flush()

    p1 = Project(name='Website Redesign',
                 description='Complete overhaul of the company website with modern UI/UX.',
                 leader_id=leader.id, deadline=datetime.utcnow() + timedelta(days=30))
    p2 = Project(name='Mobile App Launch',
                 description='Develop and release v1.0 of the TeamFlow mobile application.',
                 leader_id=leader.id, deadline=datetime.utcnow() + timedelta(days=60))
    db.session.add_all([p1, p2])
    db.session.flush()
    p1.members.extend([rahul, priya])
    p2.members.extend([rahul, priya])

    t1 = Task(title='Design Homepage Mockup',
              description='Create high-fidelity Figma mockups for the new homepage.',
              project_id=p1.id, assignee_id=priya.id, created_by_id=leader.id,
              priority='Urgent', status='In Progress', progress=65,
              due_date=datetime.utcnow() + timedelta(days=5))
    t2 = Task(title='Implement Responsive CSS',
              description='Convert approved mockups to pixel-perfect, mobile-responsive HTML/CSS.',
              project_id=p1.id, assignee_id=rahul.id, created_by_id=leader.id,
              priority='High', status='To-Do', progress=0,
              due_date=datetime.utcnow() + timedelta(days=12))
    t3 = Task(title='Set Up React Native Project',
              description='Bootstrap the React Native project, configure navigation and CI pipeline.',
              project_id=p2.id, assignee_id=rahul.id, created_by_id=leader.id,
              priority='High', status='In Progress', progress=40,
              due_date=datetime.utcnow() + timedelta(days=20))
    t4 = Task(title='UI Component Library',
              description='Build reusable component library for the mobile app.',
              project_id=p2.id, assignee_id=priya.id, created_by_id=leader.id,
              priority='Medium', status='To-Do', progress=0,
              due_date=datetime.utcnow() + timedelta(days=35))
    db.session.add_all([t1, t2, t3, t4])
    db.session.flush()

    db.session.add_all([
        TaskAudit(task_id=t1.id, actor_id=leader.id,
                  action=f'Task created and assigned to {priya.name} | Priority: Urgent',
                  new_progress=0, new_status='To-Do',
                  created_at=datetime.utcnow() - timedelta(days=3)),
        TaskAudit(task_id=t1.id, actor_id=priya.id,
                  action=f'{priya.name} updated progress from 0% to 40% and status from "To-Do" to "In Progress"',
                  old_progress=0, new_progress=40, old_status='To-Do', new_status='In Progress',
                  created_at=datetime.utcnow() - timedelta(days=2)),
        TaskAudit(task_id=t1.id, actor_id=priya.id,
                  action=f'{priya.name} updated progress from 40% to 65%',
                  old_progress=40, new_progress=65, old_status='In Progress', new_status='In Progress',
                  created_at=datetime.utcnow() - timedelta(hours=5)),
        TaskAudit(task_id=t2.id, actor_id=leader.id,
                  action=f'Task created and assigned to {rahul.name} | Priority: High',
                  new_progress=0, new_status='To-Do',
                  created_at=datetime.utcnow() - timedelta(days=2)),
        TaskAudit(task_id=t3.id, actor_id=leader.id,
                  action=f'Task created and assigned to {rahul.name} | Priority: High',
                  new_progress=0, new_status='To-Do',
                  created_at=datetime.utcnow() - timedelta(days=5)),
        TaskAudit(task_id=t3.id, actor_id=rahul.id,
                  action=f'{rahul.name} updated progress from 0% to 40% and status from "To-Do" to "In Progress"',
                  old_progress=0, new_progress=40, old_status='To-Do', new_status='In Progress',
                  created_at=datetime.utcnow() - timedelta(days=1)),
        TaskAudit(task_id=t4.id, actor_id=leader.id,
                  action=f'Task created and assigned to {priya.name} | Priority: Medium',
                  new_progress=0, new_status='To-Do',
                  created_at=datetime.utcnow() - timedelta(days=1)),
    ])

    db.session.add_all([
        Notification(user_id=priya.id,
                     message='You have been assigned: Design Homepage Mockup (Due in 5 days) — Priority: Urgent',
                     type='task_assigned', is_read=False),
        Notification(user_id=rahul.id,
                     message='You have been assigned: Implement Responsive CSS — Priority: High',
                     type='task_assigned', is_read=False),
        Notification(user_id=rahul.id,
                     message='You have been assigned: Set Up React Native Project (Due in 20 days) — Priority: High',
                     type='task_assigned', is_read=False),
        Notification(user_id=priya.id,
                     message='Deadline Alert: Design Homepage Mockup is due in 5 days!',
                     type='deadline', is_read=False),
    ])

    db.session.add_all([
        Message(sender_id=leader.id, receiver_id=priya.id,
                content='Hi Priya! Please make sure the homepage mockup is ready for review by Friday. Focus on mobile-first design.',
                channel='private'),
        Message(sender_id=priya.id, receiver_id=leader.id,
                content='Sure Alex! I am 65% done and will have it ready by Thursday.',
                channel='private'),
        Message(sender_id=leader.id, receiver_id=None,
                content='Team announcement: Sprint review is scheduled for next Monday at 10 AM. Please have your tasks updated before then.',
                channel='broadcast'),
        Message(sender_id=rahul.id, receiver_id=priya.id,
                content='Hey Priya, could you share the colour palette you are using for the homepage?',
                channel='team'),
        Message(sender_id=priya.id, receiver_id=rahul.id,
                content='Of course! Primary is #4f46e5, accent is #059669.',
                channel='team'),
    ])

    db.session.commit()
    print('[TeamFlow] Demo data seeded successfully.')
