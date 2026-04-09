from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate

db = SQLAlchemy()
migrate = Migrate()


def create_app(config_name="development"):
    app = Flask(__name__)

    if config_name == "development":
        app.config.from_object("config.DevelopmentConfig")
    elif config_name == "testing":
        app.config.from_object("config.TestingConfig")
    else:
        app.config.from_object("config.ProductionConfig")

    db.init_app(app)
    migrate.init_app(app, db)

    from app.routes.products import products_bp
    from app.routes.alerts import alerts_bp

    app.register_blueprint(products_bp, url_prefix="/api")
    app.register_blueprint(alerts_bp, url_prefix="/api")

    return app
