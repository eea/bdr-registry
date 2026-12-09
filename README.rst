BDR Organisations Registry
==========================

.. image:: https://travis-ci.org/eea/bdr-registry.svg?branch=master
	:target: https://travis-ci.org/eea/bdr-registry
	:alt: Travis

.. image:: https://coveralls.io/repos/github/eea/bdr-registry/badge.svg?branch=master
	:target: https://coveralls.io/github/eea/bdr-registry?branch=master
	:alt: Coveralls

.. image:: https://img.shields.io/docker/automated/eeacms/reportek.bdr-registry
	:target: https://hub.docker.com/r/eeacms/reportek.bdr-registry/builds
	:alt: Docker build

.. image:: https://img.shields.io/docker/v/eeacms/reportek.bdr-registry
        :alt: Docker latest version



`bdr-registry`_ is a registry of company contacts (implemented as a
Django application) for the reporting process which is handled by the
`BDR Zope`_ application. Reporters from organisations can self-register
and then manage a list of contacts for their company. BDR helpdesk
can manage accounts and passwords and download CSV reports of
organisations.

Base docker image: `hub.docker.com`_

.. _bdr-registry: https://bdr.eionet.europa.eu/registry/
.. _BDR Zope: https://bdr.eionet.europa.eu/
.. _hub.docker.com: https://hub.docker.com/r/eeacms/reportek.bdr-registry/

Workflows
---------

Company reporters
~~~~~~~~~~~~~~~~~~~~~~
Starting from the BDR homepage, reporters click on "Self-registration",
which takes them to a registration form on `bdr-registry`. The
information is saved in the `bdr-registry` database pending review by
helpdesk.

After they receive an account, reporters can follow a link on the
reporting folder, which takes them to a page in `bdr-registry`, where
they can update the company's contact details.

Helpdesk
~~~~~~~~
All helpdesk actions are performed via the `bdr management pages`_.

.. _bdr management pages: https://bdr.eionet.europa.eu/registry/management/

Helpdesk reviews self-registered organisations and creates LDAP accounts
and BDR reporting folders for them. These actions are performed via the
"action" menu after selecting one or more organisations. Optionally,
email notifications, containing the LDAP username and a link to set the
password, can be sent to company contacts when the accounts are created,
or at a later time. Passwords are only stored in LDAP.

Helpdesk can download CSV reports of `companies`_ and `contact
persons`_.

.. _companies: https://bdr.eionet.europa.eu/registry/management/companies/export
.. _contact persons: https://bdr.eionet.europa.eu/registry/management/person/export


Architecture
------------

Authentication
~~~~~~~~~~~~~~
Authentication is performed using the Django authentication system
against the same LDAP server as the `BDR Zope` application.

User permissions for `bdr-registry` are configured via the `bdr management`_.
The `helpdesk` group grants permission to can edit/delete
any company, create/update LDAP accounts, reset passwords, and
create reporting folders in the `BDR Zope` application.

.. _bdr management: https://bdr.eionet.europa.eu/registry/management/

Company accounts have no special roles configured in
`bdr-registry`; they can edit their own company's contact details
based on the user id. They are however granted owner rights on their
reporting folder in the `BDR Zope` application, so they can upload files
and follow the envelope workflow steps.

Integration with other services
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
`bdr-registry` creates/updates LDAP accounts using a privileged user,
configured using the ``LDAP_EDIT_*`` settings.

The `BDR Zope` application exposes an API to allow `bdr-registry` to
create folders for newly registered organisations. The endpoint is
configured using the ``BDR_API_*`` settings. The API is deployed in Zope
as a `Script (Python)` (source code at
``zope_api/create_organisation_folder.py``); the ``BDR_API_AUTH`` user
is granted Manager role on the entire `BDR Zope` application so it can
create reporting folders.

`WebQ`_ calls a `bdr-registry` API to fetch company details. This
API is protected using access tokens configured in the management interface.

When a user visits `bdr-registry` coming from the `BDR Zope`
application, the user is identified by the `BDR Zope` session: the
``FRAME_URL`` endpoint is called with the ``FRAME_COOKIES`` cookies.

.. _WebQ: http://webq.eionet.europa.eu/


Docker image
------------
The image is built on a `Docker Hardened Image`_ (``dhi.io``), building
it needs a Docker Hub account with access to them::

    $ docker login dhi.io
    $ docker build -t bdr-registry .

The application runs as a non-root user (uid 1000) and its code is
read-only. It can run with a read-only root filesystem: mount a tmpfs on
``/tmp``, and volumes, writable by uid 1000, on:

* ``/bdrreg/static`` (``STATIC_ROOT``): the static files, collected at
  startup, served by the web server. A volume created from this image
  already has the right owner; an existing one needs a
  ``chown -R 1000:1000`` once (or can be deleted, its content is
  regenerated), otherwise the static files are not updated and a
  warning is logged.
* ``/bdrreg/logs``, if ``BDR_AUDIT_LOG_FILE`` is set.

Required settings: ``SECRET_KEY`` and the ``DATABASES_*`` settings. Set
``DJANGO_MIGRATE=yes`` to run the migrations at startup. The image
answers ``/healthz`` for its health check and serves on
``BDR_REG_PORT`` (8080 by default).

Commands: ``run`` (the default, gunicorn), ``manage <command>`` for a
Django management command, or any other command, e.g. ``bash``.

Releases are built by Jenkins (``Jenkinsfile``): every branch and pull
request is built, tested, smoke tested (``test/smoke.sh``) and scanned
with Trivy; a ``X.Y.Z`` tag on master is also published to Docker Hub.

.. _Docker Hardened Image: https://docs.docker.com/dhi/

Development
-----------
For local development, build the image with the development
requirements, mount the code in ``/bdrreg/bdr-registry`` and set
``DEBUG=True``::

    $ docker build --build-arg REQFILE=requirements-dev.txt -t bdr-registry-dev .

Run the testsuite::

    $ ./manage.py test bdr_registry bdr_management

Start the server locally::

    $ ./manage.py runserver 0.0.0.0:8000

To resend emails failed to send initially, use::

    $ ./manage.py resend_failed


.. _virtualenv: http://www.virtualenv.org/
