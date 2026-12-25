FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends \
    ca-certificates curl git jq ripgrep poppler-utils \
    python3 python3-venv python3-pip nodejs npm fonts-dejavu-core \
  && rm -rf /var/lib/apt/lists/*

# Install Antigravity CLI globally (own layer for build cache)
RUN curl -fsSL https://antigravity.google/cli/install.sh | bash \
  && mv /root/.local/bin/agy /usr/local/bin/agy \
  && chmod 0755 /usr/local/bin/agy

# Install scientific, math, PDF, and image libraries for study & research tasks
RUN python3 -m venv /opt/study-venv \
  && /opt/study-venv/bin/pip install --no-cache-dir -q \
    numpy scipy sympy matplotlib pandas pypdf pillow pillow-heif \
    beautifulsoup4 requests markdown openpyxl

ENV PATH="/opt/study-venv/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
ENV MPLBACKEND="Agg"

# Match the host user's UID/GID for clean workspace bind mounts:
#   docker build --build-arg HOST_UID=$(id -u) --build-arg HOST_GID=$(id -g) -f docker/agent.Dockerfile -t study-agent:latest .
ARG HOST_UID=1000
ARG HOST_GID=1000
RUN existing_user="$(getent passwd "${HOST_UID}" | cut -d: -f1 || true)"; \
  if [ -n "${existing_user}" ] && [ "${existing_user}" != "student" ]; then \
    userdel -r "${existing_user}" 2>/dev/null || userdel "${existing_user}"; \
  fi; \
  existing_group="$(getent group "${HOST_GID}" | cut -d: -f1 || true)"; \
  if [ -z "${existing_group}" ]; then \
    groupadd -g "${HOST_GID}" student; \
    target_group="student"; \
  else \
    target_group="${existing_group}"; \
  fi; \
  useradd -m -u "${HOST_UID}" -g "${target_group}" -s /bin/bash student \
  && mkdir -p /workspace /home/student/.gemini /feedback \
  && chown -R "${HOST_UID}:${HOST_GID}" /workspace /home/student /feedback

COPY docker/toolbox-feedback /usr/local/bin/toolbox-feedback
RUN chmod 0755 /usr/local/bin/toolbox-feedback \
  && ln -sf /usr/local/bin/toolbox-feedback /usr/local/bin/feedback

USER ${HOST_UID}:${HOST_GID}
WORKDIR /workspace
