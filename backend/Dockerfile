FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 UV_PROJECT_ENVIRONMENT=/srv/.venv
RUN pip install --no-cache-dir uv==0.11.32
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
# Bake the embedding model into the image, then prove it loads with the network switched off.
ENV FASTEMBED_CACHE_DIR=/srv/models HF_HOME=/tmp/hf
RUN /srv/.venv/bin/python -c "from fastembed import TextEmbedding as T; T('BAAI/bge-small-en-v1.5', cache_dir='/srv/models')" \
 && HF_HUB_OFFLINE=1 /srv/.venv/bin/python -c "from fastembed import TextEmbedding as T; assert len(next(iter(T('BAAI/bge-small-en-v1.5', cache_dir='/srv/models').query_embed('ok')))) == 384" \
 && rm -rf /tmp/hf && chmod -R a+rX /srv/models
ENV HF_HUB_OFFLINE=1
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
# SANDBOX commerce service (separate process; see docker-compose.yml)
COPY sandbox ./sandbox
# Website crawler and egress proxy (no app imports, no credentials; see docker-compose.yml)
COPY crawler ./crawler
# Voice: the API uses speech/wav.py to validate clips (the models run in the speech image)
COPY speech ./speech
ENV PATH=/srv/.venv/bin:$PATH
RUN useradd --system --no-create-home app
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", \
     "--timeout-graceful-shutdown", "5"]
