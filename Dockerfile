FROM python:3.12-slim
# Read-only inspection tools the assistant can call
RUN apt-get update && apt-get install -y --no-install-recommends util-linux pciutils dmidecode \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# never run the public service as root
RUN useradd -m app
USER app
ENV PORT=10000
CMD ["python", "-m", "hw_assistant.web"]
