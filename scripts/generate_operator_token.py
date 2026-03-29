from __future__ import annotations

import argparse
from datetime import UTC, datetime, timedelta

import jwt

from taxsense_nigeria.config import get_settings


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate a bearer token for local operator access.")
    parser.add_argument("--actor-id", required=True)
    parser.add_argument("--roles", nargs="+", required=True)
    parser.add_argument("--expires-minutes", type=int, default=60)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    settings = get_settings()
    if not settings.jwt_secret:
        raise SystemExit("JWT_SECRET must be configured before generating operator tokens.")
    issued_at = datetime.now(UTC)
    expires_at = issued_at + timedelta(minutes=args.expires_minutes)
    payload: dict[str, object] = {
        settings.jwt_actor_id_claim: args.actor_id,
        settings.jwt_roles_claim: [role.strip().lower() for role in args.roles if role.strip()],
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    if settings.jwt_issuer:
        payload["iss"] = settings.jwt_issuer
    if settings.jwt_audience:
        payload["aud"] = settings.jwt_audience
    token = jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
    print(token)


if __name__ == "__main__":
    main()
