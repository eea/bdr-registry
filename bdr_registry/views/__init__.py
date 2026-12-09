from captcha.fields import CaptchaField

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

import base64
from django.contrib.auth.models import User
from django.db.models import Q

from django.views.generic import View, TemplateView
from django.shortcuts import render, redirect, get_object_or_404
from django.forms.models import ModelForm
from django.forms.models import ModelChoiceField
from django.conf import settings
from django.http import HttpResponse, HttpResponseNotFound
from django.contrib.auth import authenticate, login, logout
from django.urls import reverse
from django.contrib import messages
from django.http import HttpResponseRedirect
from django.utils.decorators import method_decorator
from honeypot.decorators import check_honeypot

from post_office.mail import send
from post_office.connections import connections


from bdr_registry import models
from bdr_registry import forms
from bdr_management.forms.utils import set_empty_label


class CanEdit(object):
    def __init__(self, company):
        self.company = company

    def __call__(self, user):
        if user.is_superuser:
            return True

        account = self.company.account
        if account is not None:
            if account.uid == user.username:
                return True

        return False


class home(TemplateView):

    template_name = "home.html"

    def get_user_company_details(self):
        info = {
            "has_company": False,
            "company": None,
            "has_reporting_folder": False,
            "reporting_folder_path": None,
        }
        info = []
        try:
            account = models.Account.objects.get(uid=self.request.user)
        except models.Account.DoesNotExist:
            pass
        else:
            companies = models.Company.objects.filter(account=account)
            if not len(companies):
                persons = models.Person.objects.filter(account=account)
                for person in persons:
                    info_entry = {
                        "company": person.company,
                        "reporting_folder_path": person.company.build_reporting_folder_path(),
                    }
                    info_entry["has_reporting_folder"] = (
                        person.company.has_reporting_folder(
                            info_entry["reporting_folder_path"]
                        )
                    )
                    info.append(info_entry)
            else:
                for company in companies:
                    info_entry = {
                        "company": company,
                        "reporting_folder_path": company.build_reporting_folder_path(),
                    }
                    info_entry["has_reporting_folder"] = company.has_reporting_folder(
                        info_entry["reporting_folder_path"]
                    )
                    info.append(info_entry)

        return info


ORG_CREATE_EXCLUDE = ("account", "active", "comments")


def attempt_basic_auth(request):
    if request.user.is_authenticated():
        return
    authorization = request.META.get("HTTP_AUTHORIZATION")
    if not authorization:
        return
    authorization = authorization.lstrip("Basic ")
    username, password = base64.b64decode(authorization).split(":", 1)
    user = authenticate(username=username, password=password)
    if user is not None:
        login(request, user)
        messages.add_message(request, messages.INFO, "Logged in as %s" % user.username)


def edit_company(request):
    attempt_basic_auth(request)
    uid = request.GET.get("uid")
    if not uid:
        return HttpResponseNotFound()
    account = get_object_or_404(models.Account, uid=uid)
    org = get_object_or_404(models.Company, account=account)
    location = reverse("company", kwargs={"pk": org.pk})
    return HttpResponseRedirect(location)


class CompanyForm(ModelForm):

    obligation = ModelChoiceField(
        queryset=models.Obligation.objects.exclude(code__in=settings.SELF_OBL_EXCLUDE),
        required=True,
    )
    captcha = CaptchaField()

    def __init__(self, *args, **kwargs):
        super(CompanyForm, self).__init__(*args, **kwargs)
        set_empty_label(self.fields, "")
        self.fields["addr_street"].required = True
        self.fields["addr_place1"].required = True
        self.fields["addr_postalcode"].required = True
        self.fields["vat_number"].required = True
        self.fields["country"].required = True

    class Meta:
        model = models.Company
        fields = [
            "name",
            "outdated",
            "addr_street",
            "addr_place1",
            "addr_postalcode",
            "addr_place2",
            "eori",
            "vat_number",
            "country",
            "website",
            "obligation",
        ]

        exclude = ORG_CREATE_EXCLUDE


class PersonForm(ModelForm):
    def __init__(self, *args, **kwargs):
        super(PersonForm, self).__init__(*args, **kwargs)
        self.fields["phone"].required = True

    class Meta:
        model = models.Person
        exclude = ("company", "account", "is_main_user")


class SelfRegisterHDV(View):
    @method_decorator(check_honeypot)
    def dispatch(self, request, *args, **kwargs):
        return super(SelfRegisterHDV, self).dispatch(request, *args, **kwargs)

    def make_forms(self, post_data=None):
        return (
            forms.CompanyHDVForm(post_data, prefix="company"),
            forms.PersonHDVForm(post_data, prefix="person"),
        )

    def render_forms(self, request, organisation_form, person_form):
        return render(
            request,
            "self_register_hdv.html",
            {
                "organisation_form": organisation_form,
                "person_form": person_form,
            },
        )

    def get(self, request):
        return self.render_forms(request, *self.make_forms())

    def post(self, request):
        company_form, person_form = self.make_forms(request.POST.dict())

        if company_form.is_valid() and person_form.is_valid():
            data = company_form.cleaned_data
            data.pop("captcha")
            obligation = models.Obligation.objects.get(code="hdv")
            company = models.Company.objects.create(obligation=obligation, **data)
            person = person_form.save(commit=False)
            person.company = company
            person.save()

            send_notification_email(
                {
                    "company": company,
                    "person": person,
                }
            )

            return redirect("self_register_done_hdv")

        return self.render_forms(request, company_form, person_form)


class SelfRegister(View):
    @method_decorator(check_honeypot)
    def dispatch(self, request, *args, **kwargs):
        return super(SelfRegister, self).dispatch(request, *args, **kwargs)

    def make_forms(self, post_data=None):
        return (
            CompanyForm(post_data, prefix="company"),
            PersonForm(post_data, prefix="person"),
        )

    def render_forms(self, request, organisation_form, person_form):
        return render(
            request,
            "self_register.html",
            {
                "organisation_form": organisation_form,
                "person_form": person_form,
            },
        )

    def get(self, request):
        return self.render_forms(request, *self.make_forms())

    def post(self, request):
        company_form, person_form = self.make_forms(request.POST.dict())

        if company_form.is_valid() and person_form.is_valid():
            company = company_form.save()
            person = person_form.save(commit=False)
            person.company = company
            person.save()

            send_notification_email(
                {
                    "company": company,
                    "person": person,
                }
            )

            return redirect("self_register_done")

        return self.render_forms(request, company_form, person_form)


def valid_email(email):
    try:
        validate_email(email)
    except ValidationError:
        return False
    return True


def send_notification_email(context):

    company = context.get("company")
    connections.close()
    recipients = [
        u.email
        for u in User.objects.filter(
            Q(groups__name=settings.BDR_HELPDESK_GROUP)
            & Q(obligations__pk=company.obligation.pk)
        )
        if valid_email(u.email)
    ]

    if company.obligation.code == "hdv":
        sender = settings.HDV_EMAIL_FROM
        headers = settings.HDV_MAIL_HEADERS
        bcc = company.obligation.bcc.split(",")
        bcc = [s.strip() for s in bcc if valid_email(s.strip())]
    else:
        sender = settings.BDR_EMAIL_FROM
        headers = None
        bcc = None
    config = models.SiteConfiguration.objects.get()
    template = config.self_register_email_template

    send(
        recipients=recipients,
        sender=sender,
        headers=headers,
        bcc=bcc,
        template=template,
        context=context,
        priority="now",
    )
    connections.close()


def crashme(request):
    if request.user.is_superuser:
        raise RuntimeError("Crashing as requested")
    else:
        return HttpResponse("Must be administrator")


def ping(request):
    models.Obligation.objects.all()[0].name  # just get something from db
    return HttpResponse("bdr-registry is ok\n")


def logout_view(request):
    logout(request)
    messages.add_message(request, messages.INFO, "You have logged out.")
    return redirect("home")
