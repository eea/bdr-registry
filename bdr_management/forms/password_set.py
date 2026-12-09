from django.forms import (
    CharField,
    EmailField,
    EmailInput,
    Form,
    PasswordInput,
    TextInput,
    ValidationError,
)
import logging

import ldap
from captcha.fields import CaptchaField

from bdr_registry.ldap_editor import create_ldap_editor

logger = logging.getLogger(__name__)


class PasswordSetRequestForm(Form):
    """Only a username: whether it exists is never revealed (the page always
    says that an e-mail was sent if it does)."""

    username = CharField(max_length=255, widget=TextInput())
    captcha = CaptchaField()


class PasswordResetForm(Form):
    email = EmailField(
        label="Email",
        max_length=254,
        widget=EmailInput(attrs={"autocomplete": "email"}),
    )


class SetPasswordForm(Form):
    error_messages = {
        "password_mismatch": ("The two password fields didn't match."),
    }
    new_password1 = CharField(label=("New password"), widget=PasswordInput)
    new_password2 = CharField(label=("New password confirmation"), widget=PasswordInput)

    def clean_new_password2(self):
        password1 = self.cleaned_data.get("new_password1")
        password2 = self.cleaned_data.get("new_password2")
        if password1 and password2:
            if password1 != password2:
                raise ValidationError(
                    self.error_messages["password_mismatch"],
                    code="password_mismatch",
                )
        return password2

    def save(self, account):
        """Set the password in LDAP (it is not stored here). Eionet LDAP
        enforces its own password policy: a password it refuses is reported
        as a form error."""
        password = self.cleaned_data["new_password1"]
        try:
            ldap_editor = create_ldap_editor()
            ldap_editor.reset_password_assert_2(account.uid, password)
        except ldap.LDAPError as e:
            info = e.args[0] if e.args and isinstance(e.args[0], dict) else {}
            reason = info.get("info") or info.get("desc") or ""
            logger.warning("LDAP refused the new password for %s: %s", account.uid, e)
            self.add_error(
                "new_password1",
                (
                    "The password could not be set: %s" % reason
                    if reason
                    else "The password could not be set, please try another one."
                ),
            )
            return False
        return True
