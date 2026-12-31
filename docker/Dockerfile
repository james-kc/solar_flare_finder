FROM python:3.12-slim

WORKDIR /app
COPY docker/requirements.txt pyproject.toml README.md LICENSE ./
COPY solar_flare_finder solar_flare_finder
RUN pip install --no-cache-dir -r requirements.txt && pip install --no-cache-dir --no-deps .

COPY docker/entrypoint.sh /entrypoint.sh
RUN useradd --create-home app && mkdir data && chown app data
USER app
ENV SFF_DATABASE=/app/data/flares.db
ENTRYPOINT ["sh", "/entrypoint.sh"]
