import inspect
from collections.abc import Callable, Iterable
from functools import wraps
from typing import Any

from django.conf import settings
from django.contrib.auth.backends import ModelBackend
from django.core.exceptions import PermissionDenied
from django.core.mail import EmailMessage
from django.http import HttpRequest
from django.utils.decorators import method_decorator
from mozilla_django_oidc.auth import OIDCAuthenticationBackend

from evap.evaluation.models import UserProfile
from evap.evaluation.tools import clean_email, openid_login_is_active, password_login_is_active
from evap.rewards.tools import can_reward_points_be_used_by


class RequestAuthUserBackend(ModelBackend):
    """
    The RequestAuthBackend works together with the login_key_authentication view
    in evaluation/views.py to allow authentication of users via URL parameters,
    i.e. supplied in an email.

    It looks for the appropriate key in the login_key field of the UserProfile.
    """

    # Having a different method signature is okay according to django documentation:
    # https://docs.djangoproject.com/en/3.0/topics/auth/customizing/#writing-an-authentication-backend
    def authenticate(self, request: HttpRequest, key: int) -> UserProfile | None:  # type: ignore[override] # pylint: disable=arguments-differ
        if not key:
            return None

        try:
            return UserProfile.objects.get(login_key=key)
        except UserProfile.DoesNotExist:
            return None


class EmailAuthenticationBackend(ModelBackend):
    # https://docs.djangoproject.com/en/3.1/topics/auth/customizing/#writing-an-authentication-backend
    def authenticate(  # type: ignore[override] # pylint: disable=arguments-differ,arguments-renamed
        self, request: HttpRequest | None, email: str | None = None, password: str | None = None
    ) -> UserProfile | None:
        assert password_login_is_active()
        try:
            user = UserProfile.objects.get(email=email)
        except UserProfile.DoesNotExist:
            return None

        if user.check_password(password):
            return user

        return None


def class_or_function_check_decorator(test_func: Callable[[UserProfile], bool]):
    """
    Transforms a test function into a decorator that can be used on function-based and class-based views.

    Using the returned decorator on a view enhances the view to return a "Permission Denied" response if the requesting
    user does not pass the test function.
    """

    def function_decorator(func):
        @wraps(func)
        def wrapped(request: HttpRequest, *args, **kwargs) -> Any:
            assert isinstance(request.user, UserProfile)
            if not test_func(request.user):
                raise PermissionDenied
            return func(request, *args, **kwargs)

        return wrapped

    def decorator(class_or_function):
        if inspect.isclass(class_or_function):
            # See https://docs.djangoproject.com/en/4.2/topics/class-based-views/intro/#decorating-the-class
            return method_decorator(function_decorator, name="dispatch")(class_or_function)

        assert inspect.isfunction(class_or_function)
        return function_decorator(class_or_function)

    return decorator


@class_or_function_check_decorator
def internal_required(user: UserProfile) -> bool:
    return not user.is_external


@class_or_function_check_decorator
def staff_permission_required(user: UserProfile) -> bool:
    return user.has_staff_permission


@class_or_function_check_decorator
def manager_required(user: UserProfile) -> bool:
    return user.is_manager


@class_or_function_check_decorator
def reviewer_required(user: UserProfile) -> bool:
    return user.is_reviewer


@class_or_function_check_decorator
def grade_publisher_required(user: UserProfile) -> bool:
    return user.is_grade_publisher


@class_or_function_check_decorator
def grade_publisher_or_manager_required(user: UserProfile) -> bool:
    return user.is_grade_publisher or user.is_manager


@class_or_function_check_decorator
def grade_downloader_required(user: UserProfile) -> bool:
    return user.can_download_grades


@class_or_function_check_decorator
def responsible_or_contributor_or_delegate_required(user: UserProfile) -> bool:
    return user.is_responsible_or_contributor_or_delegate


@class_or_function_check_decorator
def editor_or_delegate_required(user: UserProfile) -> bool:
    return user.is_editor_or_delegate


@class_or_function_check_decorator
def participant_required(user: UserProfile) -> bool:
    return user.is_participant


@class_or_function_check_decorator
def rewards_manager_required(user: UserProfile) -> bool:
    return user.is_rewards_manager


@class_or_function_check_decorator
def reward_user_required(user: UserProfile) -> bool:
    return can_reward_points_be_used_by(user)


# see https://mozilla-django-oidc.readthedocs.io/en/stable/
class OpenIDAuthenticationBackend(OIDCAuthenticationBackend):
    @staticmethod
    def possible_existing_account_emails(email: str) -> Iterable[str]:
        yield email
        name, domain = email.split("@", maxsplit=1)
        if previous_domain := settings.OIDC_EMAIL_TRANSITIONS.get(domain):
            yield f"{name}@{previous_domain}"

    def get_userinfo(self, *args, **kwargs) -> dict[str, Any]:
        claims = super().get_userinfo(*args, **kwargs)
        if "email" in claims:
            claims["email"] = clean_email(claims["email"])
        return claims

    def filter_users_by_claims(self, claims: dict[str, Any]) -> list[UserProfile]:
        assert openid_login_is_active()
        email = claims.get("email")
        if not email:
            return []

        for query_email in self.possible_existing_account_emails(email):
            try:
                return [self.UserModel.objects.get(email=query_email)]
            except UserProfile.DoesNotExist:
                pass

        return []

    def create_user(self, claims: dict[str, Any]) -> UserProfile:
        assert openid_login_is_active()
        return self.UserModel.objects.create(
            email=claims.get("email"),
            first_name_given=claims.get("given_name", ""),
            last_name=claims.get("family_name", ""),
        )

    def update_user(self, user: UserProfile, claims: dict[str, Any]) -> UserProfile:
        assert openid_login_is_active()
        if not user.first_name_given:
            user.first_name_given = claims.get("given_name", "")
            user.save()
        if not user.last_name:
            user.last_name = claims.get("family_name", "")
            user.save()
        new_email = claims.get("email")
        if user.email != new_email:
            notification = EmailMessage(
                subject="[EvaP] User email changed automatically",
                body=f"The email address of the user with id {user.pk} was automatically changed from {user.email} to {new_email}.",
                to=[settings.CONTACT_EMAIL],
            )

            user.email = new_email
            user.save()

            notification.send()
        return user
