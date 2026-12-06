import os
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_mail import Mail

db = SQLAlchemy()
login_manager = LoginManager()
mail = Mail()


def create_app():
    app = Flask(__name__)

    os.makedirs(app.instance_path, exist_ok=True)

    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'teamflow-secret-key-2024-xK9mP2nQ')
    app.config['SQLALCHEMY_DATABASE_URI'] = (
        os.environ.get('DATABASE_URL') or
        'sqlite:///' + os.path.join(app.instance_path, 'teamflow.db')
    )
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

    # Flask-Mail — reads from env vars; graceful if not set
    app.config['MAIL_SERVER']   = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
    app.config['MAIL_PORT']     = int(os.environ.get('MAIL_PORT', 587))
    app.config['MAIL_USE_TLS']  = True
    app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME', '')
    app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD', '')
    app.config['MAIL_DEFAULT_SENDER'] = os.environ.get('MAIL_USERNAME', 'noreply@teamflow.app')

    db.init_app(app)
    login_manager.init_app(app)
    mail.init_app(app)
    login_manager.login_view = 'main.login'
    login_manager.login_message = 'Please log in to access TeamFlow.'
    login_manager.login_message_category = 'warning'

    from app.routes import main
    app.register_blueprint(main)

    with app.app_context():
        db.create_all()
        _migrate_user_invite_columns()

    @app.context_processor
    def inject_now():
        from datetime import datetime
        return {'now': datetime.utcnow()}

    return app


def _migrate_user_invite_columns():
    """Add is_invited / password_set columns to an existing user table
    and backfill flags from is_pending. Safe to run on every boot."""
    from sqlalchemy import text
    try:
        if db.session.bind is None:
            return
        if db.session.bind.dialect.name == 'sqlite':
            cols = [r[1] for r in db.session.execute(text('PRAGMA table_info(user)'))]
            if not cols:
                return
            if 'is_invited' not in cols:
                db.session.execute(text('ALTER TABLE "user" ADD COLUMN is_invited BOOLEAN NOT NULL DEFAULT 0'))
            if 'password_set' not in cols:
                db.session.execute(text('ALTER TABLE "user" ADD COLUMN password_set BOOLEAN NOT NULL DEFAULT 1'))
        else:
            # Postgres / others
            db.session.execute(text('ALTER TABLE "user" ADD COLUMN IF NOT EXISTS is_invited BOOLEAN NOT NULL DEFAULT 0'))
            db.session.execute(text('ALTER TABLE "user" ADD COLUMN IF NOT EXISTS password_set BOOLEAN NOT NULL DEFAULT 1'))
        db.session.execute(text('UPDATE "user" SET is_invited = 1, password_set = 0 WHERE is_pending = 1'))
        db.session.execute(text('UPDATE "user" SET password_set = 1 WHERE is_pending = 0'))
        db.session.commit()
    except Exception:
        db.session.rollback()
