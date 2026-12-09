# Image de l'Agent 5 : lance l'agent en continu (déclenchement automatique)
FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# .dockerignore garantit que .env, state.db et les logs n'entrent jamais dans l'image
COPY . .

# l'agent ne tourne pas en administrateur : s'il était détourné, il ne pourrait rien modifier d'autre
RUN useradd --create-home agent && mkdir -p /app/data && chown -R agent /app/data
USER agent

# la mémoire (state.db), les logs et les sorties du simulateur vivent dans /app/data
ENV STATE_DB=/app/data/state.db LOG_FILE=/app/data/logs/agent.log
VOLUME ["/app/data"]

CMD ["python", "main.py"]