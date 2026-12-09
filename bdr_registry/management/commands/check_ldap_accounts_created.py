import argparse

from django.core.management.base import BaseCommand

from bdr_registry.ldap_editor import create_ldap_editor
from bdr_registry.models import Account, generate_key


class Command(BaseCommand):
    help = (
        "Check if ldap accounts are created. With --no-dry-run, the missing ones "
        "are created with a random password: their owners set one through a "
        "set-password link (the Reset password button of the company)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run", action=argparse.BooleanOptionalAction, default=True
        )

    def handle(self, *args, **options):
        accounts = Account.objects.all()
        ldap_editor = create_ldap_editor()
        for account in accounts:
            result = ldap_editor.search_account(account.uid)
            if not result:
                self.stdout.write(
                    "Account {uid} does not exist in LDAP.".format(uid=account.uid)
                )
                if options["dry_run"]:
                    continue

                person = account.persons.first()
                company = account.companies.first() or (person and person.company)
                if not company:
                    self.stdout.write(
                        "Account {uid} has no company, skipped.".format(uid=account.uid)
                    )
                    continue
                ldap_editor.create_account(
                    account.uid,
                    company.name,
                    company.country.name,
                    generate_key(size=20),
                )
                self.stdout.write("Account {uid} created.".format(uid=account.uid))
