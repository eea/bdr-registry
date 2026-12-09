import io
import zipfile
from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from bdr_management.tests import factories
from bdr_registry.models import Account, AccountUniqueToken, ApiKey, Comment, Person

from .base import BaseWebTest


class PasswordResetTokenExpiryTests(BaseWebTest):
    """VG-003: reset links expire and only the newest one works."""

    def setUp(self):
        factories.SiteConfigurationFactory()
        self.account = factories.AccountFactory()

    def make_token(self, token, age):
        AccountUniqueToken.objects.create(token=token, account=self.account)
        AccountUniqueToken.objects.filter(token=token).update(
            datetime=timezone.now() - age
        )

    def get(self, token):
        url = self.reverse("person_set_new_password", token=token)
        return self.app.get(url, expect_errors=True)

    def test_fresh_token_is_accepted(self):
        self.make_token("fresh", timedelta(minutes=5))
        self.assertEqual(self.get("fresh").status_int, 200)

    def test_expired_token_is_rejected_and_removed(self):
        self.make_token("old", timedelta(hours=25))
        self.assertEqual(self.get("old").status_int, 403)
        self.assertFalse(AccountUniqueToken.objects.filter(token="old").exists())

    def test_year_old_token_is_rejected(self):
        self.make_token("ancient", timedelta(days=365))
        self.assertEqual(self.get("ancient").status_int, 403)

    @override_settings(PASSWORD_RESET_TOKEN_HOURS=1)
    def test_lifetime_is_configurable(self):
        self.make_token("two-hours", timedelta(hours=2))
        self.assertEqual(self.get("two-hours").status_int, 403)

    def test_new_request_invalidates_older_links(self):
        from bdr_management.views.password_set import SetPasswordMixin

        self.make_token("first", timedelta(minutes=5))
        new_token = SetPasswordMixin().send_password(self.account)
        self.assertEqual(self.get("first").status_int, 403)
        self.assertEqual(self.get(new_token).status_int, 200)


@patch("bdr_management.views.persons.set_role_for_account")
class PersonCompanyChangeTests(BaseWebTest):
    """VG-005: a company user cannot move a person to another company."""

    def setUp(self):
        factories.SiteConfigurationFactory()
        self.user = factories.UserFactory()
        account = factories.AccountFactory(uid=self.user.username)
        self.own_company = factories.CompanyFactory(account=account)
        self.other_company = factories.CompanyFactory()
        reporter_account = factories.AccountFactory()
        self.person = factories.PersonFactory(
            company=self.own_company, account=reporter_account
        )

    def params(self, **extra):
        params = {
            "first_name": "Jane",
            "family_name": "Doe",
            "email": "jane@example.com",
            "phone": "1",
        }
        params.update(extra)
        return params

    def test_company_field_is_ignored_for_company_users(self, set_role):
        url = self.reverse("person_update", pk=self.person.pk)
        self.app.post(
            url,
            params=self.params(company=self.other_company.pk),
            user=self.user.username,
        )
        person = Person.objects.get(pk=self.person.pk)
        self.assertEqual(person.company, self.own_company)
        self.assertEqual(person.first_name, "Jane")
        set_role.assert_not_called()

    def test_edit_form_has_no_company_field(self, set_role):
        url = self.reverse("person_update", pk=self.person.pk)
        resp = self.app.get(url, user=self.user.username)
        self.assertNotIn("company", resp.forms[0].fields)

    def test_helpdesk_can_still_move_a_person(self, set_role):
        helpdesk = factories.BDRGroupUserFactory()
        url = self.reverse("management:persons_edit", pk=self.person.pk)
        self.app.post(
            url,
            params=self.params(company=self.other_company.pk),
            user=helpdesk.username,
        )
        person = Person.objects.get(pk=self.person.pk)
        self.assertEqual(person.company, self.other_company)
        self.assertEqual(set_role.call_count, 2)


class CommentScopeTests(BaseWebTest):
    """VG-001: a comment can only be deleted through its own company."""

    def test_comment_of_another_company_cannot_be_deleted(self):
        factories.SiteConfigurationFactory()
        user = factories.BDRGroupUserFactory()
        company = factories.CompanyFactory()
        other_comment = factories.CommentFactory(company=factories.CompanyFactory())
        for route in ("comment_delete", "management:comment_delete"):
            url = self.reverse(route, pk=company.pk, comment_pk=other_comment.pk)
            resp = self.app.delete(url, user=user.username, expect_errors=True)
            self.assertEqual(resp.status_int, 404)
        self.assertObjectInDatabase(Comment, pk=other_comment.pk)


class CommentDeleteMethodTests(BaseWebTest):
    """The delete URL has no confirmation page: GET is refused, POST works."""

    def test_get_is_not_allowed_and_post_deletes(self):
        factories.SiteConfigurationFactory()
        user = factories.BDRGroupUserFactory()
        company = factories.CompanyFactory()
        comment = factories.CommentFactory(company=company)
        for route in ("comment_delete", "management:comment_delete"):
            url = self.reverse(route, pk=company.pk, comment_pk=comment.pk)
            resp = self.app.get(url, user=user.username, expect_errors=True)
            self.assertEqual(resp.status_int, 405)
        self.assertObjectInDatabase(Comment, pk=comment.pk)
        url = self.reverse("comment_delete", pk=company.pk, comment_pk=comment.pk)
        self.app.post(url, user=user.username)
        self.assertObjectNotInDatabase(Comment, pk=comment.pk)


class ApiKeyTests(BaseWebTest):
    """The API key check fails closed and the key is compared safely."""

    url = "/organisation/all/"

    def get(self, **kwargs):
        return self.client.get(self.url, **kwargs)

    def test_no_api_key_configured_rejects_instead_of_crashing(self):
        ApiKey.objects.all().delete()
        self.assertNotEqual(self.get().status_code, 200)
        self.assertNotEqual(self.get(HTTP_AUTHORIZATION="").status_code, 200)

    def test_empty_api_key_does_not_match_a_missing_key(self):
        ApiKey.objects.all().delete()
        ApiKey.objects.create(key="", comment="empty")
        self.assertNotEqual(self.get().status_code, 200)
        self.assertNotEqual(self.get(HTTP_AUTHORIZATION="").status_code, 200)
        resp = self.client.get(self.url + "?apikey=")
        self.assertNotEqual(resp.status_code, 200)

    def test_header_and_deprecated_query_parameter(self):
        key = ApiKey.objects.create(comment="test").key
        self.assertEqual(self.get(HTTP_AUTHORIZATION=key).status_code, 200)
        self.assertNotEqual(self.get(HTTP_AUTHORIZATION="wrong").status_code, 200)
        with self.assertLogs("bdr_management.base", "WARNING") as logs:
            resp = self.client.get(self.url + "?apikey=" + key)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("deprecated", logs.output[0])


class ExcelExportFormulaTests(BaseWebTest):
    """VG-022: registry values are written as text, never as formulas."""

    def test_formula_like_values_are_text(self):
        factories.SiteConfigurationFactory()
        company = factories.CompanyFactory(name='=HYPERLINK("http://x","y")')
        factories.PersonFactory(company=company, first_name="=1+2")
        user = factories.SuperUserFactory()
        resp = self.app.get(
            self.reverse("management:companies_export"), user=user.username
        )
        with zipfile.ZipFile(io.BytesIO(resp.body)) as xlsx:
            sheet = xlsx.read("xl/worksheets/sheet1.xml").decode()
            strings = xlsx.read("xl/sharedStrings.xml").decode()
        self.assertNotIn("<f>", sheet)
        self.assertIn("=1+2", strings)


class LegacyCompanyFormTests(BaseWebTest):
    """VG-010: the unauthenticated legacy company form is gone."""

    def test_legacy_company_add_is_not_found(self):
        resp = self.app.get("/company/add/", expect_errors=True)
        self.assertEqual(resp.status_int, 404)


class StoredHtmlTests(BaseWebTest):
    """Comment HTML is cleaned and company names are escaped when shown."""

    def setUp(self):
        factories.SiteConfigurationFactory()
        self.user = factories.BDRGroupUserFactory()

    def test_comment_html_is_sanitized(self):
        company = factories.CompanyFactory()
        factories.CommentFactory(
            company=company,
            text="<p><strong>ok</strong></p><script>alert(1)</script>"
            '<img src=x onerror="alert(2)"><a href="javascript:alert(3)">x</a>',
        )
        url = self.reverse("management:companies_view", pk=company.pk)
        body = self.app.get(url, user=self.user.username).text
        self.assertIn("<strong>ok</strong>", body)
        self.assertNotIn("alert(1)", body)
        self.assertNotIn("onerror", body)
        self.assertNotIn("javascript:alert", body)

    def test_company_name_is_escaped_in_links(self):
        from bdr_registry.templatetags.utils import process_field

        company = factories.CompanyFactory(name="<script>alert(1)</script>")
        html = process_field(company, True)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertTrue(html.endswith("</a>"))


class SecureCookieTests(BaseWebTest):
    """VG-021: without DEBUG the session and CSRF cookies are Secure."""

    def test_cookies_are_secure_by_default(self):
        import importlib
        import os

        from bdr_registry import settings as settings_module

        env = {"DEBUG": "False", "SECRET_KEY": "test-secret"}
        with patch.dict(os.environ, env), patch("sys.argv", ["manage.py", "runserver"]):
            fresh = importlib.reload(settings_module)
            self.assertTrue(fresh.SESSION_COOKIE_SECURE)
            self.assertTrue(fresh.CSRF_COOKIE_SECURE)
        importlib.reload(settings_module)


class MissingSecretKeyTests(BaseWebTest):
    """No default SECRET_KEY outside DEBUG: the app refuses to start."""

    def test_missing_secret_key_is_refused(self):
        import importlib
        import os

        from django.core.exceptions import ImproperlyConfigured

        from bdr_registry import settings as settings_module

        environ = {k: v for k, v in os.environ.items() if k != "SECRET_KEY"}
        environ["DEBUG"] = "False"
        try:
            with patch.dict(os.environ, environ, clear=True), patch(
                "sys.argv", ["manage.py", "runserver"]
            ):
                with self.assertRaises(ImproperlyConfigured):
                    importlib.reload(settings_module)
        finally:
            importlib.reload(settings_module)


class FilterTableEscapingTests(BaseWebTest):
    """Names in the management tables are text, not HTML."""

    def get_rows(self, url_name, columns):
        user = factories.SuperUserFactory()
        resp = self.app.get(
            self.reverse(url_name),
            params={"sColumns": columns, "iDisplayLength": 10, "iDisplayStart": 0},
            headers={"X-Requested-With": "XMLHttpRequest"},
            user=user.username,
        )
        return resp.json["aaData"]

    def test_company_names_are_escaped(self):
        factories.SiteConfigurationFactory()
        factories.CompanyFactory(
            name='<img src=x onerror="alert(1)">', addr_place1="<b>x</b>"
        )
        rows = self.get_rows("management:companies_filter", "name,addr_place1")
        body = str(rows)
        self.assertNotIn("<img", body)
        self.assertNotIn("<b>", body)
        self.assertIn("&lt;img", body)

    def test_person_names_are_escaped(self):
        factories.SiteConfigurationFactory()
        factories.PersonFactory(first_name="<script>alert(1)</script>")
        rows = self.get_rows("management:persons_filter", "name")
        self.assertNotIn("<script>", str(rows))
        self.assertIn("&lt;script&gt;", str(rows))


@patch("bdr_management.views.companies.backend.send_password_email_to_people")
class SetCompanyAccountOwnerTests(BaseWebTest):
    """The new account owner must be a person of the same company."""

    def setUp(self):
        factories.SiteConfigurationFactory()
        # the factory also creates the "admin" superuser
        self.company = factories.CompanyWithAccountFactory()
        self.url = self.reverse(
            "management:set_company_account_owner", pk=self.company.pk
        )

    def test_person_of_another_company_is_refused(self, send):
        stranger = factories.PersonFactory(company=factories.CompanyFactory())
        self.app.post(self.url, params={"reporter": stranger.pk}, user="admin")
        self.assertFalse(Person.objects.get(pk=stranger.pk).is_main_user)
        send.assert_not_called()

    def test_invalid_reporter_is_not_a_crash(self, send):
        resp = self.app.post(self.url, params={"reporter": "abc"}, user="admin")
        self.assertEqual(resp.status_int, 302)
        send.assert_not_called()

    def test_person_of_the_company_becomes_owner(self, send):
        person = self.company.people.first()
        self.app.post(self.url, params={"reporter": person.pk}, user="admin")
        self.assertTrue(Person.objects.get(pk=person.pk).is_main_user)
        send.assert_called_once()


class SetNewPasswordLdapErrorTests(BaseWebTest):
    """A password refused by the LDAP policy is a form error, not a 500."""

    def test_ldap_refusal_is_shown_and_the_link_kept(self):
        import ldap

        factories.SiteConfigurationFactory()
        account = factories.AccountFactory()
        AccountUniqueToken.objects.create(token="tok", account=account)
        url = self.reverse("person_set_new_password", token="tok")
        editor = patch("bdr_management.forms.password_set.create_ldap_editor").start()
        self.addCleanup(patch.stopall)
        editor.return_value.reset_password_assert_2.side_effect = (
            ldap.CONSTRAINT_VIOLATION(
                {
                    "desc": "Constraint violation",
                    "info": "Password fails quality checking policy",
                }
            )
        )
        resp = self.app.post(
            url, params={"new_password1": "a", "new_password2": "a"}, expect_errors=True
        )
        self.assertEqual(resp.status_int, 200)
        self.assertIn("Password fails quality checking policy", resp.text)
        self.assertTrue(AccountUniqueToken.objects.filter(token="tok").exists())
        self.assertIsNone(Account.objects.get(pk=account.pk).password)


@override_settings(LOGIN_FAILURES_LIMIT=3)
class LoginRateLimitTests(BaseWebTest):
    """Failed logins are limited per username."""

    def setUp(self):
        from django.core.cache import caches

        caches["ratelimit"].clear()
        self.user = factories.UserFactory(username="reporter")
        self.user.set_password("right-password")
        self.user.save()

    def login(self, password):
        return self.client.post(
            "/accounts/login/", {"username": "reporter", "password": password}
        )

    def test_correct_password_refused_after_too_many_failures(self):
        for _ in range(3):
            self.assertEqual(self.login("wrong").status_code, 200)
        resp = self.login("right-password")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Too many failed login attempts")

    def test_successful_login_resets_the_counter(self):
        self.login("wrong")
        self.login("wrong")
        self.assertEqual(self.login("right-password").status_code, 302)
        self.client.logout()
        self.login("wrong")
        self.login("wrong")
        self.assertEqual(self.login("right-password").status_code, 302)


@override_settings(PASSWORD_RESET_REQUESTS_LIMIT=2)
@patch("bdr_management.views.password_set.SetPasswordMixin.send_mail")
class PasswordSetRequestTests(BaseWebTest):
    """Same answer for every username, a captcha and a rate limit."""

    def setUp(self):
        from django.core.cache import caches

        caches["ratelimit"].clear()
        factories.SiteConfigurationFactory()
        self.account = factories.AccountFactory()
        factories.PersonFactory(account=self.account)

    def request(self, username, captcha="PASSED"):
        return self.client.post(
            self.reverse("person_set_request"),
            {"username": username, "captcha_0": captcha, "captcha_1": captcha},
            follow=True,
        )

    def message(self, resp):
        return [str(m) for m in resp.context["messages"]]

    def test_existing_and_unknown_usernames_get_the_same_answer(self, send_mail):
        known = self.message(self.request(self.account.uid))
        unknown = self.message(self.request("nobody-has-this-name"))
        self.assertEqual(known, unknown)
        self.assertEqual(send_mail.call_count, 1)

    def test_captcha_is_required(self, send_mail):
        resp = self.request(self.account.uid, captcha="")
        self.assertIn("captcha", resp.context["form"].errors)
        send_mail.assert_not_called()

    def test_requests_are_rate_limited(self, send_mail):
        for _ in range(4):
            self.request(self.account.uid)
        self.assertEqual(send_mail.call_count, 2)

    def test_account_without_person_or_owner_is_not_a_crash(self, send_mail):
        lonely = factories.AccountFactory()
        resp = self.request(lonely.uid)
        self.assertEqual(resp.status_code, 200)
        send_mail.assert_not_called()


class PasswordNotStoredOrMailedTests(BaseWebTest):
    """Generated passwords only go to LDAP: not stored, not e-mailed."""

    @override_settings(BDR_EMAIL_FROM="test@eaudeweb.ro")
    @patch("bdr_management.backend.create_ldap_editor")
    def test_reset_password_email_has_the_link_not_the_password(self, ldap_editor):
        from django.core import mail

        factories.SiteConfigurationFactory()
        obligation = factories.ObligationFactory()
        template = obligation.email_template
        template.html_content = template.content = (
            "{% if use_reset_url %}LINK {{ url }}{% else %}"
            "PASSWORD {{ account.password }}{% endif %} "
            "COMPANY-PASSWORD {{ company.account.password }}"
        )
        template.save()
        org = factories.CompanyWithAccountFactory(obligation=obligation)
        url = self.reverse("management:reset_password", pk=org.pk)
        self.app.post(url, user="admin", params={"perform_send": "1"})
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn("LINK ", body)
        self.assertIn("/password_set/set_new_password/", body)
        self.assertNotIn("PASSWORD ", body.replace("COMPANY-PASSWORD", ""))
        self.assertIn(body.split("COMPANY-PASSWORD")[1].strip(), ("", "None"))
        self.assertIsNone(Account.objects.get(pk=org.account.pk).password)


class SmallFixesTests(BaseWebTest):
    def test_edit_company_with_authorization_header_is_not_a_crash(self):
        resp = self.client.get(
            "/edit_company?uid=nobody", HTTP_AUTHORIZATION="Basic dXNlcjpwYXNz"
        )
        self.assertEqual(resp.status_code, 404)

    def test_ping_without_obligations(self):
        from bdr_registry.models import Obligation

        Obligation.objects.all().delete()
        self.assertEqual(self.client.get("/ping/").status_code, 200)

    def test_person_from_company_delete_route(self):
        self.assertIn(
            "/companies/1/persons/2/delete/",
            self.reverse("management:person_from_company_delete", cpk=1, pk=2),
        )

    def test_frame_request_has_timeout_and_verifies_tls(self):
        from django.test import RequestFactory

        from bdr_registry.frame_middleware import UserMiddleware

        request = RequestFactory().get("/")
        frame = override_settings(
            FRAME_URL="https://frame.example/", FRAME_VERIFY_SSL=True, FRAME_TIMEOUT=10
        )
        with frame, patch("bdr_registry.frame_middleware.requests.get") as get, patch(
            "bdr_registry.frame_middleware.middleware.get_current_request",
            return_value=request,
        ):
            get.return_value.json.return_value = {"user_id": None}
            UserMiddleware(lambda r: None)._fetch_data()
        kwargs = get.call_args.kwargs
        self.assertTrue(kwargs["verify"])
        self.assertEqual(kwargs["timeout"], 10)


class HealthCheckTests(BaseWebTest):
    """/healthz answers before the host check, the frame and the database."""

    def test_healthz(self):
        resp = self.client.get("/healthz", HTTP_HOST="not-an-allowed-host")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b"ok")
