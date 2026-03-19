# Stage 1: Build
FROM python:3.11-slim as builder

WORKDIR /app

# Install build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Copy and install Python dependencies
COPY requirements.txt .
RUN pip install --user --no-cache-dir -r requirements.txt

# Copy proto files and generate gRPC code
COPY proto/ ./proto/
RUN python3 -m grpc_tools.protoc -I./proto --python_out=./proto --grpc_python_out=./proto ./proto/agent.proto

# Stage 2: Runtime
FROM python:3.11-slim

# Install runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user
RUN useradd -m -u 1000 agentuser

WORKDIR /app

# Copy installed packages from builder
COPY --from=builder /root/.local /home/agentuser/.local

# Copy application code
COPY agent_worker/ ./agent_worker/
COPY proto/ ./proto/
COPY mcp_policy.yaml .
COPY --from=builder /app/proto ./proto

# Set ownership
RUN chown -R agentuser:agentuser /app

# Switch to non-root user
USER 1000

# Environment variables
ENV PYTHONPATH=/app
ENV PATH=/home/agentuser/.local/bin:$PATH
ENV REDIS_HOST=localhost
ENV MINIO_ENDPOINT=localhost:9000
ENV MINIO_ACCESS_KEY=""
ENV MINIO_SECRET_KEY=""
ENV AGENT_WORKER_PORT=50051

# Expose gRPC port
EXPOSE 50051

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
  CMD python -c "import grpc; channel = grpc.insecure_channel('localhost:50051'); channel.close() || exit 1"

ENTRYPOINT ["python", "-m", "agent_worker.main"]
