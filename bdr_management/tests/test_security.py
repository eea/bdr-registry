import io
import zipfile
from datetime import timedelta
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone

from bdr_management.tests import factories
from bdr_registry.models import AccountUniqueToken, ApiKey, Comment, Person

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
            text='<p><strong>ok</strong></p><script>alert(1)</script>'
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
