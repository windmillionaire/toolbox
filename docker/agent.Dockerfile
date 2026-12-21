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

# Match devbox swifty uid/gid (1001:1002) for clean workspace bind mounts
RUN groupadd -g 1002 student \
  && useradd -m -u 1001 -g 1002 -s /bin/bash student \
  && mkdir -p /workspace /home/student/.gemini \
  && chown -R 1001:1002 /workspace /home/student

USER 1001:1002
WORKDIR /workspace
