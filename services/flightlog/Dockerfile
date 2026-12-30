# Standard library only, so there is nothing to install and no requirements.txt.
FROM python:3.12-slim

WORKDIR /app
COPY flightlog.py airports.json ./

# Persisted on a Fly volume so the logged history survives restarts and deploys.
ENV FLIGHTLOG_DB=/data/flightlog.db
ENV FLIGHTLOG_PORT=8470
ENV PYTHONUNBUFFERED=1

EXPOSE 8470
CMD ["python3", "flightlog.py"]
