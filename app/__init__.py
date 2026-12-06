import os
from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager

db = SQLAlchemy()
login_manager = LoginManager()


def create_app():
    app = Flask(__name__)

    # Ensure the instance folder exists before anything tries to use it
    os.makedirs(app.instance_path, exist_ok=True)

    app.config['SECRET_KEY'] = 'teamflow-secret-key-2024-xK9mP2nQ'
    app.config['SQLALCHEMY_DATABASE_URI'] = (
        'sqlite:///' + os.path.join(app.instance_path, 'teamflow.db')
    )
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = 'main.login'
    login_manager.login_message = 'Please log in to access TeamFlow.'
    login_manager.login_message_category = 'warning'

    from app.routes import main
    app.register_blueprint(main)

    with app.app_context():
        db.create_all()
        from app.seed import seed_data
        seed_data()

    # Inject 'now' into every template
    @app.context_processor
    def inject_now():
        from datetime import datetime
        return {'now': datetime.utcnow()}

    return app
