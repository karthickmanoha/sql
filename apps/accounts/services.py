"""Authorization and account helper services."""
from apps.accounts.models import User


def is_exam_admin(user: User) -> bool:
    """Return True if the given user is authenticated and permitted to manage exams."""
    return bool(
        user
        and user.is_authenticated
        and getattr(user, "can_manage_exams", False)
    )
