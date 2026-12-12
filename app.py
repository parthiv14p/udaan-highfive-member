from __future__ import annotations

import os
from flask import Flask
from werkzeug.middleware.proxy_fix import ProxyFix

from member_app.config import MAX_UPLOAD_BYTES, STATIC_DIR, TEMPLATES_DIR, load_or_create_secret_key
from member_app.db import init_db
from member_app.notifications import start_notification_scheduler
from member_app.routes import bp


def create_app() -> Flask:
    init_db()
    application = Flask(
        __name__,
        static_folder=str(STATIC_DIR),
        template_folder=str(TEMPLATES_DIR),
    )
    application.secret_key = load_or_create_secret_key()
    application.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    application.config["SESSION_COOKIE_HTTPONLY"] = True
    application.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    application.wsgi_app = ProxyFix(application.wsgi_app, x_for=1, x_proto=1, x_host=1)
    application.register_blueprint(bp)
    start_notification_scheduler()
    return application


app = create_app()

if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "5050"))
    app.run(host=host, port=port, debug=False)
