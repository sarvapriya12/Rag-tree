"""Small set-up helpers shared by the test modules."""

from app.models import GitHubProfile, User
from app.security import encrypt_github_token


def give_github_token(app, user_id: str, token: str) -> None:
    """Connect a person to GitHub the way a sign-in does: the encrypted token on the user row and a GitHub profile.

    The test fakes use the token as the login, so the profile login is the token too.
    """
    with app.state.session_factory() as db:
        user = db.get(User, user_id)
        user.github_token_ciphertext = encrypt_github_token(app.state.settings.secret, token)
        profile = db.get(GitHubProfile, user_id)
        if profile:
            profile.login = token
        else:
            db.add(GitHubProfile(user_id=user_id, login=token))
        db.commit()
