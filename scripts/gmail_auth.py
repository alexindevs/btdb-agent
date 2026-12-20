"""One-time Gmail sign-in. Opens a browser; approve access as the agent account.

Run:  uv run python -m scripts.gmail_auth

Writes token.json (git-ignored). Re-run if the token stops working, for
example after 7 days while the consent screen is in Testing.
"""

from app.gmail import authorize, get_service


def main() -> None:
    authorize()
    profile = get_service().users().getProfile(userId="me").execute()
    print(f"Authorized as {profile['emailAddress']}")


if __name__ == "__main__":
    main()
