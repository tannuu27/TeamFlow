import os
from app import create_app

app = create_app()

if __name__ == '__main__':
    # Ensure instance folder exists
    os.makedirs(os.path.join(os.path.dirname(__file__), 'instance'), exist_ok=True)
    app.run(
        host='127.0.0.1',
        port=5000,
        debug=True,
    )
