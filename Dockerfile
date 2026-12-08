# Image de l'Agent 5 : lance l'agent en continu (déclenchement automatique)
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# la mémoire (state.db), les logs et les sorties du simulateur vivent dans /app/data
ENV STATE_DB=/app/data/state.db LOG_FILE=/app/data/logs/agent.log
VOLUME ["/app/data"]

CMD ["python", "main.py"]