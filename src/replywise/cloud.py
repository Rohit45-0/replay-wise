"""AWS entry points. Fetch secrets at cold start, using the Lambda execution role."""
import base64
import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

import boto3
import httpx
from sqlalchemy.engine import URL


def runtime():
    from .config import Settings
    manager = boto3.client("secretsmanager")

    def read(name):
        return manager.get_secret_value(SecretId=os.environ[name])["SecretString"]

    rds = json.loads(read("DB_SECRET"))
    url = URL.create("postgresql+psycopg", username=rds["username"], password=rds["password"],
                     host=os.environ["DB_HOST"], port=5432, database="replywise",
                     query={"sslmode":"verify-full", "sslrootcert":str(Path(__file__).with_name("rds.pem"))})
    providers = json.loads(read("PROVIDER_SECRET")) if "PROVIDER_SECRET" in os.environ else {}
    allowed = {"google_client_id", "google_client_secret", "calendar_enabled", "microsoft_id", "microsoft_secret", "stripe_key", "stripe_price", "stripe_webhook", "support_email"}
    return Settings(database_url=url.render_as_string(hide_password=False), region=os.environ["AWS_REGION"],
                    vault_key=base64.urlsafe_b64encode(hashlib.sha256(read("VAULT_SECRET").encode()).digest()).decode(),
                    **{k: v for k, v in providers.items() if k in allowed})


@lru_cache
def _gateway(period):
    from mangum import Mangum
    from .main import create_app
    return Mangum(create_app(runtime()), lifespan="off", api_gateway_base_path="/")


def api(event, context):
    # Refresh secrets (including rotated DB credentials) across warm invocations.
    from time import time
    return _gateway(int(time()) // 300)(event, context)


def poll(event, context):
    from .database import Database
    from .worker import tick
    cfg = runtime()
    db = Database(cfg.database_url)
    try:
        tick(db, cfg, seconds=38)
    finally:
        db.engine.dispose()


def schema(event, context):
    status = "SUCCESS"
    if event["RequestType"] != "Delete":
        try:
            from .migrate import upgrade
            import psycopg
            from psycopg import sql
            from sqlalchemy.engine import make_url
            url = make_url(runtime().database_url)
            upgrade(runtime().database_url)
            secret = json.loads(boto3.client("secretsmanager").get_secret_value(
                SecretId=os.environ["APP_DB_SECRET"])["SecretString"])
            with psycopg.connect(host=url.host, dbname=url.database, user=url.username,
                                 password=url.password, sslmode="verify-full", sslrootcert=url.query["sslrootcert"],
                                 connect_timeout=10) as conn:
                role = sql.Identifier(secret["username"])
                exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (secret["username"],)).fetchone()
                ddl = "ALTER ROLE {} LOGIN PASSWORD {}" if exists else "CREATE ROLE {} LOGIN PASSWORD {}"
                conn.execute(sql.SQL(ddl).format(role, sql.Literal(secret["password"])))
                conn.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
                conn.execute(sql.SQL("GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}").format(role))
                conn.execute(sql.SQL("REVOKE INSERT, UPDATE, DELETE ON alembic_version FROM {}").format(role))
        except Exception as exc:
            print("Migration failed:", type(exc).__name__)
            status = "FAILED"
    result = {"Status": status, "Reason": "Replywise database migration " + status,
              "PhysicalResourceId": event.get("PhysicalResourceId", event["LogicalResourceId"]),
              "StackId": event["StackId"], "RequestId": event["RequestId"],
              "LogicalResourceId": event["LogicalResourceId"]}
    httpx.put(event["ResponseURL"], content=json.dumps(result), timeout=12).raise_for_status()
