FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUTF8=1 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY assistant.py chat_policy.py cli.py corpus.py dialogue.py fallback.py model.py retrieval.py solution.py ./
COPY data/knowledge-base.zip /app/data/knowledge-base.zip
COPY web_server.py ./
COPY web ./web
RUN chown 10001:10001 /app
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["python", "web_server.py"]
CMD ["--host", "0.0.0.0"]
