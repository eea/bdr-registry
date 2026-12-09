from datetime import timedelta
import hashlib
import logging
from post_office import mail
from post_office.connections import connections

import uuid


from django.conf import settings
from django.contrib import messages
from django.urls import reverse
from django.http import HttpResponseForbidden
from django.shortcuts import redirect
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views import generic

from bdr_management import base
from bdr_management.base import Breadcrumb
from bdr_management.forms import PasswordSetRequestForm, SetPasswordForm
from bdr_registry import ratelimit
from bdr_registry.models import Account, AccountUniqueToken

logger = logging.getLogger(__name__)


class SetPasswordMixin:
    def compose_url(self, url):
        url_paths = []
        url_paths.append(settings.BDR_SERVER_URL.strip("/"))
        url_paths.append(url.strip("/"))
        return "/".join(url_paths)

    def send_mail(self, token, person=None, company=None):
        connections.close()
        if person:
            company = person.company
            account = person.account
        elif company:
            person = company.main_reporter
            account = company.account

        if company.obligation.code == "hdv":
            sender = settings.HDV_EMAIL_FROM
        elif company.obligation.code == "hdv_resim":
            sender = settings.HDV_RESIM_EMAIL_FROM
        else:
            sender = settings.BDR_EMAIL_FROM
        context = {
            "url": self.compose_url(
                reverse("person_set_new_password", kwargs={"token": token})
            ),
            "person": person,
            "account": account,
        }
        template = render_to_string("emails/password_set_request.html", context)
        text = render_to_string("emails/password_set_request.txt", context)
        mail.send(
            recipients=[person.email],
            sender=sender,
            subject="BDR Registry password re-set",
            message=text,
            html_message=template,
            priority="now",
        )
        connections.close()

    def send_password(self, account):
        salt = uuid.uuid4().hex + account.uid
        token = hashlib.sha256(salt.encode("utf-8")).hexdigest()
        # Only the newest link works: requesting a new one invalidates the older ones.
        AccountUniqueToken.objects.filter(account=account).delete()
        AccountUniqueToken.objects.create(token=token, account=account)
        return token


class PasswordSetRequest(SetPasswordMixin, base.ModelTableViewMixin, generic.FormView):

    template_name = "bdr_management/password_set_request.html"
    model = Account
    form_class = PasswordSetRequestForm
    rate_limit_scope = "password_reset"

    def get_context_data(self, **kwargs):
        breadcrumbs = [
            Breadcrumb(reverse("home"), title=_("Registry")),
            Breadcrumb("", _("Request password reset")),
        ]
        data = super(PasswordSetRequest, self).get_context_data(**kwargs)
        data["breadcrumbs"] = breadcrumbs
        data["cancel_url"] = reverse("home")
        return data

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        if not form.is_valid():
            return self.form_invalid(form)
        username = form.cleaned_data["username"].strip()
        limit = settings.PASSWORD_RESET_REQUESTS_LIMIT
        if ratelimit.is_limited(self.rate_limit_scope, username, limit):
            logger.warning("Password reset request refused (rate limit): %s", username)
        else:
            ratelimit.hit(self.rate_limit_scope, username)
            self.send_reset_link(username)
        # The same answer whether the account exists or not.
        messages.success(
            request,
            _(
                "If the username exists, an e-mail with a reset link has been "
                "sent to the e-mail address linked to it."
            ),
        )
        return redirect(self.get_success_url())

    def send_reset_link(self, username):
        account = Account.objects.filter(uid=username).first()
        if not account:
            return
        person = account.persons.first()
        company = account.companies.first()
        if company and not company.has_main_reporter:
            company = None
        if not (person or company):
            logger.info(
                "Password reset requested for %s, nobody to send it to", username
            )
            return
        token = self.send_password(account)
        if person:
            self.send_mail(token, person=person)
        if company:
            self.send_mail(token, company=company)

    def get_success_url(self):
        return reverse("home")


class PasswordSetNewPassword(base.ModelTableViewMixin, generic.FormView):

    template_name = "bdr_management/password_set.html"
    model = Account
    form_class = SetPasswordForm

    def dispatch(self, request, *args, **kwargs):
        token = self.kwargs["token"]
        oldest_valid = timezone.now() - timedelta(
            hours=settings.PASSWORD_RESET_TOKEN_HOURS
        )
        # Expired links are useless, remove them.
        AccountUniqueToken.objects.filter(datetime__lt=oldest_valid).delete()
        account_token = AccountUniqueToken.objects.filter(
            token=token, datetime__gte=oldest_valid
        ).first()
        if not account_token:
            return HttpResponseForbidden()
        self.account = account_token.account
        return super(PasswordSetNewPassword, self).dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        breadcrumbs = [
            Breadcrumb(reverse("home"), title=_("Registry")),
            Breadcrumb("", _("Request password reset")),
        ]
        data = super(PasswordSetNewPassword, self).get_context_data(**kwargs)
        data["breadcrumbs"] = breadcrumbs
        data["cancel_url"] = reverse("home")
        return data

    def post(self, request, *args, **kwargs):
        form = self.get_form()
        if form.is_valid() and form.save(self.account):
            tokens = AccountUniqueToken.objects.filter(account=self.account)
            tokens.delete()
            self.form_valid(form)
            request.session.modified = True
            return redirect(settings.BDR_SERVER_URL)
        else:
            return self.form_invalid(form)

    def get_success_url(self, **kwargs):
        return settings.BDR_SERVER_URL
