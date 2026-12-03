FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git latexmk texlive-latex-extra texlive-fonts-recommended && rm -rf /var/lib/apt/lists/* && groupadd worker && useradd -g worker worker
WORKDIR /app
COPY worker.py askpass.sh /app/
RUN chmod 755 /app/askpass.sh && mkdir /cache && chown worker:worker /cache
USER worker
ENV OVERLEAF_CONFIG_FILE=/config/projects.json OVERLEAF_CACHE_DIR=/cache
CMD ["python", "-u", "/app/worker.py"]
