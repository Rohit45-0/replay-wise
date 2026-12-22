from pathlib import Path
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine


def upgrade(url):
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).with_name("migrations")))
    engine = create_engine(url)
    try:
        config.attributes["engine"] = engine
        command.upgrade(config, "head")
    finally:
        engine.dispose()


if __name__ == "__main__":
    from .config import get_settings
    upgrade(get_settings().database_url)
