# Docker Hardened Images (DHI) - requires: docker login dhi.io
# See: https://docs.docker.com/dhi/
ARG REQFILE=requirements.txt
ARG PYTHON_IMAGE=dhi.io/python:3.15-debian13-dev

# ---- build stage ----
FROM ${PYTHON_IMAGE} AS builder

ARG REQFILE

# python-ldap has no wheels: it is compiled against the OpenLDAP/SASL headers.
# Over HTTPS: some networks (the Jenkins agents) refuse plain HTTP to dhi.io (403 Forbidden).
RUN sed -i 's#http://#https://#' /etc/apt/sources.list.d/*.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends gcc libldap-dev libsasl2-dev \
 && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

COPY requirements*.txt /tmp/req/
RUN pip install --no-cache-dir -r /tmp/req/$REQFILE \
 && pip uninstall -y -q pip \
 && python -m compileall -q /opt/venv

# ---- runtime stage ----
# The -dev variant: it has a shell (bash), needed for the entrypoint and for
# debugging in the container. The app still runs as a non-root user that
# cannot use apt or change the code.
FROM ${PYTHON_IMAGE}
LABEL maintainer="EEA: IDM2 C-TEAM <eea-edw-c-team-alerts@googlegroups.com>"

ARG APP_UID=1000
ARG APP_GID=1000

ENV BDR_REG_ROOT=/bdrreg \
    BDR_REG_APP=/bdrreg/bdr-registry \
    BDR_REG_PORT=8080 \
    STATIC_ROOT=/bdrreg/static \
    PATH=/opt/venv/bin:$PATH \
    HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# - The OpenLDAP and SASL libraries python-ldap is linked against.
# - Remove the C/kernel/Python headers of the -dev variant (nothing is compiled
#   at runtime, and linux-libc-dev alone carries ~150 kernel CVEs for Trivy);
#   purging linux-libc-dev removes the whole header chain, Python stays.
# - Install the security updates published since the base image was built.
#   Over HTTPS: some networks (the Jenkins agents) refuse plain HTTP to dhi.io
#   (403 Forbidden).
# - DHI also lists its packages in /var/lib/dpkg/status.d (read by scanners
#   such as Trivy), which apt does not update: after the purge/upgrade above it
#   still shows the removed headers and the old versions. Every package in it
#   is also in the real dpkg database (/var/lib/dpkg/status), so it is removed
#   and scanners report what is actually installed.
# - The image has no useradd: add the app user and group directly. No login
#   shell, no password.
# - The system pip is not needed at runtime (scanners flag its vendored libraries).
RUN sed -i 's#http://#https://#' /etc/apt/sources.list.d/*.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends libldap2 libsasl2-2 \
 && apt-get purge -y linux-libc-dev \
 && apt-get autoremove -y --purge \
 && apt-get upgrade -y \
 && rm -rf /var/lib/apt/lists/* \
 && rm -rf /var/lib/dpkg/status.d \
 && echo "app:x:${APP_GID}:" >> /etc/group \
 && echo "app:x:${APP_UID}:${APP_GID}:app:/tmp:/bin/false" >> /etc/passwd \
 && (python -m pip uninstall -y -q --break-system-packages pip || true)

COPY --from=builder /opt/venv /opt/venv

WORKDIR $BDR_REG_APP
# Code stays root-owned: the app user can read but not modify it.
COPY . $BDR_REG_APP/
# - Static files are collected at build time; the entrypoint refreshes them
#   when STATIC_ROOT is a volume shared with the web server.
# - The only directories the app user may write to: the static files and the
#   logs (BDR_AUDIT_LOG_FILE). Everything else goes to /tmp and /dev/shm.
RUN mv $BDR_REG_APP/docker-setup.sh /bin/docker-setup.sh \
 && chmod 0755 /bin/docker-setup.sh \
 && python -m compileall -q $BDR_REG_APP \
 && mkdir -p $BDR_REG_ROOT/logs $STATIC_ROOT \
 && SECRET_KEY=collectstatic-only python manage.py collectstatic --noinput -v 0 \
 && chown -R ${APP_UID}:${APP_GID} $BDR_REG_ROOT/logs $STATIC_ROOT

USER ${APP_UID}:${APP_GID}

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
  CMD python -c "import os,urllib.request as u; u.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('BDR_REG_PORT', '8080'), timeout=4)" || exit 1

ENTRYPOINT ["docker-setup.sh"]
CMD ["run"]
