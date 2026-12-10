"""Entry point: py run.py -> http://127.0.0.1:5000"""

import os

from app import create_app
from app.config import env_flag

app = create_app()

if __name__ == "__main__":
    # Debug off by default; FLASK_DEBUG=1 enables auto-reload in development.
    app.run(
        host=os.environ.get("FLASK_HOST", app.config["HOST"]),
        port=int(os.environ.get("FLASK_PORT", os.environ.get("PORT", app.config["PORT"]))),
        debug=env_flag("FLASK_DEBUG", False),
    )
