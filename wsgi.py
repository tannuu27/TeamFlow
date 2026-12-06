import os
from app import create_app

os.makedirs(os.path.join(os.path.dirname(__file__), 'instance'), exist_ok=True)

application = create_app()
app = application

if __name__ == '__main__':
    application.run()
